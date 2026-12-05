#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
// Keep this list identical to GUARDED_OPS in wasmEngine.ts. The exported entry point
// can be called directly, bypassing the TypeScript bridge.
bool GuardedOpAllowed( const string &op )
{
    return op == "model" || op == "geomTypes" || op == "bbox" || op == "origin" || op == "move" ||
           op == "addGeom" || op == "geomXSecs" || op == "fuselageXSecShapes" || op == "wingXSecShapes" || op == "geomParmIDs" ||
           op == "xsecParmIDs" || op == "geomParm" || op == "xsecParm" ||
           op == "parm_value_id" || op == "parm_int_value_id" || op == "parm_name_id" || op == "parm_type_id" ||
           op == "fuselageLength" || op == "geomSetParm" || op == "xsecSetParm" || op == "guardedUpdate" ||
           op == "guardedSetGeomName" || op == "guardedDeleteGeom" || op == "agentApplySnapshot" ||
           op == "liveNumSets" || op == "liveSetName" || op == "liveGetSetFlag" || op == "agentUiSets" ||
           op == "agentParmSnapshot" || op == "agentVspaeroMeta";
}

bool GuardedWrite( const string &op )
{
    return op == "move" || op == "addGeom" || op == "geomSetParm" || op == "xsecSetParm" || op == "guardedUpdate" ||
           op == "guardedSetGeomName" || op == "guardedDeleteGeom" || op == "agentApplySnapshot";
}

// Fail closed for future or malformed type IDs rather than treating the enum range
// as proof that a newly introduced type is safe.
bool KnownNonCustomGeomType( int type )
{
    switch ( type )
    {
    case POD_GEOM_TYPE: case FUSELAGE_GEOM_TYPE: case MS_WING_GEOM_TYPE:
    case BLANK_GEOM_TYPE: case MESH_GEOM_TYPE: case STACK_GEOM_TYPE:
    case PT_CLOUD_GEOM_TYPE: case PROP_GEOM_TYPE: case HINGE_GEOM_TYPE:
    case CONFORMAL_GEOM_TYPE: case ELLIPSOID_GEOM_TYPE: case BOR_GEOM_TYPE:
    case WIRE_FRAME_GEOM_TYPE: case HUMAN_GEOM_TYPE: case ROUTING_GEOM_TYPE:
    case AUXILIARY_GEOM_TYPE: case GEAR_GEOM_TYPE: case NGON_GEOM_TYPE:
    case COBRA_GEOM_TYPE: case CLONE_GEOM_TYPE:
        return true;
    default:
        return false;
    }
}

// Keep classification independent of Geom construction, updates, and ownership.
bool SafeGeomTypeList( const vector< int > &types )
{
    for ( int type : types )
        if ( !KnownNonCustomGeomType( type ) ) return false;
    return true;
}

bool SafeStoredGeomTypes( const vector< Geom * > &geoms )
{
    vector< int > types;
    types.reserve( geoms.size() );
    for ( Geom *geom : geoms )
    {
        if ( !geom ) return false;
        types.push_back( geom->GetType().m_Type );
    }
    return SafeGeomTypeList( types );
}

#ifdef WEBVSP_SCRIPT_GUARD_TEST
// Fixed inputs only: no fake Geom pointers, type mutation, or model updates.
void StoredGeomTypesCheck( int id )
{
    const vector< int > known = { POD_GEOM_TYPE, FUSELAGE_GEOM_TYPE, MS_WING_GEOM_TYPE,
        BLANK_GEOM_TYPE, MESH_GEOM_TYPE, STACK_GEOM_TYPE, PT_CLOUD_GEOM_TYPE,
        PROP_GEOM_TYPE, HINGE_GEOM_TYPE, CONFORMAL_GEOM_TYPE, ELLIPSOID_GEOM_TYPE,
        BOR_GEOM_TYPE, WIRE_FRAME_GEOM_TYPE, HUMAN_GEOM_TYPE, ROUTING_GEOM_TYPE,
        AUXILIARY_GEOM_TYPE, GEAR_GEOM_TYPE, NGON_GEOM_TYPE, COBRA_GEOM_TYPE, CLONE_GEOM_TYPE };
    const vector< int > rejected = { CUSTOM_GEOM_TYPE, BASE_GEOM_TYPE, XFORM_GEOM_TYPE,
        GEOM_GEOM_TYPE, NUM_GEOM_TYPE, -1, std::numeric_limits< int >::max() };
    auto boolean = []( bool value ) { return value ? "true" : "false"; };
    string json = "{\"known\":[";
    for ( size_t i = 0; i < known.size(); ++i )
    {
        if ( i ) json += ",";
        json += boolean( SafeGeomTypeList( { known[i] } ) );
    }
    json += "],\"rejected\":[";
    for ( size_t i = 0; i < rejected.size(); ++i )
    {
        if ( i ) json += ",";
        json += boolean( SafeGeomTypeList( { rejected[i] } ) );
    }
    vector< int > mixed = known;
    mixed.push_back( std::numeric_limits< int >::max() );
    json += "],\"empty\":" + string( boolean( SafeGeomTypeList( {} ) ) ) +
        ",\"allKnown\":" + boolean( SafeGeomTypeList( known ) ) +
        ",\"mixed\":" + boolean( SafeGeomTypeList( mixed ) ) +
        ",\"emptyStore\":" + boolean( SafeStoredGeomTypes( {} ) ) +
        ",\"nullStore\":" + boolean( SafeStoredGeomTypes( { nullptr } ) ) + "}";
    Result( id, "", json );
}
#endif

// This is only an initial preflight, not a complete safety guarantee or a script
// execution barrier. Other reentrant paths and side effects still require review.
bool SafeWriteContext( Vehicle *veh, const Job &j )
{
    if ( asGetActiveContext() || !AdvLinkMgr.GetLinks().empty() ) return false;
    // The store includes detached/clipboard geoms, not just FindGeoms' model tree.
    if ( !SafeStoredGeomTypes( veh->GetGeomStoreVec() ) ) return false;

    if ( j.op == "addGeom" )
    {
        // Match AddGeom's first name match exactly, including duplicate names.
        for ( int i = 0; i < veh->GetNumGeomTypes(); ++i )
        {
            GeomType type = veh->GetGeomType( i );
            if ( type.m_Name == j.a )
                return type.m_FixedFlag && KnownNonCustomGeomType( type.m_Type );
        }
        return false;
    }
    return true;
}

#ifdef WEBVSP_SCRIPT_GUARD_TEST
void ScriptNormalGcProbe( const Job &j );
#ifdef WEBVSP_PARM_REENTRY_TEST
void ScriptSetterGcProbe( const Job &j );
#endif
#endif

}
