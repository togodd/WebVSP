#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
namespace {
string ParmInfoJson( const string &id )
{
    return "{\"id\":" + Quote( id ) +
            ",\"name\":" + Quote( vsp::GetParmName( id ) ) +
            ",\"group\":" + Quote( vsp::GetParmDisplayGroupName( id ) ) +
            ",\"groupName\":" + Quote( vsp::GetParmGroupName( id ) ) +
            ",\"container\":" + Quote( vsp::GetParmContainer( id ) ) +
            ",\"type\":" + std::to_string( vsp::GetParmType( id ) ) +
            ",\"active\":" + ( vsp::GetParmActiveFlag( id ) ? "true" : "false" ) +
            ",\"lower\":" + Num( vsp::GetParmLowerLimit( id ) ) +
            ",\"upper\":" + Num( vsp::GetParmUpperLimit( id ) ) +
            ",\"value\":" + Num( vsp::GetParmVal( id ) ) + "}";
}
}

bool TryParameterOps( const Job &j )
{

    if ( j.op == "batchParmInfo" )
    {
        vector< string > ids;
        if ( !LivePacket( j.a, ids ) || ids.size() > 256 )
        {
            Result( j.id, "Expected at most 256 parameter IDs", "" );
            return true;
        }
        for ( const string &id : ids )
        {
            if ( id.empty() || id.size() > 160 || !ParmMgr.FindParm( id ) )
            {
                Result( j.id, "Unknown parameter in batch", "" );
                return true;
            }
        }
        string out = "[";
        for ( size_t i = 0; i < ids.size(); ++i ) out += ( i ? "," : "" ) + ParmInfoJson( ids[i] );
        Result( j.id, TakeParmErrors( true ), out + "]" );
        return true;
    }
    if ( j.op == "liveParmInfo" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid parameter ID", "" );
        Parm *p = ParmMgr.FindParm( j.a );
        if ( !p ) return Result( j.id, "Unknown parameter", "" );
        return Result( j.id, "", ParmInfoJson( j.a ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmType" )
    {
        [&]() {
{
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        return Result( j.id, "", std::to_string( vsp::GetParmType( j.a ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmLimits" )
    {
        [&]() {
{
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        return Result( j.id, "", "{\"lower\":" + Num( vsp::GetParmLowerLimit( j.a ) ) +
                                 ",\"upper\":" + Num( vsp::GetParmUpperLimit( j.a ) ) + "}" );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmActive" )
    {
        [&]() {
{
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        return Result( j.id, "", vsp::GetParmActiveFlag( j.a ) ? "true" : "false" );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmName" || j.op == "liveParmGroup" || j.op == "liveParmDisplayGroup" || j.op == "liveParmValueById" )
    {
        [&]() {
{
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        if ( j.op == "liveParmName" ) return Result( j.id, "", Quote( vsp::GetParmName( j.a ) ) );
        if ( j.op == "liveParmGroup" ) return Result( j.id, "", Quote( vsp::GetParmGroupName( j.a ) ) );
        if ( j.op == "liveParmDisplayGroup" ) return Result( j.id, "", Quote( vsp::GetParmDisplayGroupName( j.a ) ) );
        const double value = vsp::GetParmVal( j.a );
        const string readErr = TakeParmErrors( true );
        if ( !readErr.empty() ) return Result( j.id, "GetParmVal failed: " + readErr, "" );
        return Result( j.id, "", Num( value ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmFind" )
    {
        [&]() {
{
        // b = internal group name + \x1f + parm name (same order as liveParmGet).
        const size_t sep = j.b.find( '\x1f' );
        if ( j.a.empty() || sep == string::npos || sep == 0 || sep + 1 >= j.b.size() )
            return Result( j.id, "Invalid parameter lookup", "" );
        const string group = j.b.substr( 0, sep ), name = j.b.substr( sep + 1 );
        const string id = vsp::FindParm( j.a, name, group );
        TakeErrors(); // A missing parm queues a native error; report "" instead.
        return Result( j.id, "", Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmDescript" )
    {
        [&]() {
{
        const string desc = vsp::GetParmDescript( j.a );
        return Result( j.id, TakeErrors(), Quote( desc ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmSetDescript" )
    {
        [&]() {
{
        vsp::SetParmDescript( j.a, j.b );
        const string err = TakeErrors();
        Watch( "Parameter description", true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmContainer" )
    {
        [&]() {
{
        const string id = vsp::GetParmContainer( j.a );
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmSetLimits" )
    {
        [&]() {
{
        // b = lower + \x1f + upper; value is the requested value.
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos || !std::isfinite( j.value ) ) return Result( j.id, "Invalid parameter limits", "" );
        auto parse = []( const string &text, double &out )
        {
            if ( text.empty() ) return false;
            char *end = nullptr;
            out = std::strtod( text.c_str(), &end );
            return end == text.c_str() + text.size() && std::isfinite( out );
        };
        double lower, upper;
        if ( !parse( j.b.substr( 0, sep ), lower ) || !parse( j.b.substr( sep + 1 ), upper ) )
            return Result( j.id, "Invalid parameter limits", "" );
        const double actual = vsp::SetParmValLimits( j.a, j.value, lower, upper );
        const string err = TakeParmErrors( true );
        Watch( "Parameter limits", true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Num( actual ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmSetUpdate" )
    {
        [&]() {
{
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        if ( !std::isfinite( j.value ) ) return Result( j.id, "Requested value must be finite", "" );
        const double actual = vsp::SetParmValUpdate( j.a, j.value );
        const string err = TakeParmErrors( true );
        Watch( "Parameter update", true );
        if ( !err.empty() ) return Result( j.id, "SetParmValUpdate failed: " + err, "" );
        return Result( j.id, "", Num( actual ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveParmSetById" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid parameter ID", "" );
        if ( !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        const double actual = vsp::SetParmVal( j.a, j.value );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, "SetParmVal failed: " + err, "" );
        return Result( j.id, "", Num( actual ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveFindGeoms" )
    {
        [&]() {
return Result( j.id, "", LiveStringArray( vsp::FindGeoms() ) );
        }();
        return true;
    }
    if ( j.op == "liveFindGeom" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid geometry name", "" );
        if ( !std::isfinite( j.value ) || j.value < 0 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid geometry index", "" );
        return Result( j.id, "", Quote( vsp::FindGeom( j.a, static_cast< int >( j.value ) ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomName" || j.op == "liveGeomTypeName" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid geometry ID", "" );
        const string value = j.op == "liveGeomName" ? vsp::GetGeomName( j.a ) : vsp::GetGeomTypeName( j.a );
        string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( value ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomParent" || j.op == "liveGeomChildren" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid geometry ID", "" );
        if ( j.op == "liveGeomChildren" )
        {
            const vector< string > children = vsp::GetGeomChildren( j.a );
            string err = TakeErrors();
            if ( !err.empty() ) return Result( j.id, err, "" );
            return Result( j.id, "", LiveStringArray( children ) );
        }
        const string parent = vsp::GetGeomParent( j.a );
        string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( parent ) );
    }
        }();
        return true;
    }
    return false;
}
}
