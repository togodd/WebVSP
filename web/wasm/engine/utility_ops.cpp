#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
bool TryUtilityOps( const Job &j )
{

    if ( j.op == "liveXSecTangentU" || j.op == "liveXSecTangentW" )
    {
        [&]() {
{
        vector< double > v;
        double u, w;
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos || !live_numbers( j.b, v ) || v.size() != 2 ) return Result( j.id, "Invalid surface query arguments", "" );
        u = v[0]; w = v[1];
        const vec3d t = j.op == "liveXSecTangentU" ? vsp::CompTanU01( j.a, static_cast<int>( j.value ), u, w )
                                                   : vsp::CompTanW01( j.a, static_cast<int>( j.value ), u, w );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( t.x() ) + "," + Num( t.y() ) + "," + Num( t.z() ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCompareGeomSurfaces" )
    {
        [&]() {
{
        const double diff = vsp::CompareGeomSurfaces( j.a, j.b );
        return Result( j.id, TakeErrors(), Num( diff ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveInsideSurf" )
    {
        [&]() {
{
        vector< double > v;
        if ( !live_numbers( j.b, v ) || v.size() != 3 ) return Result( j.id, "Invalid surface point", "" );
        const bool inside = vsp::InsideSurf( j.a, static_cast<int>( j.value ), vec3d( v[0], v[1], v[2] ) );
        return Result( j.id, TakeErrors(), inside ? "true" : "false" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCompPntRST" )
    {
        [&]() {
{
        vector< double > v;
        if ( !live_numbers( j.b, v ) || v.size() != 3 ) return Result( j.id, "Invalid RST coordinates", "" );
        const vec3d p = vsp::CompPntRST( j.a, static_cast<int>( j.value ), v[0], v[1], v[2] );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( p.x() ) + "," + Num( p.y() ) + "," + Num( p.z() ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveConvertRSTtoLMN" || j.op == "liveConvertLMNtoRST" )
    {
        [&]() {
{
        vector< double > v;
        if ( !live_numbers( j.b, v ) || v.size() != 3 ) return Result( j.id, "Invalid coordinates", "" );
        double o1 = 0, o2 = 0, o3 = 0;
        if ( j.op == "liveConvertRSTtoLMN" )
            vsp::ConvertRSTtoLMN( j.a, static_cast<int>( j.value ), v[0], v[1], v[2], o1, o2, o3 );
        else
            vsp::ConvertLMNtoRST( j.a, static_cast<int>( j.value ), v[0], v[1], v[2], o1, o2, o3 );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( o1 ) + "," + Num( o2 ) + "," + Num( o3 ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveProjPnt01Guess" || j.op == "liveAxisProjPnt01" || j.op == "liveAxisProjPnt01Guess" )
    {
        [&]() {
{
        // b = x, y, z [, u0, w0]; value = surface index; c is not available, so the
        // axis variant packs iaxis first in b and the surface index in value.
        vector< double > v;
        if ( !live_numbers( j.b, v ) ) return Result( j.id, "Invalid projection arguments", "" );
        const vec3d pt = v.size() >= 3 ? vec3d( v[0], v[1], v[2] ) : vec3d();
        double u = 0, w = 0;
        double d = 0;
        if ( j.op == "liveProjPnt01Guess" )
        {
            if ( v.size() != 5 ) return Result( j.id, "Invalid projection arguments", "" );
            d = vsp::ProjPnt01Guess( j.a, static_cast<int>( j.value ), pt, v[3], v[4], u, w );
        }
        else if ( j.op == "liveAxisProjPnt01" )
        {
            if ( v.size() != 4 ) return Result( j.id, "Invalid projection arguments", "" );
            d = vsp::AxisProjPnt01( j.a, static_cast<int>( j.value ), static_cast<int>( v[3] ), pt, u, w );
        }
        else
        {
            if ( v.size() != 6 ) return Result( j.id, "Invalid projection arguments", "" );
            d = vsp::AxisProjPnt01Guess( j.a, static_cast<int>( j.value ), static_cast<int>( v[3] ), pt, v[4], v[5], u, w );
        }
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + Num( u ) + "," + Num( w ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveProjPnt01I" || j.op == "liveAxisProjPnt01I" )
    {
        [&]() {
{
        vector< double > v;
        const bool axis = j.op == "liveAxisProjPnt01I";
        if ( !live_numbers( j.b, v ) || v.size() != ( axis ? 4u : 3u ) )
            return Result( j.id, "Invalid projection arguments", "" );
        const vec3d pt( v[0], v[1], v[2] );
        int surf = 0;
        double u = 0, w = 0;
        double d;
        if ( !axis ) d = vsp::ProjPnt01I( j.a, pt, surf, u, w );
        else d = vsp::AxisProjPnt01I( j.a, static_cast<int>( v[3] ), pt, surf, u, w );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + std::to_string( surf ) + "," + Num( u ) + "," + Num( w ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveFindRST" || j.op == "liveFindRSTGuess" )
    {
        [&]() {
{
        vector< double > v;
        if ( !live_numbers( j.b, v ) ) return Result( j.id, "Invalid RST query arguments", "" );
        const bool guess = j.op == "liveFindRSTGuess";
        if ( guess ? v.size() != 6 : v.size() != 3 ) return Result( j.id, "Invalid RST query arguments", "" );
        const vec3d pt( v[0], v[1], v[2] );
        double r = 0, s = 0, t = 0;
        const double d = guess
            ? vsp::FindRSTGuess( j.a, static_cast<int>( j.value ), pt, v[3], v[4], v[5], r, s, t )
            : vsp::FindRST( j.a, static_cast<int>( j.value ), pt, r, s, t );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + Num( r ) + "," + Num( s ) + "," + Num( t ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCompVecPnt01" || j.op == "liveCompVecNorm01" )
    {
        [&]() {
{
        // b is the ID-free packet: [surface, u0..un-1, w0..wn-1] as decimals.
        vector< string > items;
        if ( !LivePacket( j.b, items ) || items.size() < 3 || items.size() % 2 == 0 )
            return Result( j.id, "Invalid surface query arguments", "" );
        char *end = nullptr;
        const long index = std::strtol( items[0].c_str(), &end, 10 );
        if ( items[0].empty() || end != items[0].c_str() + items[0].size() ||
             index < std::numeric_limits<int>::min() || index > std::numeric_limits<int>::max() )
            return Result( j.id, "Invalid surface index", "" );
        const size_t half = ( items.size() - 1 ) / 2;
        vector< double > us, ws;
        for ( size_t i = 0; i < half; ++i )
        {
            const string &ut = items[1 + i], &wt = items[1 + half + i];
            char *ue = nullptr, *we = nullptr;
            const double u = std::strtod( ut.c_str(), &ue ), w = std::strtod( wt.c_str(), &we );
            if ( ut.empty() || ue != ut.c_str() + ut.size() || !std::isfinite( u ) ||
                 wt.empty() || we != wt.c_str() + wt.size() || !std::isfinite( w ) )
                return Result( j.id, "Invalid surface coordinate", "" );
            us.push_back( u ); ws.push_back( w );
        }
        const vector< vec3d > values = j.op == "liveCompVecPnt01"
            ? vsp::CompVecPnt01( j.a, static_cast<int>( index ), us, ws )
            : vsp::CompVecNorm01( j.a, static_cast<int>( index ), us, ws );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        const string out = LiveVec3dArray( values );
        if ( out.empty() ) return Result( j.id, "Surface query returned a non-finite point", "" );
        return Result( j.id, "", out );
    }
        }();
        return true;
    }
    if ( j.op == "liveProjPnt01" )
    {
        [&]() {
{
        // b = surface + \x1f + x + \x1f + y + \x1f + z; no field contains the separator.
        vector< double > fields;
        size_t pos = 0;
        while ( pos <= j.b.size() )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            const string text = j.b.substr( pos, sep == string::npos ? string::npos : sep - pos );
            char *end = nullptr;
            const double value = std::strtod( text.c_str(), &end );
            if ( text.empty() || end != text.c_str() + text.size() || !std::isfinite( value ) )
                return Result( j.id, "Invalid projection arguments", "" );
            fields.push_back( value );
            if ( sep == string::npos ) break;
            pos = sep + 1;
        }
        if ( fields.size() != 4 ) return Result( j.id, "Invalid projection arguments", "" );
        double u = 0, w = 0;
        const double d = vsp::ProjPnt01( j.a, static_cast<int>( fields[0] ), vec3d( fields[1], fields[2], fields[3] ), u, w );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + Num( u ) + "," + Num( w ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCompCurvature01" )
    {
        [&]() {
{
        // b = surface + \x1f + w; value = u.
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos || !std::isfinite( j.value ) ) return Result( j.id, "Invalid curvature arguments", "" );
        char *end = nullptr;
        const long index = std::strtol( j.b.c_str(), &end, 10 );
        if ( end != j.b.c_str() + sep ) return Result( j.id, "Invalid surface index", "" );
        const string text = j.b.substr( sep + 1 );
        char *we = nullptr;
        const double w = std::strtod( text.c_str(), &we );
        if ( text.empty() || we != text.c_str() + text.size() || !std::isfinite( w ) )
            return Result( j.id, "Invalid surface coordinate", "" );
        double k1 = 0, k2 = 0, ka = 0, kg = 0;
        vsp::CompCurvature01( j.a, static_cast<int>( index ), j.value, w, k1, k2, ka, kg );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( k1 ) + "," + Num( k2 ) + "," + Num( ka ) + "," + Num( kg ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveUWTess01" )
    {
        [&]() {
{
        char *end = nullptr;
        const long index = std::strtol( j.b.c_str(), &end, 10 );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() ||
             index < std::numeric_limits<int>::min() || index > std::numeric_limits<int>::max() )
            return Result( j.id, "Invalid surface index", "" );
        vector< double > us, ws;
        vsp::GetUWTess01( j.a, static_cast<int>( index ), us, ws );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        const string ujson = LiveDoubleArray( us ), wjson = LiveDoubleArray( ws );
        if ( ujson.empty() || wjson.empty() ) return Result( j.id, "Non-finite or oversized UWTess01 values", "" );
        return Result( j.id, "", "[" + ujson + "," + wjson + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROSettingsID" )
    {
        Result( j.id, "", Quote( VSPAEROMgr.GetID() ) );
        return true;
    }
    if ( j.op == "liveVSPAERORefWing" )
    {
        [&]() {
{
        return Result( j.id, TakeErrors(), Quote( vsp::GetVSPAERORefWingID() ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROSetRefWing" )
    {
        [&]() {
{
        const string id = vsp::SetVSPAERORefWingID( j.a );
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROMode" || j.op == "liveVSPAEROCGMode" )
    {
        [&]() {
{
        const string id = j.op == "liveVSPAEROMode" ? vsp::GetVSPAEROModeID() : vsp::GetVSPAEROCGModeID();
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROSetMode" || j.op == "liveVSPAEROSetCGMode" )
    {
        [&]() {
{
        if ( j.op == "liveVSPAEROSetMode" ) vsp::SetVSPAEROModeID( j.a );
        else vsp::SetVSPAEROCGModeID( j.a );
        return Result( j.id, TakeErrors(), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROPath" )
    {
        [&]() {
{
        return Result( j.id, TakeErrors(), Quote( vsp::GetVSPAEROPath() ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROAddCSGroup" )
    {
        [&]() {
{
        if ( !BeginGuardedWrite() ) return;
        const string id = vsp::AddVSPAEROControlSurfaceGroup();
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control group", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROAutoGroup" )
    {
        [&]() {
{
        if ( !BeginGuardedWrite() ) return;
        vsp::AutoGroupVSPAEROControlSurfaces();
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control groups", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAERODeleteCSGroup" || j.op == "liveVSPAEROAddAllCSGroup" || j.op == "liveVSPAERORemoveAllCSGroup" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < 0 || j.value > 2147483647.0 )
            return ParmWriteFailure( j.id, "Invalid control surface group index", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        const int index = static_cast<int>( j.value );
        if ( j.op == "liveVSPAERODeleteCSGroup" ) vsp::DeleteVSPAEROControlSurfaceGroup( index );
        else if ( j.op == "liveVSPAEROAddAllCSGroup" ) vsp::AddAllToVSPAEROControlSurfaceGroup( index );
        else vsp::RemoveAllFromVSPAEROControlSurfaceGroup( index );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control group", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROGetCSName" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 || j.value > 2147483647.0 )
            return Result( j.id, "Invalid control surface group index", "" );
        return Result( j.id, TakeErrors(), Quote( vsp::GetVSPAEROControlGroupName( static_cast<int>( j.value ) ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROSetCSName" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 || j.value > 2147483647.0 )
            return ParmWriteFailure( j.id, "Invalid control surface group index", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::SetVSPAEROControlGroupName( j.a, static_cast<int>( j.value ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control group name", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROOutput" )
    {
        [&]() {
{
        return Result( j.id, "", Quote( GetSolverLog().Tail() ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROKill" )
    {
        [&]() {
{
        // Same flag the VSPAERO screen's Kill Solver button raises.
        VSPAEROMgrSingleton::getInstance().KillSolverOrSlicer();
        TakeErrors();
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveVSPAEROFiles" )
    {
        [&]() {
{
        // The standard VSPAERO products for the current model name, with whether
        // each exists. Python needs this to tell "setup written" from "solver ran".
        const string model = vsp::GetVSPFileName();
        if ( model.empty() || model[0] != '/' )
            return Result( j.id, "VSPAERO needs an absolute model path; call SetVSP3FileName('/work/<name>.vsp3') first", "" );
        string base = model;
        const size_t dot = base.rfind( '.' );
        const size_t slash = base.find_last_of( "/\\" );
        if ( dot != string::npos && ( slash == string::npos || dot > slash ) ) base.erase( dot );
        const char *suffixes[] = { ".vspgeom", ".vspaero", ".groups", ".history", ".polar", ".lod", ".adb", ".adb.cases" };
        string out = "[";
        for ( size_t i = 0; i < sizeof( suffixes ) / sizeof( suffixes[0] ); ++i )
        {
            const string path = base + suffixes[i];
            FILE *f = fopen( path.c_str(), "rb" );
            long size = -1;
            if ( f )
            {
                fseek( f, 0, SEEK_END );
                size = ftell( f );
                fclose( f );
            }
            out += ( i ? "," : "" ) + string( "{\"path\":" ) + Quote( path ) +
                   ",\"exists\":" + ( size >= 0 ? "true" : "false" ) + ",\"size\":" + std::to_string( size ) + "}";
        }
        return Result( j.id, "", out + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveNumMainSurfs" )
    {
        [&]() {
{
        const int count = vsp::GetNumMainSurfs( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", std::to_string( count ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomDrawType" || j.op == "liveGeomDisplayType" )
    {
        [&]() {
{
        const int type = j.op == "liveGeomDrawType" ? vsp::GetGeomDrawType( j.a ) : vsp::GetGeomDisplayType( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", std::to_string( type ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomSetDrawType" || j.op == "liveGeomSetDisplayType" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < -2147483648.0 || j.value > 2147483647.0 )
            return ParmWriteFailure( j.id, "Invalid display type", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        if ( j.op == "liveGeomSetDrawType" ) vsp::SetGeomDrawType( j.a, static_cast<int>( j.value ) );
        else vsp::SetGeomDisplayType( j.a, static_cast<int>( j.value ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry display type", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomWireColor" )
    {
        [&]() {
{
        const vec3d color = vsp::GetGeomWireColor( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( color.x() ) + "," + Num( color.y() ) + "," + Num( color.z() ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomSetWireColor" )
    {
        [&]() {
{
        // b carries three unit-separated 0-255 channels; they contain no separator.
        vector< double > channels;
        size_t pos = 0;
        while ( channels.size() < 3 )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            if ( sep == string::npos ) break;
            const string text = j.b.substr( pos, sep - pos );
            char *end = nullptr;
            const double value = std::strtod( text.c_str(), &end );
            if ( text.empty() || end != text.c_str() + text.size() || !std::isfinite( value ) || std::floor( value ) != value )
                return ParmWriteFailure( j.id, "Invalid wire colour", "not_written", "null" );
            channels.push_back( value );
            pos = sep + 1;
        }
        const string last = j.b.substr( pos );
        char *end = nullptr;
        const double tail = std::strtod( last.c_str(), &end );
        if ( last.empty() || end != last.c_str() + last.size() || !std::isfinite( tail ) || std::floor( tail ) != tail )
            return ParmWriteFailure( j.id, "Invalid wire colour", "not_written", "null" );
        channels.push_back( tail );
        if ( channels.size() != 3 ) return ParmWriteFailure( j.id, "Invalid wire colour", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::SetGeomWireColor( j.a, static_cast<int>( channels[0] ), static_cast<int>( channels[1] ), static_cast<int>( channels[2] ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry wire colour", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomMaterial" )
    {
        [&]() {
{
        const string name = vsp::GetGeomMaterialName( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( name ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomSetMaterial" )
    {
        [&]() {
{
        if ( !BeginGuardedWrite() ) return;
        vsp::SetGeomMaterialName( j.a, j.b );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry material", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomBBoxMin" || j.op == "liveGeomBBoxMax" )
    {
        [&]() {
{
        // value holds the main surface index; b is "1" for the absolute frame.
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < -2147483648.0 || j.value > 2147483647.0 )
            return Result( j.id, "Invalid main surface index", "" );
        if ( j.b != "1" && j.b != "0" ) return Result( j.id, "Invalid reference frame", "" );
        const int surf = static_cast<int>( j.value );
        const bool absolute = j.b == "1";
        const vec3d v = j.op == "liveGeomBBoxMin" ? vsp::GetGeomBBoxMin( j.a, surf, absolute )
                                                  : vsp::GetGeomBBoxMax( j.a, surf, absolute );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveUpdateGeom" || j.op == "liveSetGeomParent" ||
         j.op == "liveCopyGeom" || j.op == "liveCutGeom" || j.op == "livePasteGeom" )
    {
        [&]() {
{
        if ( j.op == "liveCutGeom" && ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < 0 || j.value >= vsp::CLONE_DELETE_NUM_TYPES ) )
            return ParmWriteFailure( j.id, "Invalid clone_delete", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vector< string > pasted;
        if ( j.op == "liveUpdateGeom" ) vsp::UpdateGeom( j.a );
        else if ( j.op == "liveSetGeomParent" ) vsp::SetGeomParent( j.a, j.b );
        else if ( j.op == "liveCopyGeom" ) vsp::CopyGeomToClipboard( j.a );
        else if ( j.op == "liveCutGeom" ) vsp::CutGeomToClipboard( j.a, static_cast<int>( j.value ) );
        else pasted = vsp::PasteGeomClipboard( j.a );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry edit", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", j.op == "livePasteGeom" ? LiveStringArray( pasted ) : "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCloneGeomVec" || j.op == "liveDeleteGeomVec" )
    {
        [&]() {
{
        // a is the same length-prefixed packet as the analysis inputs: count,
        // then byte lengths and payloads. b is the clone name suffix.
        vector< string > ids;
        if ( !LivePacket( j.a, ids ) || ids.empty() ) return Result( j.id, "Invalid geometry ID list", "" );
        for ( const string &id : ids ) if ( id.empty() ) return Result( j.id, "Invalid geometry ID list", "" );
        if ( j.op == "liveDeleteGeomVec" )
        {
            if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 ||
                 j.value >= vsp::CLONE_DELETE_NUM_TYPES )
                return ParmWriteFailure( j.id, "Invalid clone_delete", "not_written", "null" );
        }
        if ( !BeginGuardedWrite() ) return;
        vector< string > clones;
        if ( j.op == "liveCloneGeomVec" ) clones = vsp::CloneGeomVec( ids, j.b );
        else vsp::DeleteGeomVec( ids, static_cast<int>( j.value ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry list edit", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", j.op == "liveCloneGeomVec" ? LiveStringArray( clones ) : "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCopyPasteSet" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 ) return ParmWriteFailure( j.id, "Invalid set index", "not_written", "null" );
        char *end = nullptr;
        const long paste = std::strtol( j.b.c_str(), &end, 10 );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() || paste < 0 || paste > 2147483647L )
            return ParmWriteFailure( j.id, "Invalid set index", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::CopyPasteSet( static_cast<int>( j.value ), static_cast<int>( paste ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Set copy", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomSetCollection" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 || j.value > 2147483647.0 )
            return Result( j.id, "Invalid set index", "" );
        const string id = vsp::GetGeomSetCollection( static_cast<int>( j.value ) );
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveSetGeomName" )
    {
        [&]() {
{
        // Same refusal as native for self-naming geometries; byte cap keeps the
        // request and the model's automatic naming bounded.
        if ( j.a.empty() ) return Result( j.id, "Invalid geometry ID", "" );
        if ( j.b.empty() || j.b.size() > 256 ) return Result( j.id, "Geometry name must be 1 to 256 bytes", "" );
        vsp::SetGeomName( j.a, j.b );
        string err = TakeErrors();
        Watch( "Rename", true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        const string actual = vsp::GetGeomName( j.a );
        string read_err = TakeErrors();
        if ( !read_err.empty() ) return Result( j.id, read_err, "" );
        if ( actual != j.b ) return Result( j.id, "Readback differs after rename: " + actual, "" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveUpdate" )
    {
        [&]() {
{
        vsp::Update();
        if ( vsp::ErrorMgrSingleton::getInstance().GetNumTotalErrors() )
            return Result( j.id, vsp::ErrorMgrSingleton::getInstance().PopLastError().GetErrorString(), "" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    return false;
}
}
