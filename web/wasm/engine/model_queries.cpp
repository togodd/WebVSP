#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"
#include "LinkMgr.h"
#include "ModeMgr.h"

namespace webvsp
{
// Use the same model-owned containers as OpenVSP's native parameter picker.
void ParmSnapshot( const Job &j )
{
    constexpr size_t maxCount = 65536, maxBytes = 8 * 1024 * 1024;
    if ( ParmMgr.GetDirtyFlag() ) LinkMgr.BuildLinkableParmData();
    vector< string > containers, ids;
    LinkMgr.GetAllContainerVec( containers );
    for ( const string &id : containers )
    {
        ParmContainer *container = ParmMgr.FindParmContainer( id );
        if ( container ) container->AddLinkableParms( ids );
        if ( ids.size() > maxCount )
            return Result( j.id, "Native parameter snapshot exceeds the parameter limit", "" );
    }
    std::sort( ids.begin(), ids.end() );
    ids.erase( std::unique( ids.begin(), ids.end() ), ids.end() );
    string json = "{";
    for ( const string &id : ids )
    {
        Parm *p = ParmMgr.FindParm( id );
        if ( !p || !p->GetActiveFlag() || p->GetGroupName() == "BBox" ) continue;
        string pose;
        bool inactivePose = false;
        const string name = p->GetName();
        if ( p->GetGroupName() == "XForm" && p->GetContainer() )
        {
            ParmContainer *owner = p->GetContainer();
            Parm *mode = ParmMgr.FindParm( owner->FindParm( "Abs_Or_Relitive_flag", "XForm" ) );
            for ( const char *axis : { "X", "Y", "Z" } )
            for ( const char *kind : { "Location", "Rotation" } )
            {
                const string relative = string( axis ) + "_Rel_" + kind;
                if ( mode && mode->Get() == 0 && name == string( axis ) + "_" + kind )
                    pose = "[";
                if ( mode && ( ( mode->Get() == 0 && name == relative ) ||
                              ( mode->Get() != 0 && name == string( axis ) + "_" + kind ) ) )
                    inactivePose = true;
            }
            if ( inactivePose ) continue;
            if ( !pose.empty() )
            {
                for ( const char *axis : { "X", "Y", "Z" } )
                for ( const char *kind : { "Location", "Rotation" } )
                {
                    Parm *part = ParmMgr.FindParm( owner->FindParm( string( axis ) + "_Rel_" + kind, "XForm" ) );
                    if ( pose.size() > 1 ) pose += ",";
                    pose += part ? Num( part->Get() ) : "null";
                }
                pose = ",\"relativePose\":" + pose + "]";
            }
        }
        if ( !std::isfinite( p->Get() ) ) return Result( j.id, "Non-finite native parameter " + name, "" );
        if ( json.size() > 1 ) json += ",";
        json += Quote( id ) + ":{\"name\":" + Quote( name ) + ",\"value\":" + Num( p->Get() ) + pose + "}";
        if ( json.size() > maxBytes ) return Result( j.id, "Native parameter snapshot exceeds the byte limit", "" );
    }
    Result( j.id, "", json + "}" );
}

bool TryModelQueries( const Job &j )
{

    if ( j.op == "agentParmSnapshot" )
    {
        ParmSnapshot( j );
        return true;
    }
    if ( j.op == "agentVspaeroMeta" )
    {
        auto &aero = VSPAEROMgr;
        Mode *mode = aero.m_UseMode() ? ModeMgr.GetMode( aero.m_ModeID ) : nullptr;
        if ( aero.m_UseMode() && !mode )
        {
            Result( j.id, "Frozen VSPAERO settings reference a missing native Mode", "" );
            return true;
        }
        string presets = "{";
        if ( mode )
            for ( const auto &binding : mode->GetAllGroupSettings() )
            {
                if ( presets.size() > 1 ) presets += ",";
                presets += Quote( binding.first ) + ":" + Quote( binding.second );
                if ( presets.size() > 16384 )
                {
                    Result( j.id, "Native Mode bindings exceed the snapshot limit", "" );
                    return true;
                }
            }
        Result( j.id, "", "{\"GeomSet\":" + Num( mode ? mode->m_NormalSet() : aero.m_GeomSet() ) +
            ",\"ThinGeomSet\":" + Num( mode ? mode->m_DegenSet() : aero.m_ThinGeomSet() ) +
            ",\"RefFlag\":" + Num( aero.m_RefFlag() ) + ",\"WingID\":" + Quote( aero.m_RefGeomID ) +
            ",\"UseModeFlag\":" + Num( aero.m_UseMode() ) + ",\"ModeID\":" + Quote( aero.m_ModeID ) +
            ",\"CGUseModeFlag\":" + Num( aero.m_CGUseMode() ) + ",\"CGModeID\":" + Quote( aero.m_CGModeID ) +
            ",\"presets\":" + presets + "}}" );
        return true;
    }

    if ( j.op == "model" || j.op == "modelDiscovery" )
    {
        [&]() {
{
        string err;
        string m = ModelJson( j.guarded || j.op == "modelDiscovery" ? &err : nullptr );
        if ( !err.empty() ) return Result( j.id, err, "" );
        // Add the engine's own bookkeeping, as session.tree() does.
        m.pop_back();
        Vehicle *veh = VehicleMgr.GetVehicle();
        m += ",\"rev\":" + std::to_string( g_Rev ) + ",\"dirty\":" + ( g_Dirty ? "true" : "false" ) +
             ",\"undo\":" + UndoStateJson() +
             ",\"modelEpoch\":" + Quote( veh ? std::to_string( veh->GetModelEpoch() ) : "" ) +
             ",\"modelEpochValid\":" + ( veh && veh->IsModelEpochValid() ? "true" : "false" ) + "}";
        return Result( j.id, "", m );
    }
        }();
        return true;
    }
    if ( j.op == "agentUiSets" )
    {
        const vector< string > geometries = vsp::FindGeoms();
        const int count = vsp::GetNumSets();
        string sets = "[";
        int emitted = 0;
        for ( int index = vsp::SET_FIRST_USER; index < count && emitted < 16; ++index )
        {
            const string name = vsp::GetSetName( index );
            size_t members = 0;
            for ( const string &geometry : geometries )
                if ( vsp::GetSetFlag( geometry, index ) ) ++members;
            if ( !members && ( name.empty() || name == "Set_" + std::to_string( index - vsp::SET_FIRST_USER ) ) ) continue;
            if ( emitted++ ) sets += ",";
            sets += "{\"index\":" + std::to_string( index ) + ",\"name\":" + Quote( name ) +
                ",\"member_count\":" + std::to_string( members ) + "}";
        }
        Result( j.id, "", "{\"revision\":" + std::to_string( g_Rev ) + ",\"sets\":" + sets + "]}" );
        return true;
    }
    if ( j.op == "fuselageLength" )
    {
        [&]() {
{
        string json, err;
        MissingParmOwner missing = MissingParmOwner::None;
        if ( !FuselageLength( j.a, json, err, j.guarded ? &missing : nullptr ) ) return ParmReadFailure( j, err, missing );
        return Result( j.id, "", json );
    }
        }();
        return true;
    }
    if ( j.op == "fuselageXSecShapes" || j.op == "wingXSecShapes" )
    {
        [&]() {
{
        string err;
        MissingParmOwner missing = MissingParmOwner::None;
        if ( !CurrentModelGeom( j.a, err, j.guarded ? &missing : nullptr ) ) return ParmReadFailure( j, err, missing );
        Vehicle *veh = VehicleMgr.GetVehicle();
        Geom *geom = veh ? veh->FindGeom( j.a ) : nullptr;
        bool wing = j.op == "wingXSecShapes";
        if ( !geom || geom->GetType().m_Type != ( wing ? MS_WING_GEOM_TYPE : FUSELAGE_GEOM_TYPE ) )
            return Result( j.id, wing ? "Geom is not a wing" : "Geom is not a fuselage", "" );
        vector< string > surfaces = vsp::GetXSecSurfIDVec( j.a );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectParmReadFault( "GetXSecSurfIDVec", j.guarded );
#endif
        if ( !( err = TakeParmErrors( j.guarded ) ).empty() ) return Result( j.id, err, "" );
        std::set< string > surface_ids, xsec_ids;
        string json = "[";
        for ( size_t s = 0; s < surfaces.size(); ++s )
        {
            const string &surface = surfaces[s];
            if ( surface.empty() || !surface_ids.insert( surface ).second ) return Result( j.id, "Invalid or duplicate XSec surface", "" );
            int count = vsp::GetNumXSec( surface );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
            InjectParmReadFault( "GetNumXSec", j.guarded );
#endif
            if ( !( err = TakeParmErrors( j.guarded ) ).empty() ) return Result( j.id, err, "" );
            if ( count < 0 ) return Result( j.id, "Invalid XSec count", "" );
            json += ( s ? "," : "" ) + string( "{\"id\":" ) + Quote( surface ) + ",\"xsecs\":[";
            for ( int i = 0; i < count; ++i )
            {
                string xsec = vsp::GetXSec( surface, i );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
                InjectParmReadFault( "GetXSec", j.guarded );
#endif
                if ( !( err = TakeParmErrors( j.guarded ) ).empty() ) return Result( j.id, err, "" );
                if ( xsec.empty() || !xsec_ids.insert( xsec ).second ) return Result( j.id, "Invalid or duplicate XSec", "" );
                int shape = vsp::GetXSecShape( xsec );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
                InjectParmReadFault( "GetXSecShape", j.guarded );
#endif
                if ( !( err = TakeParmErrors( j.guarded ) ).empty() ) return Result( j.id, err, "" );
                if ( shape == vsp::XS_UNDEFINED ) return Result( j.id, "Undefined XSec shape", "" );
                json += ( i ? "," : "" ) + string( "{\"id\":" ) + Quote( xsec ) + ",\"shape\":" + std::to_string( shape ) + "}";
            }
            json += "]}";
        }
        return Result( j.id, "", json + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "geomXSecs" )
    {
        [&]() {
{
        string json, err;
        MissingParmOwner missing = MissingParmOwner::None;
        if ( !CurrentModelGeom( j.a, err, j.guarded ? &missing : nullptr ) ) return ParmReadFailure( j, err, missing );
        bool found = false;
        GeomXSecs( j.a, json, found, "", err, j.guarded );
        return Result( j.id, err, json );
    }
        }();
        return true;
    }
    if ( j.op == "geomParmIDs" || j.op == "xsecParmIDs" ||
         j.op == "geomParm" || j.op == "xsecParm" )
    {
        [&]() {
{
        bool xsec = j.op == "xsecParmIDs" || j.op == "xsecParm";
        bool list = j.op == "geomParmIDs" || j.op == "xsecParmIDs";
        vector< string > ids;
        string err, json;
        MissingParmOwner missing = MissingParmOwner::None;
        if ( !ParmIDs( xsec, j.a, ids, err, j.guarded ? &missing : nullptr ) ) return ParmReadFailure( j, err, missing );
        if ( list ) return Result( j.id, "", StrArray( ids ) );
        if ( std::find( ids.begin(), ids.end(), j.b ) == ids.end() )
            return Result( j.id, "Parm is not linkable for the requested owner: " + j.b, "" );
        if ( !ParmMetadata( j.b, json, err, j.guarded ) ) return Result( j.id, err, "" );
        return Result( j.id, "", json );
    }
        }();
        return true;
    }
    if ( j.op == "parm_value_id" || j.op == "parm_int_value_id" || j.op == "parm_name_id" || j.op == "parm_type_id" )
    {
        [&]() {
{
        vector< string > geoms = vsp::FindGeoms();
        string err;
        if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Could not enumerate current model geometries", "" );
        bool owner_found = false;
        for ( const string &geom : geoms )
        {
            vector< string > ids;
            if ( !ParmIDs( false, geom, ids, err, nullptr ) ) return Result( j.id, err, "" );
            if ( std::find( ids.begin(), ids.end(), j.a ) != ids.end() ) { owner_found = true; break; }
        }
        if ( !owner_found )
        {
            vector< string > xsecs;
            for ( const string &geom : geoms )
            {
                string xsec_json;
                bool found = false;
                if ( !GeomXSecs( geom, xsec_json, found, "", err, true ) ) return Result( j.id, err, "" );
                vector< string > surfaces = vsp::GetXSecSurfIDVec( geom );
                if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Could not enumerate XSec surfaces", "" );
                for ( const string &surface : surfaces )
                {
                    int count = vsp::GetNumXSec( surface );
                    if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Could not enumerate XSecs", "" );
                    for ( int i = 0; i < count; ++i ) xsecs.push_back( vsp::GetXSec( surface, i ) );
                }
            }
            for ( const string &xsec : xsecs )
            {
                vector< string > ids;
                if ( !ParmIDs( true, xsec, ids, err, nullptr ) ) return Result( j.id, err, "" );
                if ( std::find( ids.begin(), ids.end(), j.a ) != ids.end() ) { owner_found = true; break; }
            }
        }
        if ( !owner_found ) return Result( j.id, "Parameter is not owned by the current model", "" );
        if ( j.op == "parm_value_id" )
        {
            double value = vsp::GetParmVal( j.a );
            if ( !( err = TakeParmErrors( true ) ).empty() ) return Result( j.id, err, "" );
            return Result( j.id, "", Num( value ) );
        }
        if ( j.op == "parm_int_value_id" )
        {
            int value = vsp::GetIntParmVal( j.a );
            if ( !( err = TakeParmErrors( true ) ).empty() ) return Result( j.id, err, "" );
            return Result( j.id, "", std::to_string( value ) );
        }
        if ( j.op == "parm_name_id" )
        {
            string value = vsp::GetParmName( j.a );
            if ( !( err = TakeParmErrors( true ) ).empty() ) return Result( j.id, err, "" );
            return Result( j.id, "", Quote( value ) );
        }
        int value = vsp::GetParmType( j.a );
        if ( !( err = TakeParmErrors( true ) ).empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", std::to_string( value ) );
    }
        }();
        return true;
    }
    return false;
}
}
