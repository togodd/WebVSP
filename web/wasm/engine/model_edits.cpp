#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
bool TryModelEdits( const Job &j )
{

    if ( j.op == "undo" )
    {
        bool applied = ParmMgr.UnDoStep();
        if ( applied )
        {
            vsp::Update();
            if ( Vehicle *veh = VehicleMgr.GetVehicle() )
            {
                veh->UpdateGUI();
            }
            Watch( "Undo", true );
        }
        string err = TakeErrors();
        Result( j.id, err, string( "{\"ok\":" ) + ( applied ? "true" : "false" ) + ",\"undo\":" + UndoStateJson() + "}" );
        return true;
    }
    if ( j.op == "redo" )
    {
        bool applied = ParmMgr.ReDo();
        if ( applied )
        {
            vsp::Update();
            if ( Vehicle *veh = VehicleMgr.GetVehicle() )
            {
                veh->UpdateGUI();
            }
            Watch( "Redo", true );
        }
        string err = TakeErrors();
        Result( j.id, err, string( "{\"ok\":" ) + ( applied ? "true" : "false" ) + ",\"undo\":" + UndoStateJson() + "}" );
        return true;
    }
    if ( j.op == "undoHistory" )
    {
        int max_steps = ( std::isfinite( j.value ) && j.value >= 1 && j.value <= 128 ) ? static_cast< int >( j.value ) : 32;
        Result( j.id, "", UndoHistoryJson( max_steps ) );
        return true;
    }
    if ( j.op == "geomTypes" )
    {
        [&]() {
{
        if ( !j.guarded ) return Result( j.id, "", StrArray( vsp::GetGeomTypes() ) );
        // GetGeomTypes() calls ErrorMgr.NoError(). Copy directly from the vehicle
        // instead so this guarded query does not alter the API's error flag.
        Vehicle *veh = VehicleMgr.GetVehicle(); // validated by guarded preflight
        vector< string > types;
        const int count = veh->GetNumGeomTypes();
        for ( int i = 0; i < count; ++i ) types.push_back( veh->GetGeomType( i ).m_Name );
        return Result( j.id, "", StrArray( types ) );
    }
        }();
        return true;
    }
    if ( j.op == "bbox" )
    {
        [&]() {
{
        string err;
        string box = BBoxJson( j.a == "all", j.guarded ? &err : nullptr );
        return Result( j.id, err, box );
    }
        }();
        return true;
    }
    if ( j.op == "mesh" )
    {
        [&]() {
{
        vector< uint8_t > b = MeshBytes( j.a );
        {
            std::lock_guard< std::mutex > lock( g_Mutex );
            g_Binary[j.id] = std::move( b );
        }
        return Result( j.id, "", "", true );
    }
        }();
        return true;
    }
    if ( j.op == "guardedUpdate" )
    {
        [&]() {
{
        // This operation is intentionally unavailable without the epoch and script guards.
        if ( !j.guarded ) return Result( j.id, "guardedUpdate requires a model guard", "" );
        if ( !BeginGuardedWrite() ) return;
        vsp::Update( true );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Update", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "guardedSetGeomName" )
    {
        [&]() {
{
        if ( !j.guarded ) return Result( j.id, "guardedSetGeomName requires a model guard", "" );
        string err;
        if ( !CurrentModelGeom( j.a, err, nullptr, true ) ) return ParmWriteFailure( j.id, err, "not_written", "null" );
        Geom *geom = VehicleMgr.GetVehicle()->FindGeom( j.a );
        if ( !geom || geom->NameIsAutomatic() ) return ParmWriteFailure( j.id, "Geometry cannot be renamed", "not_written", "null" );
        if ( j.b.empty() || j.b.size() > 256 ) return ParmWriteFailure( j.id, "Geometry name must be 1 to 256 bytes", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::SetGeomName( j.a, j.b );
        DrainedErrors set_errors = TakeWriteErrors();
        string actual = vsp::GetGeomName( j.a );
        DrainedErrors verify_errors = TakeWriteErrors();
        Watch( "Rename geometry", true );
        if ( set_errors.had_errors || verify_errors.had_errors )
            return ParmWriteFailure( j.id, set_errors.had_errors ? set_errors.message : verify_errors.message, "unknown", "null" );
        if ( actual != j.b ) return ParmWriteFailure( j.id, "Readback differs from requested geometry name", "different", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "guardedDeleteGeom" )
    {
        [&]() {
{
        if ( !j.guarded ) return Result( j.id, "guardedDeleteGeom requires a model guard", "" );
        string err;
        if ( !CurrentModelGeom( j.a, err, nullptr, true ) ) return ParmWriteFailure( j.id, err, "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::DeleteGeom( j.a, vsp::CLONE_DELETE_LEAVE_EMPTY );
        vsp::Update();
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Delete geometry", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        vector< string > remaining = vsp::FindGeoms();
        DrainedErrors read_errors = TakeWriteErrors();
        if ( read_errors.had_errors ) return ParmWriteFailure( j.id, read_errors.message, "unknown", "null" );
        if ( std::find( remaining.begin(), remaining.end(), j.a ) != remaining.end() ) return ParmWriteFailure( j.id, "Geometry remains after delete", "unknown", "null" );
        return Result( j.id, "", "{\"deleted\":true}" );
    }
        }();
        return true;
    }
    if ( j.op == "addGeom" )
    {
        [&]() {
{
        // Match AddGeom's top-level parent sentinels, but reject stored clipboard
        // copies as parents. Leave the legacy bridge's semantics unchanged.
        Vehicle *veh = VehicleMgr.GetVehicle();
        if ( j.guarded && !j.b.empty() && j.b != "NONE" && j.b != veh->GetID() )
        {
            string err;
            if ( !CurrentModelGeom( j.b, err, nullptr, true ) ) return ParmWriteFailure( j.id, err, "not_written", "null" );
        }
        if ( !BeginGuardedWrite() ) return;
        string id = vsp::AddGeom( j.a, j.b );
        vsp::Update();
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectWriteError( "addUpdate" );
#endif
        DrainedErrors errors;
        string err;
        if ( j.guarded ) { errors = TakeWriteErrors(); err = errors.message; }
        else err = TakeErrors();
        Watch( "Add " + j.a, true );
        if ( j.guarded && ( errors.had_errors || id.empty() ) )
            return ParmWriteFailure( j.id, err.empty() ? "AddGeom returned an empty id" : err, "unknown", "null" );
        return Result( j.id, err, "{\"id\":" + Quote( id ) + "}" );
    }
        }();
        return true;
    }
    if ( j.op == "liveDeleteGeom" )
    {
        [&]() {
{
        // Validate on the model thread too: callers can invoke the engine directly.
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < 0 || j.value >= vsp::CLONE_DELETE_NUM_TYPES )
            return ParmWriteFailure( j.id, "Invalid clone_delete", "not_written", "null" );
        string err;
        if ( !CurrentModelGeom( j.a, err, nullptr, true ) )
            return ParmWriteFailure( j.id, err, "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::DeleteGeom( j.a, static_cast<int>( j.value ) );
        DrainedErrors errors = TakeWriteErrors();
        vsp::Update();
        DrainedErrors update_errors = TakeWriteErrors();
        Watch( "Delete", true );
        if ( errors.had_errors || update_errors.had_errors )
            return ParmWriteFailure( j.id, errors.had_errors ? errors.message : update_errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "deleteGeoms" )
    {
        [&]() {
{
        vsp::DeleteGeomVec( SplitCsv( j.a ) );
        vsp::Update();
        string err = TakeErrors();
        Watch( "Delete", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
        }();
        return true;
    }
    if ( j.op == "geomSetParm" || j.op == "xsecSetParm" )
    {
        [&]() {
{
        return ScopedParmWrite( j, j.op == "xsecSetParm" );
    }
        }();
        return true;
    }
    if ( j.op == "setParm" )
    {
        [&]() {
{
        vsp::SetParmValUpdate( j.a, j.value );
        string err = TakeErrors();
        Watch( "Parameter change", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
        }();
        return true;
    }
    if ( j.op == "move" )
    {
        [&]() {
{
        double delta[3];
        if ( j.guarded )
        {
            const char *p = j.b.c_str();
            const char *end = p + j.b.size();
            bool valid = std::none_of( j.b.begin(), j.b.end(), []( unsigned char c ) { return std::isspace( c ); } );
            for ( int i = 0; valid && i < 3; ++i )
            {
                char *next;
                errno = 0;
                delta[i] = strtod( p, &next );
                valid = next != p && errno != ERANGE && std::isfinite( delta[i] ) &&
                        ( i == 2 ? next == end : next < end && *next == ',' );
                if ( valid ) p = i == 2 ? next : next + 1;
            }
            if ( !valid )
            {
                PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                      ",\"ok\":false,\"error\":\"INVALID_ARGUMENT\",\"code\":\"INVALID_ARGUMENT\","
                      "\"outcome\":\"not_written\",\"actual\":null}" );
                return;
            }
        }
        else
        {
            vector< string > c = SplitCsv( j.b );
            delta[0] = c.size() > 0 ? atof( c[0].c_str() ) : 0;
            delta[1] = c.size() > 1 ? atof( c[1].c_str() ) : 0;
            delta[2] = c.size() > 2 ? atof( c[2].c_str() ) : 0;
        }
        vec3d d( delta[0], delta[1], delta[2] );
        vector< string > ids = SplitCsv( j.a );
        if ( j.guarded )
        {
            if ( j.a.empty() || j.a.front() == ',' || j.a.back() == ',' || j.a.find( ",," ) != string::npos )
                return ParmWriteFailure( j.id, "Move requires non-empty geom IDs", "not_written", "null" );
            string err;
            for ( const string &id : ids )
                if ( !CurrentModelGeom( id, err, nullptr, true ) ) return ParmWriteFailure( j.id, err, "not_written", "null" );
        }
        if ( !BeginGuardedWrite() ) return;
        vsp::MirrorMoveGeoms( ids, d );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectWriteError( "move" );
#endif
        DrainedErrors errors;
        string err;
        if ( j.guarded ) { errors = TakeWriteErrors(); err = errors.message; }
        else err = TakeErrors();
        Watch( "Move", true );
        if ( j.guarded && errors.had_errors ) return ParmWriteFailure( j.id, err, "unknown", "null" );
        return Result( j.id, err, "{\"ok\":true}" );
    }
        }();
        return true;
    }
    if ( j.op == "duplicate" )
    {
        [&]() {
{
        vector< string > copies = vsp::MirrorDuplicateGeoms( SplitCsv( j.a ) );
        // The copies become the selection, as in Blender.
        for ( size_t i = 0; i < copies.size(); i++ )
        {
            vsp::MirrorPickGeom( copies[i], i > 0 );
        }
        string err = TakeErrors();
        Watch( "Duplicate", true );
        return Result( j.id, err, "{\"ids\":" + StrArray( copies ) + "}" );
    }
        }();
        return true;
    }
    if ( j.op == "drawType" )
    {
        [&]() {
{
        for ( const string &id : SplitCsv( j.a ) )
        {
            vsp::SetGeomDrawType( id, (int)j.value );
        }
        string err = TakeErrors();
        Watch( "Draw type", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
        }();
        return true;
    }
    if ( j.op == "rotate" )
    {
        [&]() {
{
        vector< string > c = SplitCsv( j.b );
        vec3d axis( c.size() > 0 ? atof( c[0].c_str() ) : 0, c.size() > 1 ? atof( c[1].c_str() ) : 0,
                    c.size() > 2 ? atof( c[2].c_str() ) : 0 );
        vsp::MirrorRotateGeoms( SplitCsv( j.a ), axis, j.value );
        string err = TakeErrors();
        Watch( "Rotate", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
        }();
        return true;
    }
    if ( j.op == "origin" )
    {
        [&]() {
{
        vec3d p = vsp::MirrorGeomOrigin( j.a );
        string err = TakeErrors();
        char buf[128];
        snprintf( buf, sizeof( buf ), "[%.17g,%.17g,%.17g]", p.x(), p.y(), p.z() );
        return Result( j.id, err, buf );
    }
        }();
        return true;
    }
    return false;
}
}
