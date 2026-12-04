#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"
#include "LinkMgr.h"
#include "AdvLink.h"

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

string ParmLinkJson( Link *link )
{
    return "{\"id\":" + Quote( link->GetID() ) + ",\"source\":" + Quote( link->GetParmA() ) +
        ",\"target\":" + Quote( link->GetParmB() ) + ",\"scale\":" + Num( link->GetScaleFlag() ? link->m_Scale() : 1.0 ) +
        ",\"offset\":" + Num( link->GetOffsetFlag() ? link->m_Offset() : 0.0 ) + "}";
}
}

bool TryParameterOps( const Job &j )
{
    if ( j.op == "parmLinks" )
    {
        int offset, limit;
        if ( !live_int_text( j.a, offset ) || !live_int_text( j.b, limit ) ||
             offset < 0 || limit < 1 || limit > 50 )
        {
            Result( j.id, "Invalid native parameter link page", "" );
            return true;
        }
        const int total = LinkMgr.GetNumLinks();
        string data = "{\"total\":" + std::to_string( total ) + ",\"links\":[";
        for ( int index = offset; index < total && index - offset < limit; ++index )
        {
            if ( index != offset ) data += ",";
            data += ParmLinkJson( LinkMgr.GetLink( index ) );
        }
        Result( j.id, "", data + "]}" );
        return true;
    }
    if ( j.op == "batchSetParms" || j.op == "addParmLink" )
    {
#ifdef VSP_WASM_GUI
        Result( j.id, "Batch/link writes require an isolated engine", "" );
#else
        vector<string> items;
        if ( !LivePacket( j.a, items ) || items.empty() || items.size() > 256 || items.size() % 2 )
        {
            Result( j.id, "Expected parameter/value pairs", "" );
            return true;
        }
        if ( j.op == "addParmLink" )
        {
            // Packet: source, target, scale, offset. This is an ordinary native
            // Parm Link; no generated AngelScript or hidden expression language.
            if ( items.size() != 4 || items[0] == items[1] || !ParmMgr.FindParm( items[0] ) || !ParmMgr.FindParm( items[1] ) )
            {
                Result( j.id, "Invalid parameter link endpoints", "" );
                return true;
            }
            double values[2];
            for ( int i = 0; i < 2; ++i )
            {
                char *end = nullptr;
                values[i] = std::strtod( items[i + 2].c_str(), &end );
                if ( items[i + 2].empty() || end != items[i + 2].c_str() + items[i + 2].size() || !std::isfinite( values[i] ) )
                {
                    Result( j.id, "Invalid link scale/offset", "" );
                    return true;
                }
            }
            const int index = LinkMgr.GetNumLinks();
            std::unordered_map<string, vector<string>> edges;
            auto add_edge = [&]( const string &source, const string &target )
            {
                edges[source].push_back( target );
                return target == items[1];
            };
            bool has_driver = false;
            for ( int i = 0; i < index; ++i )
            {
                Link *link = LinkMgr.GetLink( i );
                has_driver |= add_edge( link->GetParmA(), link->GetParmB() );
            }
            for ( AdvLink *link : AdvLinkMgr.GetLinks() )
            {
                const auto inputs = link->GetInputVars();
                for ( const auto &output : link->GetOutputVars() )
                {
                    has_driver |= output.m_ParmID == items[1];
                    for ( const auto &input : inputs )
                        add_edge( input.m_ParmID, output.m_ParmID );
                }
            }
            if ( has_driver )
            {
                Result( j.id, "Destination already has a native parameter link", "" );
                return true;
            }
            std::set<string> visited;
            vector<string> pending{ items[1] };
            while ( !pending.empty() )
            {
                const string current = pending.back();
                pending.pop_back();
                if ( current == items[0] )
                {
                    Result( j.id, "Parameter link would create a native dependency cycle", "" );
                    return true;
                }
                if ( visited.insert( current ).second )
                {
                    const auto found = edges.find( current );
                    if ( found != edges.end() )
                        pending.insert( pending.end(), found->second.begin(), found->second.end() );
                }
            }
            if ( !LinkMgr.AddLink( items[0], items[1], false ) )
            {
                Result( j.id, "Native parameter link was refused", "" );
                return true;
            }
            Link *link = LinkMgr.GetLink( index );
            if ( !link ) { Result( j.id, "Native link readback failed", "" ); return true; }
            link->SetScaleFlag( true ); link->SetOffsetFlag( true );
            link->m_Scale.Set( values[0] ); link->m_Offset.Set( values[1] );
            LinkMgr.ParmChanged( items[0], true );
            vsp::Update();
            Result( j.id, TakeParmErrors( true ), "{\"source\":" + Quote( link->GetParmA() ) + ",\"target\":" + Quote( link->GetParmB() ) +
                ",\"scale\":" + Num( link->m_Scale() ) + ",\"offset\":" + Num( link->m_Offset() ) + ",\"actual\":" + Num( vsp::GetParmVal( items[1] ) ) + "}" );
            return true;
        }
        vector<double> values, previous;
        std::set<string> seen;
        for ( size_t i = 0; i < items.size(); i += 2 )
        {
            Parm *parm = ParmMgr.FindParm( items[i] );
            char *end = nullptr;
            const double value = std::strtod( items[i + 1].c_str(), &end );
            if ( !parm || !seen.insert( items[i] ).second || items[i + 1].empty() || end != items[i + 1].c_str() + items[i + 1].size() ||
                 !std::isfinite( value ) || !parm->GetActiveFlag() || value < parm->GetLowerLimit() || value > parm->GetUpperLimit() )
            {
                Result( j.id, "Invalid, inactive, duplicate or out-of-range batch parameter", "" );
                return true;
            }
            values.push_back( value ); previous.push_back( parm->Get() );
        }
        // Validate every input before the first mutation. Native driver/link
        // recomputation is preserved and reported after a single final Update.
        // This is not rollback: a native exception discards the isolated job.
        for ( size_t i = 0; i < values.size(); ++i ) vsp::SetParmVal( items[2 * i], values[i] );
        vsp::Update();
        string out = "[";
        for ( size_t i = 0; i < values.size(); ++i )
            out += ( i ? "," : "" ) + string( "{\"parameter_ref\":" ) + Quote( items[2 * i] ) +
                ",\"name\":" + Quote( vsp::GetParmName( items[2 * i] ) ) + ",\"previous\":" + Num( previous[i] ) +
                ",\"requested\":" + Num( values[i] ) + ",\"actual\":" + Num( vsp::GetParmVal( items[2 * i] ) ) + "}";
        Watch( "Batch parameter update", true );
        Result( j.id, TakeParmErrors( true ), out + "]" );
#endif
        return true;
    }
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
