#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
vector< string > SplitCsv( const string &s )
{
    vector< string > out;
    std::stringstream ss( s );
    string item;
    while ( std::getline( ss, item, ',' ) )
    {
        if ( !item.empty() )
        {
            out.push_back( item );
        }
    }
    return out;
}



#ifdef WEBVSP_SCRIPT_GUARD_TEST
// One-shot fault at the API boundary, only for guarded parameter reads.
string g_ParmReadFault;
string g_ParmReadFaultMessage;
// Arms belong to exactly one guarded write, including early-return paths.
string g_WriteErrorArmed, g_WriteErrorMode, g_WriteErrorActive, g_WriteErrorActiveMode;
void InjectWriteError( const char *point )
{
    if ( !g_GuardedWrite || g_WriteErrorActive != point ) return;
    g_WriteErrorActive.clear();
    auto &mgr = vsp::ErrorMgrSingleton::getInstance();
    if ( g_WriteErrorActiveMode == "mixed" )
        mgr.AddError( vsp::VSP_INVALID_PTR, "Injected write error" );
    mgr.AddError( vsp::VSP_INVALID_ID, "" );
}
void InjectParmReadFault( const char *point, bool guarded )
{
    if ( guarded && g_ParmReadFault == point )
    {
        g_ParmReadFault.clear();
        vsp::ErrorMgrSingleton::getInstance().AddError( vsp::VSP_INVALID_ID, g_ParmReadFaultMessage );
    }
}
#endif

// A present error with an empty message must not look like successful enumeration.
// Preserve legacy behavior outside guarded parameter reads.
string TakeParmErrors( bool guarded )
{
    bool had_errors = guarded && vsp::ErrorMgrSingleton::getInstance().GetNumTotalErrors() != 0;
    string err = TakeErrors();
    return had_errors && err.empty() ? "OpenVSP parameter API error (no message)" : err;
}

// Strict writes must distinguish an empty error description from no error. Keep
// TakeErrors and guarded read formatting unchanged for their existing callers.
DrainedErrors TakeWriteErrors()
{
    return DrainErrors( vsp::ErrorMgrSingleton::getInstance(), "OpenVSP API error (no message)" );
}

bool TakeOwnerErrors( bool strict, bool guarded_read, string &err )
{
    if ( strict )
    {
        DrainedErrors errors = TakeWriteErrors();
        err = errors.message;
        return errors.had_errors;
    }
    err = TakeParmErrors( guarded_read );
    return !err.empty();
}

DrainedErrors TakeScopedWriteErrors( bool guarded )
{
    if ( guarded ) return TakeWriteErrors();
    DrainedErrors errors;
    errors.message = TakeErrors();
    errors.had_errors = !errors.message.empty();
    return errors;
}

// Parameter owners must be reachable from the current model, not merely registered in
// the vehicle's geom store (which also contains clipboard copies).
bool CurrentModelGeom( const string &geom, string &err, MissingParmOwner *missing , bool strict  )
{
    vector< string > geoms = vsp::FindGeoms();
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectParmReadFault( "FindGeoms", missing != nullptr );
    if ( strict ) InjectWriteError( "FindGeoms" );
#endif
    if ( TakeOwnerErrors( strict, missing != nullptr, err ) ) return false;
    if ( std::find( geoms.begin(), geoms.end(), geom ) == geoms.end() )
    {
        err = "Geom not found in the current model: " + geom;
        if ( missing ) *missing = MissingParmOwner::Geom;
        return false;
    }
    return true;
}

// Only guarded parameter reads expose owner absence as a structured code. Other failures,
// including failed enumeration, retain the ordinary engine-error result.
void ParmReadFailure( const Job &j, const string &err, MissingParmOwner missing )
{
    if ( j.guarded && missing != MissingParmOwner::None )
    {
        const char *code = missing == MissingParmOwner::Geom ? "GEOMETRY_NOT_FOUND" : "CROSS_SECTION_NOT_FOUND";
        PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                       ",\"ok\":false,\"error\":" + Quote( err ) + ",\"code\":" + Quote( code ) + "}" );
    }
    else Result( j.id, err, "" );
}

// Enumerate only live XSecs reachable through a geom; a globally registered XSec may be a
// clipboard or otherwise not part of the current model. Propagate errors even for empty lists.
bool GeomXSecs( const string &geom, string &json, bool &found, const string &wanted, string &err, bool guarded , bool strict  )
{
    vector< string > surfaces = vsp::GetXSecSurfIDVec( geom );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectParmReadFault( "GetXSecSurfIDVec", guarded );
    if ( strict ) InjectWriteError( "GetXSecSurfIDVec" );
#endif
    if ( TakeOwnerErrors( strict, guarded, err ) ) return false;
    json = "[";
    for ( size_t s = 0; s < surfaces.size(); ++s )
    {
        int count = vsp::GetNumXSec( surfaces[s] );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectParmReadFault( "GetNumXSec", guarded );
        if ( strict ) InjectWriteError( "GetNumXSec" );
#endif
        if ( TakeOwnerErrors( strict, guarded, err ) ) return false;
        vector< string > ids;
        for ( int i = 0; i < count; ++i )
        {
            string id = vsp::GetXSec( surfaces[s], i );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
            InjectParmReadFault( "GetXSec", guarded );
            if ( strict ) InjectWriteError( "GetXSec" );
#endif
            if ( TakeOwnerErrors( strict, guarded, err ) ) return false;
            ids.push_back( id );
            if ( !wanted.empty() && id == wanted ) found = true;
        }
        json += ( s ? "," : "" ) + string( "{\"id\":" ) + Quote( surfaces[s] ) +
                ",\"xsecs\":" + StrArray( ids ) + "}";
    }
    json += "]";
    return true;
}

bool ParmIDs( bool xsec, const string &owner, vector< string > &ids, string &err, MissingParmOwner *missing , bool strict  )
{
    if ( xsec )
    {
        vector< string > geoms = vsp::FindGeoms();
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectParmReadFault( "FindGeoms", missing != nullptr );
        if ( strict ) InjectWriteError( "FindGeoms" );
#endif
        if ( TakeOwnerErrors( strict, missing != nullptr, err ) ) return false;
        bool found = false;
        for ( const string &geom : geoms )
        {
            string unused;
            if ( !GeomXSecs( geom, unused, found, owner, err, missing != nullptr, strict ) ) return false;
            if ( found ) break;
        }
        if ( !found )
        {
            err = "XSec not found in the current model: " + owner;
            if ( missing ) *missing = MissingParmOwner::XSec;
            return false;
        }
        ids = vsp::GetXSecParmIDs( owner );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        if ( strict ) InjectWriteError( "GetXSecParmIDs" );
#endif
    }
    else
    {
        if ( !CurrentModelGeom( owner, err, missing, strict ) ) return false;
        ids = vsp::GetGeomParmIDs( owner );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        if ( strict ) InjectWriteError( "GetGeomParmIDs" );
#endif
    }
    return !TakeOwnerErrors( strict, missing != nullptr, err );
}

string ParmMetadataJson( const string &id, double value, int type, const string &name, const string &group,
                         const string &container, double lower, double upper, bool active )
{
    return "{\"id\":" + Quote( id ) + ",\"value\":" + Num( value ) +
           ",\"type\":" + std::to_string( type ) + ",\"name\":" + Quote( name ) +
           ",\"group\":" + Quote( group ) + ",\"container\":" + Quote( container ) +
           ",\"lowerLimit\":" + Num( lower ) + ",\"upperLimit\":" + Num( upper ) +
           ",\"active\":" + ( active ? "true" : "false" ) + "}";
}

// Error stack entries persist across successful API calls, so inspect it before accepting any
// of the API's fallback values. Num renders NaN/infinity as JSON null, including for limits.
bool ParmMetadata( const string &id, string &json, string &err, bool guarded  )
{
    double value = vsp::GetParmVal( id );
    int type = vsp::GetParmType( id );
    string name = vsp::GetParmName( id );
    string group = vsp::GetParmGroupName( id );
    string container = vsp::GetParmContainer( id );
    double lower = vsp::GetParmLowerLimit( id );
    double upper = vsp::GetParmUpperLimit( id );
    bool active = vsp::GetParmActiveFlag( id );
    if ( !( err = TakeParmErrors( guarded ) ).empty() ) return false;
    json = ParmMetadataJson( id, value, type, name, group, container, lower, upper, active );
    return true;
}

// Resolve the one top-level fuselage Length parameter in a single engine job. Geometry
// linkable lists can include nested XSec containers, so name/group alone is insufficient.
// All matches are counted; silently choosing the first would hide ambiguous data.
bool FuselageLength( const string &geom, string &json, string &err, MissingParmOwner *missing  )
{
    if ( !CurrentModelGeom( geom, err, missing ) ) return false;
    Vehicle *veh = VehicleMgr.GetVehicle();
    Geom *g = veh ? veh->FindGeom( geom ) : nullptr;
    if ( !g )
    {
        err = "Geom not found in the current model: " + geom;
        return false;
    }
    if ( g->GetType().m_Type != FUSELAGE_GEOM_TYPE )
    {
        err = "Geom is not a fuselage: " + geom;
        return false;
    }
    vector< string > ids;
    if ( !ParmIDs( false, geom, ids, err, missing ) ) return false;
    std::set< string > unique;
    vector< string > matches;
    for ( const string &id : ids )
    {
        if ( id.empty() || !unique.insert( id ).second )
        {
            err = "Invalid or duplicate geometry parameter ID";
            return false;
        }
        string name = vsp::GetParmName( id );
        string group = vsp::GetParmGroupName( id );
        string container = vsp::GetParmContainer( id );
        if ( !( err = TakeParmErrors( missing != nullptr ) ).empty() ) return false;
        if ( name == "Length" && group == "Design" && container == geom ) matches.push_back( id );
    }
    if ( matches.size() != 1 )
    {
        err = "Fuselage Design/Length parameter is missing or ambiguous";
        return false;
    }
    return ParmMetadata( matches[0], json, err, missing != nullptr );
}

// Failures before the setter are known not to have written. After invoking it, even an API
// error may follow side effects; readback is informative but cannot establish atomicity.
void ParmWriteFailure( int id, const string &error, const string &outcome, const string &actual )
{
    // `actual` is spliced in as JSON; an empty string would produce invalid
    // output and poison every later response, so default it to null.
    const string payload = actual.empty() ? string( "null" ) : actual;
    if ( g_BatchCapture )
    {
        g_BatchCapture->ok = false;
        g_BatchCapture->error = error;
        g_BatchCapture->value_json = payload;
        return;
    }
    PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( id ) +
          ",\"ok\":false,\"error\":" + Quote( error ) + ",\"outcome\":" + Quote( outcome ) +
          ",\"actual\":" + payload + "}" );
}

void ScopedParmWrite( const Job &j, bool xsec )
{
    vector< string > ids;
    string err;
    if ( !ParmIDs( xsec, j.a, ids, err, nullptr, j.guarded ) )
        return ParmWriteFailure( j.id, err, "not_written", "null" );
    if ( std::find( ids.begin(), ids.end(), j.b ) == ids.end() )
        return ParmWriteFailure( j.id, "Parm is not linkable for the requested owner: " + j.b, "not_written", "null" );

    double old = vsp::GetParmVal( j.b );
    int type = vsp::GetParmType( j.b );
    double lower = vsp::GetParmLowerLimit( j.b );
    double upper = vsp::GetParmUpperLimit( j.b );
    bool active = vsp::GetParmActiveFlag( j.b );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectWriteError( "metadata" );
#endif
    DrainedErrors metadata_errors = TakeScopedWriteErrors( j.guarded );
    if ( metadata_errors.had_errors )
        return ParmWriteFailure( j.id, "Cannot read parm metadata: " + metadata_errors.message, "not_written", "null" );
    if ( !std::isfinite( j.value ) )
        return ParmWriteFailure( j.id, "Requested value must be finite", "not_written", Num( old ) );
    if ( !std::isfinite( old ) || std::isnan( lower ) || std::isnan( upper ) || lower > upper )
        return ParmWriteFailure( j.id, "Invalid parm value or limits", "not_written", Num( old ) );
    if ( !active )
        return ParmWriteFailure( j.id, "Parm is inactive", "not_written", Num( old ) );
    if ( j.value < lower || j.value > upper )
        return ParmWriteFailure( j.id, "Requested value is outside parm limits", "not_written", Num( old ) );

    switch ( type )
    {
    // The public API does not expose the quantization/paired-parameter constraints needed
    // for safe preflight; reject rather than let the setter silently change another value.
    case vsp::PARM_LIMITED_INT_TYPE:
    case vsp::PARM_POWER_INT_TYPE:
    case vsp::PARM_NOTEQ_TYPE:
        return ParmWriteFailure( j.id, "Parm type requires unsupported constraint validation", "not_written", Num( old ) );
    case vsp::PARM_INT_TYPE:
    case vsp::PARM_BOOL_TYPE:
        if ( std::trunc( j.value ) != j.value ||
             j.value < std::numeric_limits< int >::min() || j.value > std::numeric_limits< int >::max() ||
             ( type == vsp::PARM_BOOL_TYPE && j.value != 0 && j.value != 1 ) )
            return ParmWriteFailure( j.id, "Requested value is invalid for an integer or boolean parm", "not_written", Num( old ) );
        break;
    case vsp::PARM_DOUBLE_TYPE:
    case vsp::PARM_FRACTION_TYPE:
        break;
    default:
        return ParmWriteFailure( j.id, "Unsupported parm type: " + std::to_string( type ), "not_written", Num( old ) );
    }

    if ( !BeginGuardedWrite() ) return;
    vsp::SetParmValUpdate( j.b, j.value );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectWriteError( "setter" );
#endif
    DrainedErrors set_error = TakeScopedWriteErrors( j.guarded );
    double actual = vsp::GetParmVal( j.b );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectWriteError( "readback" );
#endif
    DrainedErrors read_error = TakeScopedWriteErrors( j.guarded );
    Watch( "Parameter change", true );
    if ( set_error.had_errors || read_error.had_errors || !std::isfinite( actual ) )
    {
        string message = !set_error.had_errors ? "" : "SetParmValUpdate failed: " + set_error.message;
        if ( read_error.had_errors ) message += ( message.empty() ? "" : "; " ) + string( "Readback failed: " ) + read_error.message;
        else if ( !std::isfinite( actual ) ) message += ( message.empty() ? "" : "; " ) + string( "Readback is non-finite" );
        return ParmWriteFailure( j.id, message, "unknown", !read_error.had_errors ? Num( actual ) : "null" );
    }
    if ( actual != j.value )
        return ParmWriteFailure( j.id, "Readback differs from requested value; update may have side effects", "different", Num( actual ) );
    Result( j.id, "", "{\"actual\":" + Num( actual ) + "}" );
}

// Parse without locale, signs, leading zeroes, or unsigned wraparound. Never access the
// Vehicle on the submitting thread; both this check and the operation run on its owner.
bool ParseModelEpoch( const string &text, uint64_t &epoch )
{
    if ( text.empty() || ( text.size() > 1 && text[0] == '0' ) ) return false;
    uint64_t n = 0;
    for ( char c : text )
    {
        if ( c < '0' || c > '9' ) return false;
        unsigned digit = static_cast< unsigned >( c - '0' );
        if ( n > ( std::numeric_limits< uint64_t >::max() - digit ) / 10 ) return false;
        n = n * 10 + digit;
    }
    epoch = n;
    return true;
}

// Length-prefixed UTF-8 packet: "<count>;<len>:<bytes>...". Lengths count bytes,
// so fields may hold delimiters and newlines. Shared with the live API operations.
bool LivePacket( const string &text, vector< string > &items )
{
    size_t pos = 0;
    auto number = [&]( char stop, size_t &value )
    {
        size_t start = pos;
        value = 0;
        while ( pos < text.size() && text[pos] >= '0' && text[pos] <= '9' )
        {
            if ( pos - start == 9 ) return false;
            value = value * 10 + static_cast< size_t >( text[pos++] - '0' );
        }
        if ( start == pos || pos >= text.size() || text[pos] != stop ) return false;
        ++pos;
        return true;
    };
    size_t count;
    if ( !number( ';', count ) || count > 1024 ) return false;
    items.clear();
    items.reserve( count );
    for ( size_t i = 0; i < count; ++i )
    {
        size_t len;
        if ( !number( ':', len ) || len > text.size() - pos ) return false;
        items.push_back( text.substr( pos, len ) );
        pos += len;
    }
    return pos == text.size();
}


}
