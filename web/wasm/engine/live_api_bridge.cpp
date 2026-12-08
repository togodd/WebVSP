#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"
#include "live_api_table.inc"

namespace webvsp
{
namespace
{
constexpr size_t LIVE_BATCH_MAX_OPS = 512;

enum class BatchRoute { None, Bridge, Parameter, Utility, Section };

BatchRoute ClassifyBatchOp( const string &op, bool &is_write )
{
    if ( op == "liveParmGet" ) { is_write = false; return BatchRoute::Bridge; }
    if ( op == "liveParmSet" ) { is_write = true; return BatchRoute::Bridge; }
    if ( op == "liveApi" ) { is_write = true; return BatchRoute::Bridge; }
    if ( op == "liveParmValueById" || op == "liveParmFind" || op == "liveParmInfo" ||
         op == "liveParmLimits" || op == "liveParmActive" || op == "liveParmName" ||
         op == "liveParmGroup" || op == "liveParmDisplayGroup" )
    {
        is_write = false;
        return BatchRoute::Parameter;
    }
    if ( op == "liveParmSetById" || op == "liveParmSetUpdate" )
    {
        is_write = true;
        return BatchRoute::Parameter;
    }
    if ( op == "liveSetGeomName" || op == "liveUpdate" || op == "liveUpdateGeom" ||
         op == "liveSetGeomParent" )
    {
        is_write = true;
        return BatchRoute::Utility;
    }
    if ( op == "liveXSecShape" || op == "liveXSecWidth" || op == "liveXSecHeight" ||
         op == "liveXSecParm" )
    {
        is_write = false;
        return BatchRoute::Section;
    }
    if ( op == "liveSetSetFlag" || op == "liveSetSetName" ||
         op == "liveXSecSetWidthHeight" || op == "liveChangeXSecShape" )
    {
        is_write = true;
        return BatchRoute::Section;
    }
    return BatchRoute::None;
}

void HandleLiveApiBatch( const Job &j )
{
    if ( asGetActiveContext() )
        return Result( j.id, "UNSAFE_SCRIPT_CONTEXT", "" );
    if ( j.b.size() > LIVE_MAX_CHARS )
        return Result( j.id, "Batch payload exceeds transport limit", "" );

    vector< string > raw_entries;
    if ( !LivePacket( j.b, raw_entries ) || raw_entries.empty() || raw_entries.size() > LIVE_BATCH_MAX_OPS )
        return Result( j.id, "liveApiBatch expects 1 to 512 encoded calls", "" );

    struct SubCall
    {
        Job job;
        BatchRoute route;
        bool is_write;
    };
    vector< SubCall > calls;
    calls.reserve( raw_entries.size() );
    bool any_write = false;

    for ( size_t i = 0; i < raw_entries.size(); ++i )
    {
        vector< string > fields;
        if ( !LivePacket( raw_entries[i], fields ) || fields.size() != 4 )
            return Result( j.id, "liveApiBatch[" + std::to_string( i ) + "] malformed call packet", "" );
        bool is_write = false;
        BatchRoute route = ClassifyBatchOp( fields[0], is_write );
        if ( route == BatchRoute::None )
            return Result( j.id, "liveApiBatch[" + std::to_string( i ) + "] unsupported batch op: " + fields[0], "" );
        double val = 0.0;
        if ( !fields[3].empty() )
        {
            char *end = nullptr;
            val = std::strtod( fields[3].c_str(), &end );
            if ( end != fields[3].c_str() + fields[3].size() || !std::isfinite( val ) )
                return Result( j.id, "liveApiBatch[" + std::to_string( i ) + "] non-finite numeric value", "" );
        }
        any_write = any_write || is_write;
        calls.push_back( { { j.id, std::move( fields[0] ), std::move( fields[1] ), std::move( fields[2] ), val, false, "" }, route, is_write } );
    }

    string out = "[";
    size_t out_chars = 2;
    bool mutated = false;
    string failure;
    bool reentry_blocked = false;

    {
        // Note: Do NOT activate ExecuteScriptGuard around arbitrary liveApiBatch writes:
        // OpenVSP AdvLink::UpdateLink() and CustomGeom legitimately execute AngelScript
        // during SetParmValUpdate/Update, matching Native Sidecar behavior. Only honor an
        // already-active outer GuardedWriteState if the caller entered one.
        if ( any_write && g_GuardedWrite && !BeginGuardedWrite() )
        {
            reentry_blocked = true;
        }
        else
        {
            {
                struct RestoreCapture
                {
                    BatchResultCapture *prev;
                    explicit RestoreCapture( BatchResultCapture *p ) : prev( p ) {}
                    ~RestoreCapture() { g_BatchCapture = prev; }
                } restore( g_BatchCapture );

                for ( size_t i = 0; i < calls.size(); ++i )
                {
                    BatchResultCapture cap;
                    g_BatchCapture = &cap;
                    TakeErrors();
                    bool handled = false;
                    switch ( calls[i].route )
                    {
                    case BatchRoute::Bridge:    handled = TryLiveApiBridge( calls[i].job ); break;
                    case BatchRoute::Parameter: handled = TryParameterOps( calls[i].job ); break;
                    case BatchRoute::Utility:   handled = TryUtilityOps( calls[i].job ); break;
                    case BatchRoute::Section:   handled = TrySectionOps( calls[i].job ); break;
                    default: break;
                    }
                    if ( g_GuardedWrite && g_GuardedWrite->guard.Attempted() )
                    {
                        reentry_blocked = true;
                        failure = "SCRIPT_REENTRY_BLOCKED at liveApiBatch[" + std::to_string( i ) + "]";
                        break;
                    }
                    if ( !handled )
                    {
                        failure = "liveApiBatch[" + std::to_string( i ) + "] unhandled op: " + calls[i].job.op;
                        break;
                    }
                    if ( !cap.ok )
                    {
                        failure = "liveApiBatch[" + std::to_string( i ) + "] " + calls[i].job.op +
                                  ( calls[i].job.a.empty() ? string() : "(" + calls[i].job.a + ")" ) +
                                  ": " + ( cap.error.empty() ? string( "failed" ) : cap.error );
                        break;
                    }
                    if ( calls[i].is_write ) mutated = true;
                    if ( i ) { out += ","; ++out_chars; }
                    out_chars += cap.value_json.size();
                    if ( out_chars > LIVE_MAX_CHARS )
                    {
                        failure = "liveApiBatch[" + std::to_string( i ) + "] response exceeds transport limit";
                        break;
                    }
                    out += cap.value_json;
                }
            }

            if ( mutated )
                Watch( failure.empty() ? "Batch live API" : "Batch live API partial", true );
            if ( g_GuardedWrite && g_GuardedWrite->guard.Attempted() )
                reentry_blocked = true;
        }
    }

    if ( reentry_blocked )
        return Result( j.id, failure.empty() ? string( "SCRIPT_REENTRY_BLOCKED" ) : failure, "" );
    if ( !failure.empty() )
        return Result( j.id, failure, "" );
    return Result( j.id, "", out + "]" );
}
} // namespace

bool TryLiveApiBridge( const Job &j )
{
    if ( j.op == "liveApiBatch" )
    {
        HandleLiveApiBatch( j );
        return true;
    }

    if ( j.op == "liveParmGet" || j.op == "liveParmSet" )
    {
        [&]() {
{
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid parameter name", "" );
        const string group = j.b.substr( 0, sep ), name = j.b.substr( sep + 1 );
        const double before = vsp::GetParmVal( j.a, name, group );
        const string readErr = TakeParmErrors( true );
        if ( !readErr.empty() ) return Result( j.id, "GetParmVal(" + group + "/" + name + "): " + readErr, "" );
        if ( j.op == "liveParmGet" ) return Result( j.id, "", Num( before ) );
        const double actual = vsp::SetParmVal( j.a, name, group, j.value );
        const string writeErr = TakeParmErrors( true );
        if ( !writeErr.empty() ) return Result( j.id, "SetParmVal(" + group + "/" + name + "): " + writeErr, "" );
        return Result( j.id, "", Num( actual ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveApi" )
    {
        [&]() {
{
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid API call", "" );
        const string shape = j.b.substr( 0, sep );
        vector< string > items;
        if ( !LivePacket( j.b.substr( sep + 1 ), items ) ) return Result( j.id, "Invalid API arguments", "" );
        auto need = [ & ]( size_t count ) { return items.size() == count; };
        auto as_int = [ & ]( size_t i, int &out )
        {
            char *end = nullptr;
            const long value = std::strtol( items[i].c_str(), &end, 10 );
            if ( items[i].empty() || end != items[i].c_str() + items[i].size() ||
                 value < -2147483648L || value > 2147483647L ) return false;
            out = static_cast< int >( value );
            return true;
        };
        auto as_bool = [ & ]( size_t i, bool &out )
        {
            if ( items[i] == "1" ) { out = true; return true; }
            if ( items[i] == "0" ) { out = false; return true; }
            return false;
        };
        auto as_double = [ & ]( size_t i, double &out )
        {
            char *end = nullptr;
            out = std::strtod( items[i].c_str(), &end );
            return !items[i].empty() && end == items[i].c_str() + items[i].size() && std::isfinite( out );
        };
        auto as_vec3d = [ & ]( size_t i, vec3d &out )
        {
            const size_t c1 = items[i].find( ',' );
            if ( c1 == string::npos ) return false;
            const size_t c2 = items[i].find( ',', c1 + 1 );
            if ( c2 == string::npos || items[i].find( ',', c2 + 1 ) != string::npos ) return false;
            const string xs = items[i].substr( 0, c1 ), ys = items[i].substr( c1 + 1, c2 - c1 - 1 ), zs = items[i].substr( c2 + 1 );
            char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
            const double x = std::strtod( xs.c_str(), &e1 ), y = std::strtod( ys.c_str(), &e2 ), z = std::strtod( zs.c_str(), &e3 );
            if ( xs.empty() || ys.empty() || zs.empty() || *e1 || *e2 || *e3 ||
                 !std::isfinite( x ) || !std::isfinite( y ) || !std::isfinite( z ) ) return false;
            out = vec3d( x, y, z );
            return true;
        };
        auto missing = [ & ]() { return Result( j.id, "Unknown API function or wrong arguments: " + j.a, "" ); };
        // Vector arguments ride in one item: entries separated by '\n', each
        // entry holding its components separated by ','.
        auto as_vec3d_list = [ & ]( const string &text, vector< vec3d > &out )
        {
            out.clear();
            size_t pos = 0;
            while ( pos <= text.size() )
            {
                const size_t nl = text.find( '\n', pos );
                const string entry = text.substr( pos, nl == string::npos ? string::npos : nl - pos );
                if ( !entry.empty() )
                {
                    const size_t c1 = entry.find( ',' ), c2 = entry.find( ',', c1 + 1 );
                    if ( c1 == string::npos || c2 == string::npos ) return false;
                    char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
                    const string xs = entry.substr( 0, c1 ), ys = entry.substr( c1 + 1, c2 - c1 - 1 ), zs = entry.substr( c2 + 1 );
                    const double x = std::strtod( xs.c_str(), &e1 ), y = std::strtod( ys.c_str(), &e2 ), z = std::strtod( zs.c_str(), &e3 );
                    if ( xs.empty() || ys.empty() || zs.empty() || *e1 || *e2 || *e3 ||
                         !std::isfinite( x ) || !std::isfinite( y ) || !std::isfinite( z ) ) return false;
                    out.push_back( vec3d( x, y, z ) );
                }
                if ( nl == string::npos ) break;
                pos = nl + 1;
            }
            return true;
        };
        auto as_double_list = [ & ]( const string &text, vector< double > &out )
        {
            out.clear();
            size_t pos = 0;
            while ( pos <= text.size() )
            {
                const size_t nl = text.find( '\n', pos );
                const string entry = text.substr( pos, nl == string::npos ? string::npos : nl - pos );
                if ( !entry.empty() )
                {
                    char *end = nullptr;
                    const double value = std::strtod( entry.c_str(), &end );
                    if ( end != entry.c_str() + entry.size() || !std::isfinite( value ) ) return false;
                    out.push_back( value );
                }
                if ( nl == string::npos ) break;
                pos = nl + 1;
            }
            return true;
        };
        auto call_void_string = [ & ]( const std::map< string, std::function< void( const string & ) > > &table )
        {
            const auto it = table.find( j.a );
            if ( it == table.end() ) return false;
            it->second( items[0] );
            return true;
        };
        auto call_void_string_string = [ & ]( const std::map< string, std::function< void( const string &, const string & ) > > &table )
        {
            const auto it = table.find( j.a );
            if ( it == table.end() ) return false;
            it->second( items[0], items[1] );
            return true;
        };

        if ( shape == "s" || shape == "S" || shape == "I" || shape == "B" )
        {
            if ( !need( 1 ) ) return missing();
            if ( shape == "s" )
            {
                if ( !call_void_string( kApi_s ) ) return missing();
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "S" )
            {
                const auto it = kApi_S.find( j.a );
                if ( it == kApi_S.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0] ) ) );
            }
            if ( shape == "I" )
            {
                const auto it = kApi_I.find( j.a );
                if ( it == kApi_I.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0] ) ) );
            }
            const auto it = kApi_B.find( j.a );
            if ( it == kApi_B.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second( items[0] ) ? "true" : "false" );
        }
        if ( shape == "v" || shape == "V0" || shape == "I0" || shape == "S0" || shape == "B0" )
        {
            if ( !need( 0 ) ) return missing();
            if ( shape == "v" )
            {
                const auto it = kApi_v.find( j.a );
                if ( it == kApi_v.end() ) return missing();
                it->second();
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "V0" )
            {
                const auto it = kApi_V0.find( j.a );
                if ( it == kApi_V0.end() ) return missing();
                return Result( j.id, TakeErrors(), LiveStringArray( it->second() ) );
            }
            if ( shape == "I0" )
            {
                const auto it = kApi_I0.find( j.a );
                if ( it == kApi_I0.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second() ) );
            }
            if ( shape == "S0" )
            {
                const auto it = kApi_S0.find( j.a );
                if ( it == kApi_S0.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second() ) );
            }
            const auto it = kApi_B0.find( j.a );
            if ( it == kApi_B0.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second() ? "true" : "false" );
        }
        if ( shape == "D0" )
        {
            if ( !need( 0 ) ) return missing();
            const auto it = kApi_D0.find( j.a );
            if ( it == kApi_D0.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second() ) );
        }
        if ( shape == "d" || shape == "I1" || shape == "D1" || shape == "Dd" || shape == "Ddd" )
        {
            if ( !need( shape == "Ddd" ? 2 : 1 ) ) return missing();
            double a = 0;
            if ( !as_double( 0, a ) ) return Result( j.id, "Invalid numeric argument", "" );
            if ( shape == "d" )
            {
                const auto it = kApi_d.find( j.a );
                if ( it == kApi_d.end() ) return missing();
                it->second( a );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "I1" )
            {
                if ( std::floor( a ) != a || a < -2147483648.0 || a > 2147483647.0 ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_I1.find( j.a );
                if ( it == kApi_I1.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( static_cast< int >( a ) ) ) );
            }
            if ( shape == "D1" )
            {
                if ( std::floor( a ) != a || a < -2147483648.0 || a > 2147483647.0 ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_D1.find( j.a );
                if ( it == kApi_D1.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( static_cast< int >( a ) ) ) );
            }
            if ( shape == "Dd" )
            {
                const auto it = kApi_Dd.find( j.a );
                if ( it == kApi_Dd.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( a ) ) );
            }
            double b = 0;
            if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_Ddd.find( j.a );
            if ( it == kApi_Ddd.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( a, b ) ) );
        }
        if ( shape == "Vint" )
        {
            if ( !need( 1 ) ) return missing();
            const auto it = kApi_Vint.find( j.a );
            if ( it == kApi_Vint.end() ) return missing();
            const vector< int > values = it->second( items[0] );
            string out = "[";
            for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + std::to_string( values[i] );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "Ev" || shape == "EvI" )
        {
            if ( shape == "Ev" ? !need( 1 ) : !need( 2 ) ) return missing();
            vector< vec3d > values;
            if ( shape == "Ev" )
            {
                const auto it = kApi_Ev.find( j.a );
                if ( it == kApi_Ev.end() ) return missing();
                values = it->second( items[0] );
            }
            else
            {
                int b;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_EvI.find( j.a );
                if ( it == kApi_EvI.end() ) return missing();
                values = it->second( items[0], b );
            }
            const string out = LiveVec3dArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "siii" || shape == "siiii" )
        {
            const size_t count = shape == "siii" ? 4u : 5u;
            if ( !need( count ) ) return missing();
            int numbers[4] = { 0, 0, 0, 0 };
            for ( size_t i = 1; i < count; ++i )
                if ( !as_int( i, numbers[i - 1] ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siii" )
            {
                const auto it = kApi_siii.find( j.a );
                if ( it == kApi_siii.end() ) return missing();
                it->second( items[0], numbers[0], numbers[1], numbers[2] );
            }
            else
            {
                const auto it = kApi_siiii.find( j.a );
                if ( it == kApi_siiii.end() ) return missing();
                it->second( items[0], numbers[0], numbers[1], numbers[2], numbers[3] );
            }
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sbi" || shape == "siiS" )
        {
            if ( !need( 3 ) ) return missing();
            int c;
            if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "sbi" )
            {
                bool b;
                if ( !as_bool( 1, b ) ) return Result( j.id, "Invalid boolean argument", "" );
                const auto it = kApi_sbi.find( j.a );
                if ( it == kApi_sbi.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c ) ) );
            }
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_siiS.find( j.a );
            if ( it == kApi_siiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], b, c ) ) );
        }
        if ( shape == "sv" || shape == "sL" || shape == "sidd" || shape == "ssi" || shape == "iss" )
        {
            if ( shape == "sv" || shape == "sidd" )
            {
                if ( !need( shape == "sv" ? 2 : 4 ) ) return missing();
            }
            else if ( !need( 3 ) ) return missing();
            if ( shape == "sv" )
            {
                vector< vec3d > points;
                if ( !as_vec3d_list( items[1], points ) ) return Result( j.id, "Invalid point list", "" );
                const auto it = kApi_sv.find( j.a );
                if ( it == kApi_sv.end() ) return missing();
                it->second( items[0], points );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "sL" )
            {
                int b;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                vector< double > values;
                if ( !as_double_list( items[2], values ) ) return Result( j.id, "Invalid number list", "" );
                const auto it = kApi_sL.find( j.a );
                if ( it == kApi_sL.end() ) return missing();
                it->second( items[0], b, values );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "sidd" )
            {
                int b;
                double c, d;
                if ( !as_int( 1, b ) || !as_double( 2, c ) || !as_double( 3, d ) ) return Result( j.id, "Invalid argument", "" );
                const auto it = kApi_sidd.find( j.a );
                if ( it == kApi_sidd.end() ) return missing();
                it->second( items[0], b, c, d );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "ssi" )
            {
                int c;
                if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_ssi.find( j.a );
                if ( it == kApi_ssi.end() ) return missing();
                it->second( items[0], items[1], c );
                return Result( j.id, TakeErrors(), "null" );
            }
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_iss.find( j.a );
            if ( it == kApi_iss.end() ) return missing();
            it->second( a, items[1], items[2] );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Ed" )
        {
            if ( !need( 2 ) ) return missing();
            double b;
            if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_Ed.find( j.a );
            if ( it == kApi_Ed.end() ) return missing();
            const vec3d v = it->second( items[0], b );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "L" || shape == "Li" )
        {
            if ( shape == "L" )
            {
                if ( !need( 1 ) ) return missing();
                const auto it = kApi_L.find( j.a );
                if ( it == kApi_L.end() ) return missing();
                const string json = LiveDoubleArray( it->second( items[0] ) );
                const string err = TakeErrors();
                if ( err.empty() && json.empty() ) return Result( j.id, "Non-finite or oversized result vector", "" );
                return Result( j.id, err, json );
            }
            if ( !need( 2 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_Li.find( j.a );
            if ( it == kApi_Li.end() ) return missing();
            const string json = LiveDoubleArray( it->second( items[0], b ) );
            const string err = TakeErrors();
            if ( err.empty() && json.empty() ) return Result( j.id, "Non-finite or oversized result vector", "" );
            return Result( j.id, err, json );
        }
        if ( shape == "E" )
        {
            if ( !need( 1 ) ) return missing();
            const auto it = kApi_E.find( j.a );
            if ( it == kApi_E.end() ) return missing();
            const vec3d v = it->second( items[0] );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "sdd" )
        {
            if ( !need( 3 ) ) return missing();
            double b, c;
            if ( !as_double( 1, b ) || !as_double( 2, c ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_sdd.find( j.a );
            if ( it == kApi_sdd.end() ) return missing();
            it->second( items[0], b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Vs" )
        {
            if ( !need( 1 ) ) return missing();
            const auto it = kApi_Vs.find( j.a );
            if ( it == kApi_Vs.end() ) return missing();
            return Result( j.id, TakeErrors(), LiveStringArray( it->second( items[0] ) ) );
        }
        if ( shape == "ss" || shape == "SS" )
        {
            if ( !need( 2 ) ) return missing();
            if ( shape == "ss" )
            {
                if ( !call_void_string_string( kApi_ss ) ) return missing();
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_SS.find( j.a );
            if ( it == kApi_SS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1] ) ) );
        }
        if ( shape == "i" || shape == "N" || shape == "Vi" )
        {
            if ( !need( 1 ) ) return missing();
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "i" )
            {
                const auto it = kApi_i.find( j.a );
                if ( it == kApi_i.end() ) return missing();
                it->second( a );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "N" )
            {
                const auto it = kApi_N.find( j.a );
                if ( it == kApi_N.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( a ) ) );
            }
            const auto it = kApi_Vi.find( j.a );
            if ( it == kApi_Vi.end() ) return missing();
            return Result( j.id, TakeErrors(), LiveStringArray( it->second( a ) ) );
        }
        if ( shape == "n" || shape == "Ii" )
        {
            if ( !need( 2 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "n" )
            {
                const auto it = kApi_n.find( j.a );
                if ( it == kApi_n.end() ) return missing();
                it->second( items[0], b );
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_Ii.find( j.a );
            if ( it == kApi_Ii.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b ) ) );
        }
        if ( shape == "Si" )
        {
            if ( !need( 2 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_Si.find( j.a );
            if ( it == kApi_Si.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], b ) ) );
        }
        if ( shape == "sb" || shape == "sd" )
        {
            if ( !need( 2 ) ) return missing();
            if ( shape == "sb" )
            {
                bool b;
                if ( !as_bool( 1, b ) ) return Result( j.id, "Invalid boolean argument", "" );
                const auto it = kApi_sb.find( j.a );
                if ( it == kApi_sb.end() ) return missing();
                it->second( items[0], b );
                return Result( j.id, TakeErrors(), "null" );
            }
            double b;
            if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_sd.find( j.a );
            if ( it == kApi_sd.end() ) return missing();
            it->second( items[0], b );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ns" )
        {
            if ( !need( 2 ) ) return missing();
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_ns.find( j.a );
            if ( it == kApi_ns.end() ) return missing();
            it->second( a, items[1] );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "nn" || shape == "ib" )
        {
            if ( !need( 2 ) ) return missing();
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "nn" )
            {
                int b;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_nn.find( j.a );
                if ( it == kApi_nn.end() ) return missing();
                it->second( a, b );
                return Result( j.id, TakeErrors(), "null" );
            }
            bool b;
            if ( !as_bool( 1, b ) ) return Result( j.id, "Invalid boolean argument", "" );
            const auto it = kApi_ib.find( j.a );
            if ( it == kApi_ib.end() ) return missing();
            it->second( a, b );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sis" || shape == "sii" )
        {
            if ( !need( 3 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "sis" )
            {
                const auto it = kApi_sis.find( j.a );
                if ( it == kApi_sis.end() ) return missing();
                it->second( items[0], b, items[2] );
                return Result( j.id, TakeErrors(), "null" );
            }
            int c;
            if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sii.find( j.a );
            if ( it == kApi_sii.end() ) return missing();
            it->second( items[0], b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "b" )
        {
            if ( !need( 1 ) ) return missing();
            bool a;
            if ( !as_bool( 0, a ) ) return Result( j.id, "Invalid boolean argument", "" );
            const auto it = kApi_b.find( j.a );
            if ( it == kApi_b.end() ) return missing();
            it->second( a );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ddd" )
        {
            if ( !need( 3 ) ) return missing();
            double a = 0, b = 0, c = 0;
            if ( !as_double( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) )
                return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_ddd.find( j.a );
            if ( it == kApi_ddd.end() ) return missing();
            it->second( a, b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "iii" || shape == "iiiS" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0, b = 0, c = 0;
            if ( !as_int( 0, a ) || !as_int( 1, b ) || !as_int( 2, c ) )
                return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "iii" )
            {
                const auto it = kApi_iii.find( j.a );
                if ( it == kApi_iii.end() ) return missing();
                it->second( a, b, c );
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_iiiS.find( j.a );
            if ( it == kApi_iiiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, b, c ) ) );
        }
        if ( shape == "ibi" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0, c = 0;
            bool b = false;
            if ( !as_int( 0, a ) || !as_bool( 1, b ) || !as_int( 2, c ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_ibi.find( j.a );
            if ( it == kApi_ibi.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, b, c ) ) );
        }
        if ( shape == "id" || shape == "iddd" || shape == "iE" || shape == "iEddddb" )
        {
            const size_t count = shape == "id" ? 2 : ( shape == "iddd" ? 4 : ( shape == "iE" ? 2 : 7 ) );
            if ( !need( count ) ) return missing();
            int a = 0;
            double d1 = 0, d2 = 0, d3 = 0, d4 = 0;
            vec3d v;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "id" )
            {
                if ( !as_double( 1, d1 ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_id.find( j.a );
                if ( it == kApi_id.end() ) return missing();
                it->second( a, d1 );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "iddd" )
            {
                if ( !as_double( 1, d1 ) || !as_double( 2, d2 ) || !as_double( 3, d3 ) )
                    return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_iddd.find( j.a );
                if ( it == kApi_iddd.end() ) return missing();
                it->second( a, d1, d2, d3 );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( !as_vec3d( 1, v ) ) return Result( j.id, "Invalid vec3d argument", "" );
            if ( shape == "iE" )
            {
                const auto it = kApi_iE.find( j.a );
                if ( it == kApi_iE.end() ) return missing();
                it->second( a, v );
                return Result( j.id, TakeErrors(), "null" );
            }
            bool scale_translations = false;
            if ( !as_double( 2, d1 ) || !as_double( 3, d2 ) || !as_double( 4, d3 ) ||
                 !as_double( 5, d4 ) || !as_bool( 6, scale_translations ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_iEddddb.find( j.a );
            if ( it == kApi_iEddddb.end() ) return missing();
            it->second( a, v, d1, d2, d3, d4, scale_translations );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ssiS" || shape == "sisiS" || shape == "sssiS" )
        {
            const size_t count = shape == "ssiS" ? 3 : 4;
            if ( !need( count ) ) return missing();
            int number = 0;
            if ( shape == "ssiS" )
            {
                if ( !as_int( 2, number ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_ssiS.find( j.a );
                if ( it == kApi_ssiS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1], number ) ) );
            }
            if ( shape == "sisiS" )
            {
                if ( !as_int( 1, number ) ) return Result( j.id, "Invalid integer argument", "" );
                int d = 0;
                if ( !as_int( 3, d ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_sisiS.find( j.a );
                if ( it == kApi_sisiS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0], number, items[2], d ) ) );
            }
            if ( !as_int( 3, number ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sssiS.find( j.a );
            if ( it == kApi_sssiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1], items[2], number ) ) );
        }
        if ( shape == "siiI" || shape == "ssiI" || shape == "siiE" || shape == "ssiE" )
        {
            if ( !need( 3 ) ) return missing();
            int c = 0;
            if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siiI" || shape == "siiE" )
            {
                int b = 0;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                if ( shape == "siiI" )
                {
                    const auto it = kApi_siiI.find( j.a );
                    if ( it == kApi_siiI.end() ) return missing();
                    return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c ) ) );
                }
                const auto it = kApi_siiE.find( j.a );
                if ( it == kApi_siiE.end() ) return missing();
                const vec3d v = it->second( items[0], b, c );
                return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
            }
            if ( shape == "ssiI" )
            {
                const auto it = kApi_ssiI.find( j.a );
                if ( it == kApi_ssiI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], items[1], c ) ) );
            }
            const auto it = kApi_ssiE.find( j.a );
            if ( it == kApi_ssiE.end() ) return missing();
            const vec3d v = it->second( items[0], items[1], c );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "siEiidd" )
        {
            if ( !need( 7 ) ) return missing();
            int b = 0, d = 0, e = 0;
            double f = 0, g = 0;
            vec3d c;
            if ( !as_int( 1, b ) || !as_vec3d( 2, c ) || !as_int( 3, d ) || !as_int( 4, e ) ||
                 !as_double( 5, f ) || !as_double( 6, g ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_siEiidd.find( j.a );
            if ( it == kApi_siEiidd.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c, d, e, f, g ) ) );
        }
        if ( shape == "siEdI" || shape == "siEddI" )
        {
            if ( shape == "siEdI" ? !need( 4 ) : !need( 5 ) ) return missing();
            int b = 0;
            double d = 0, e = 0;
            vec3d c;
            if ( !as_int( 1, b ) || !as_vec3d( 2, c ) || !as_double( 3, d ) )
                return Result( j.id, "Invalid argument", "" );
            if ( shape == "siEdI" )
            {
                const auto it = kApi_siEdI.find( j.a );
                if ( it == kApi_siEdI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c, d ) ) );
            }
            if ( !as_double( 4, e ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_siEddI.find( j.a );
            if ( it == kApi_siEddI.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c, d, e ) ) );
        }
        if ( shape == "sivd" || shape == "sivL" || shape == "sivdd" || shape == "sivLL" )
        {
            const bool two_values = shape == "sivdd" || shape == "sivLL";
            const size_t count = two_values ? 5 : ( shape == "sivL" ? 4 : ( shape == "sivd" ? 4 : 4 ) );
            if ( !need( count ) ) return missing();
            int b = 0;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            vector< vec3d > points;
            if ( !as_vec3d_list( items[2], points ) ) return Result( j.id, "Invalid point list", "" );
            double d = 0, e = 0;
            vector< double > first, second;
            if ( shape == "sivd" || shape == "sivdd" )
            {
                if ( !as_double( 3, d ) ) return Result( j.id, "Invalid numeric argument", "" );
                if ( two_values && !as_double( 4, e ) ) return Result( j.id, "Invalid numeric argument", "" );
            }
            else
            {
                if ( !as_double_list( items[3], first ) ) return Result( j.id, "Invalid numeric list", "" );
                if ( shape == "sivLL" && !as_double_list( items[4], second ) )
                    return Result( j.id, "Invalid numeric list", "" );
            }
            if ( shape == "sivd" )
            {
                const auto it = kApi_sivd.find( j.a );
                if ( it == kApi_sivd.end() ) return missing();
                it->second( items[0], b, points, d );
            }
            else if ( shape == "sivL" )
            {
                const auto it = kApi_sivL.find( j.a );
                if ( it == kApi_sivL.end() ) return missing();
                it->second( items[0], b, points, first );
            }
            else if ( shape == "sivdd" )
            {
                const auto it = kApi_sivdd.find( j.a );
                if ( it == kApi_sivdd.end() ) return missing();
                it->second( items[0], b, points, d, e );
            }
            else
            {
                const auto it = kApi_sivLL.find( j.a );
                if ( it == kApi_sivLL.end() ) return missing();
                it->second( items[0], b, points, first, second );
            }
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "nnI" )
        {
            if ( !need( 2 ) ) return missing();
            int a = 0, b = 0;
            if ( !as_int( 0, a ) || !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_nnI.find( j.a );
            if ( it == kApi_nnI.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( a, b ) ) );
        }
        if ( shape == "idd" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0;
            double b = 0, c = 0;
            if ( !as_int( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_idd.find( j.a );
            if ( it == kApi_idd.end() ) return missing();
            it->second( a, b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "iEv" )
        {
            if ( !need( 1 ) ) return missing();
            int a = 0;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_iEv.find( j.a );
            if ( it == kApi_iEv.end() ) return missing();
            const vec3d v = it->second( a );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "isidddd" )
        {
            if ( !need( 7 ) ) return missing();
            int a = 0, c = 0;
            double d = 0, e = 0, f = 0, g = 0;
            if ( !as_int( 0, a ) || !as_int( 2, c ) || !as_double( 3, d ) || !as_double( 4, e ) ||
                 !as_double( 5, f ) || !as_double( 6, g ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_isidddd.find( j.a );
            if ( it == kApi_isidddd.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, items[1], c, d, e, f, g ) ) );
        }
        if ( shape == "Vii" )
        {
            if ( !need( 2 ) ) return missing();
            vector< int > ids;
            size_t pos = 0;
            const string &text = items[0];
            while ( pos <= text.size() )
            {
                const size_t nl = text.find( '\n', pos );
                const string entry = text.substr( pos, nl == string::npos ? string::npos : nl - pos );
                if ( !entry.empty() )
                {
                    char *end = nullptr;
                    const long value = std::strtol( entry.c_str(), &end, 10 );
                    if ( end != entry.c_str() + entry.size() || value < -2147483648L || value > 2147483647L )
                        return Result( j.id, "Invalid index list", "" );
                    ids.push_back( static_cast< int >( value ) );
                }
                if ( nl == string::npos ) break;
                pos = nl + 1;
            }
            int group = 0;
            if ( !as_int( 1, group ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_Vii.find( j.a );
            if ( it == kApi_Vii.end() ) return missing();
            it->second( ids, group );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Vint0" )
        {
            if ( !need( 0 ) ) return missing();
            const auto it = kApi_Vint0.find( j.a );
            if ( it == kApi_Vint0.end() ) return missing();
            const vector< int > values = it->second();
            string out = "[";
            for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + std::to_string( values[i] );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "sivB" )
        {
            if ( !need( 3 ) ) return missing();
            int b = 0;
            vector< vec3d > points;
            if ( !as_int( 1, b ) || !as_vec3d_list( items[2], points ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sivB.find( j.a );
            if ( it == kApi_sivB.end() ) return missing();
            const vector< bool > flags = it->second( items[0], b, points );
            string out = "[";
            for ( size_t i = 0; i < flags.size(); ++i ) out += ( i ? "," : "" ) + string( flags[i] ? "true" : "false" );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "EEii" )
        {
            if ( !need( 4 ) ) return missing();
            vec3d a, b;
            int c = 0, d = 0;
            if ( !as_vec3d( 0, a ) || !as_vec3d( 1, b ) || !as_int( 2, c ) || !as_int( 3, d ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_EEii.find( j.a );
            if ( it == kApi_EEii.end() ) return missing();
            const vector< vec3d > points = it->second( a, b, c, d );
            const string out = LiveVec3dArray( points );
            if ( out.empty() && !points.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "vEE" )
        {
            if ( !need( 3 ) ) return missing();
            vector< vec3d > points;
            vec3d b, c;
            if ( !as_vec3d_list( items[0], points ) || !as_vec3d( 1, b ) || !as_vec3d( 2, c ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_vEE.find( j.a );
            if ( it == kApi_vEE.end() ) return missing();
            const vector< double > values = it->second( points, b, c );
            const string out = LiveDoubleArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "EiD" )
        {
            if ( !need( 2 ) ) return missing();
            vec3d a;
            int b = 0;
            if ( !as_vec3d( 0, a ) || !as_int( 1, b ) ) return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_EiD.find( j.a );
            if ( it == kApi_EiD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( a, b ) ) );
        }
        if ( shape == "ddddv" )
        {
            if ( !need( 5 ) ) return missing();
            double a = 0, b = 0, c = 0, d = 0;
            vector< vec3d > points;
            if ( !as_double( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) || !as_double( 3, d ) ||
                 !as_vec3d_list( items[4], points ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_ddddv.find( j.a );
            if ( it == kApi_ddddv.end() ) return missing();
            const vector< double > values = it->second( a, b, c, d, points );
            const string out = LiveDoubleArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "siLLL" || shape == "siiLL" )
        {
            if ( !need( 5 ) ) return missing();
            int b = 0, c = 0;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            vector< double > first, second;
            if ( shape == "siLLL" )
            {
                vector< double > third;
                if ( !as_double_list( items[2], first ) || !as_double_list( items[3], second ) ||
                     !as_double_list( items[4], third ) )
                    return Result( j.id, "Invalid numeric list", "" );
                const auto it = kApi_siLLL.find( j.a );
                if ( it == kApi_siLLL.end() ) return missing();
                const vector< vec3d > points = it->second( items[0], b, first, second, third );
                const string out = LiveVec3dArray( points );
                if ( out.empty() && !points.empty() ) return Result( j.id, "Non-finite vector result", "" );
                return Result( j.id, TakeErrors(), out );
            }
            if ( !as_int( 2, c ) || c < 0 ) return Result( j.id, "Invalid integer argument", "" );
            if ( !as_double_list( items[3], first ) || !as_double_list( items[4], second ) )
                return Result( j.id, "Invalid numeric list", "" );
            const auto it = kApi_siiLL.find( j.a );
            if ( it == kApi_siiLL.end() ) return missing();
            const vector< vec3d > points = it->second( items[0], b, c, first, second );
            const string out = LiveVec3dArray( points );
            if ( out.empty() && !points.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "siLLi" )
        {
            if ( !need( 5 ) ) return missing();
            int b = 0, e = 0;
            vector< double > first, second;
            if ( !as_int( 1, b ) || !as_double_list( items[2], first ) ||
                 !as_double_list( items[3], second ) || !as_int( 4, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_siLLi.find( j.a );
            if ( it == kApi_siLLi.end() ) return missing();
            it->second( items[0], b, first, second, e );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ssd" )
        {
            if ( !need( 3 ) ) return missing();
            double c = 0;
            if ( !as_double( 2, c ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_ssd.find( j.a );
            if ( it == kApi_ssd.end() ) return missing();
            it->second( items[0], items[1], c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ssI" || shape == "ssB" )
        {
            if ( !need( 2 ) ) return missing();
            if ( shape == "ssI" )
            {
                const auto it = kApi_ssI.find( j.a );
                if ( it == kApi_ssI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], items[1] ) ) );
            }
            const auto it = kApi_ssB.find( j.a );
            if ( it == kApi_ssB.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second( items[0], items[1] ) ? "true" : "false" );
        }
        if ( shape == "iB" )
        {
            if ( !need( 1 ) ) return missing();
            int a = 0;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_iB.find( j.a );
            if ( it == kApi_iB.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second( a ) ? "true" : "false" );
        }
        if ( shape == "iVint" || shape == "siVint" )
        {
            if ( shape == "iVint" ? !need( 1 ) : !need( 2 ) ) return missing();
            vector< int > values;
            if ( shape == "iVint" )
            {
                int a = 0;
                if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_iVint.find( j.a );
                if ( it == kApi_iVint.end() ) return missing();
                values = it->second( a );
            }
            else
            {
                int b = 0;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_siVint.find( j.a );
                if ( it == kApi_siVint.end() ) return missing();
                values = it->second( items[0], b );
            }
            string out = "[";
            for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + std::to_string( values[i] );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "sddS" || shape == "idS" || shape == "sdI" || shape == "sidI" )
        {
            double number = 0;
            if ( shape == "sddS" )
            {
                if ( !need( 3 ) ) return missing();
                double b = 0, c = 0;
                if ( !as_double( 1, b ) || !as_double( 2, c ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_sddS.find( j.a );
                if ( it == kApi_sddS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0], b, c ) ) );
            }
            if ( shape == "idS" )
            {
                if ( !need( 2 ) ) return missing();
                int a = 0;
                if ( !as_int( 0, a ) || !as_double( 1, number ) ) return Result( j.id, "Invalid argument", "" );
                const auto it = kApi_idS.find( j.a );
                if ( it == kApi_idS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( a, number ) ) );
            }
            if ( shape == "sdI" )
            {
                if ( !need( 2 ) ) return missing();
                if ( !as_double( 1, number ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_sdI.find( j.a );
                if ( it == kApi_sdI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], number ) ) );
            }
            if ( !need( 3 ) ) return missing();
            int b = 0;
            if ( !as_int( 1, b ) || !as_double( 2, number ) ) return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sidI.find( j.a );
            if ( it == kApi_sidI.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, number ) ) );
        }
        if ( shape == "issS" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_issS.find( j.a );
            if ( it == kApi_issS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, items[1], items[2] ) ) );
        }
        if ( shape == "isi" || shape == "ssii" )
        {
            if ( !need( shape == "isi" ? 3 : 4 ) ) return missing();
            if ( shape == "isi" )
            {
                int a = 0, c = 0;
                if ( !as_int( 0, a ) || !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_isi.find( j.a );
                if ( it == kApi_isi.end() ) return missing();
                it->second( a, items[1], c );
                return Result( j.id, TakeErrors(), "null" );
            }
            int c = 0, d = 0;
            if ( !as_int( 2, c ) || !as_int( 3, d ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_ssii.find( j.a );
            if ( it == kApi_ssii.end() ) return missing();
            it->second( items[0], items[1], c, d );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sibsD" || shape == "sdbibsD" )
        {
            if ( shape == "sibsD" )
            {
                if ( !need( 4 ) ) return missing();
                int b = 0;
                bool c = false;
                if ( !as_int( 1, b ) || !as_bool( 2, c ) ) return Result( j.id, "Invalid argument", "" );
                const auto it = kApi_sibsD.find( j.a );
                if ( it == kApi_sibsD.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( items[0], b, c, items[3] ) ) );
            }
            if ( !need( 6 ) ) return missing();
            double b = 0;
            bool c = false, e = false;
            int d = 0;
            if ( !as_double( 1, b ) || !as_bool( 2, c ) || !as_int( 3, d ) || !as_bool( 4, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sdbibsD.find( j.a );
            if ( it == kApi_sdbibsD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( items[0], b, c, d, e, items[5] ) ) );
        }
        if ( shape == "sssd" || shape == "sssD" )
        {
            if ( shape == "sssd" )
            {
                if ( !need( 4 ) ) return missing();
                double d = 0;
                if ( !as_double( 3, d ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_sssd.find( j.a );
                if ( it == kApi_sssd.end() ) return missing();
                it->second( items[0], items[1], items[2], d );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( !need( 3 ) ) return missing();
            const auto it = kApi_sssD.find( j.a );
            if ( it == kApi_sssD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( items[0], items[1], items[2] ) ) );
        }
        if ( shape == "svL" )
        {
            if ( !need( 2 ) ) return missing();
            vector< double > values;
            if ( !as_double_list( items[1], values ) ) return Result( j.id, "Invalid numeric list", "" );
            const auto it = kApi_svL.find( j.a );
            if ( it == kApi_svL.end() ) return missing();
            it->second( items[0], values );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sEEEEdd" )
        {
            if ( !need( 7 ) ) return missing();
            vec3d b, c, d, e;
            double f = 0, g = 0;
            if ( !as_vec3d( 1, b ) || !as_vec3d( 2, c ) || !as_vec3d( 3, d ) || !as_vec3d( 4, e ) ||
                 !as_double( 5, f ) || !as_double( 6, g ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sEEEEdd.find( j.a );
            if ( it == kApi_sEEEEdd.end() ) return missing();
            it->second( items[0], b, c, d, e, f, g );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "siibb" )
        {
            if ( !need( 5 ) ) return missing();
            int b = 0, c = 0;
            bool d = false, e = false;
            if ( !as_int( 1, b ) || !as_int( 2, c ) || !as_bool( 3, d ) || !as_bool( 4, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_siibb.find( j.a );
            if ( it == kApi_siibb.end() ) return missing();
            it->second( items[0], b, c, d, e );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sss" )
        {
            if ( !need( 3 ) ) return missing();
            const auto it = kApi_sss.find( j.a );
            if ( it == kApi_sss.end() ) return missing();
            it->second( items[0], items[1], items[2] );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "siis" || shape == "siid" )
        {
            if ( !need( 4 ) ) return missing();
            int b = 0, c = 0;
            if ( !as_int( 1, b ) || !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siis" )
            {
                const auto it = kApi_siis.find( j.a );
                if ( it == kApi_siis.end() ) return missing();
                it->second( items[0], b, c, items[3] );
                return Result( j.id, TakeErrors(), "null" );
            }
            double d = 0;
            if ( !as_double( 3, d ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_siid.find( j.a );
            if ( it == kApi_siid.end() ) return missing();
            it->second( items[0], b, c, d );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "siiD" || shape == "siD" )
        {
            if ( shape == "siiD" ? !need( 3 ) : !need( 2 ) ) return missing();
            int b = 0;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siiD" )
            {
                int c = 0;
                if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_siiD.find( j.a );
                if ( it == kApi_siiD.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( items[0], b, c ) ) );
            }
            const auto it = kApi_siD.find( j.a );
            if ( it == kApi_siD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( items[0], b ) ) );
        }
        if ( shape == "sid" )
        {
            if ( !need( 3 ) ) return missing();
            int b = 0;
            double c = 0;
            if ( !as_int( 1, b ) || !as_double( 2, c ) ) return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sid.find( j.a );
            if ( it == kApi_sid.end() ) return missing();
            it->second( items[0], b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sisi" )
        {
            if ( !need( 4 ) ) return missing();
            int b = 0, d = 0;
            if ( !as_int( 1, b ) || !as_int( 3, d ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sisi.find( j.a );
            if ( it == kApi_sisi.end() ) return missing();
            it->second( items[0], b, items[2], d );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sssissiS" )
        {
            if ( !need( 7 ) ) return missing();
            int d = 0, g = 0;
            if ( !as_int( 3, d ) || !as_int( 6, g ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sssissiS.find( j.a );
            if ( it == kApi_sssissiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1], items[2], d, items[4], items[5], g ) ) );
        }
        if ( shape == "svv" || shape == "siv" || shape == "ssvi" )
        {
            if ( !need( shape == "ssvi" ? 4 : 3 ) ) return missing();
            int number = 0;
            if ( shape == "siv" && !as_int( 1, number ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "ssvi" && !as_int( 3, number ) ) return Result( j.id, "Invalid integer argument", "" );
            vector< vec3d > first;
            if ( !as_vec3d_list( items[shape == "svv" ? 1 : 2], first ) ) return Result( j.id, "Invalid point list", "" );
            if ( shape == "svv" )
            {
                vector< vec3d > second;
                if ( !as_vec3d_list( items[2], second ) ) return Result( j.id, "Invalid point list", "" );
                const auto it = kApi_svv.find( j.a );
                if ( it == kApi_svv.end() ) return missing();
                it->second( items[0], first, second );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "siv" )
            {
                const auto it = kApi_siv.find( j.a );
                if ( it == kApi_siv.end() ) return missing();
                it->second( items[0], number, first );
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_ssvi.find( j.a );
            if ( it == kApi_ssvi.end() ) return missing();
            it->second( items[0], items[1], first, number );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Evd" || shape == "Evs" || shape == "EvsI" || shape == "idddb" || shape == "idddd" )
        {
            const size_t count = ( shape == "Evd" || shape == "Evs" ) ? 2 : ( shape == "EvsI" ? 3 : 5 );
            if ( !need( count ) ) return missing();
            vector< vec3d > values;
            if ( shape == "Evd" )
            {
                double b = 0;
                if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_Evd.find( j.a );
                if ( it == kApi_Evd.end() ) return missing();
                values = it->second( items[0], b );
            }
            else if ( shape == "Evs" )
            {
                const auto it = kApi_Evs.find( j.a );
                if ( it == kApi_Evs.end() ) return missing();
                values = it->second( items[0], items[1] );
            }
            else if ( shape == "EvsI" )
            {
                int c = 0;
                if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_EvsI.find( j.a );
                if ( it == kApi_EvsI.end() ) return missing();
                values = it->second( items[0], items[1], c );
            }
            else
            {
                int a = 0;
                double b = 0, c = 0, d = 0;
                if ( !as_int( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) || !as_double( 3, d ) )
                    return Result( j.id, "Invalid argument", "" );
                if ( shape == "idddb" )
                {
                    bool e = false;
                    if ( !as_bool( 4, e ) ) return Result( j.id, "Invalid boolean argument", "" );
                    const auto it = kApi_idddb.find( j.a );
                    if ( it == kApi_idddb.end() ) return missing();
                    values = it->second( a, b, c, d, e );
                }
                else
                {
                    double e = 0;
                    if ( !as_double( 4, e ) ) return Result( j.id, "Invalid numeric argument", "" );
                    const auto it = kApi_idddd.find( j.a );
                    if ( it == kApi_idddd.end() ) return missing();
                    values = it->second( a, b, c, d, e );
                }
            }
            const string out = LiveVec3dArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "iiEb" )
        {
            if ( !need( 4 ) ) return missing();
            int a = 0, b = 0;
            bool e = false;
            vec3d d;
            if ( !as_int( 0, a ) || !as_int( 1, b ) || !as_vec3d( 2, d ) || !as_bool( 3, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_iiEb.find( j.a );
            if ( it == kApi_iiEb.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, b, d, e ) ) );
        }
        return missing();
    }
        }();
        return true;
    }
    return false;
}
}
