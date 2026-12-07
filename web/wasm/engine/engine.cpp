// WebVSP's engine: the OpenVSP core (and, in the GUI build, its FLTK GUI mirrored to the page)
// compiled to WebAssembly, running in the browser tab.
//
//   - OpenVSP runs on its own thread (main() runs on a pthread: -sPROXY_TO_PTHREAD), which owns
//     the model and the GUI.
//   - The page calls in from the browser's main thread through a few thread-safe functions:
//       call( id, op, a, b, value )   queue a request (the operations below)
//       callGuarded( id, op, a, b, value, expectedEpoch ) queue one epoch-guarded job
//         expectedEpoch is a canonical unsigned decimal uint64 string. Before dispatch, an
//         invalid/mismatched epoch or missing Vehicle yields error/code STALE_MODEL and
//         outcome not_written. model includes modelEpoch (decimal string; empty if no Vehicle)
//         and modelEpochValid in its existing value object, captured in the same engine job.
//         This is protocol groundwork only: not all development-time facade calls are guarded.
//       mirrorEvent( json )           input for the mirrored GUI (WebMirror's event JSON)
//       take()                        everything produced since the last take(), as JSON:
//                                       {"out":[results and model events],"mirror":[GUI output]}
//       takeBinary( id )              a request's binary result (meshes), as a Uint8Array
//   - Between requests the engine pumps the GUI and watches the model for changes made in the
//     GUI, emitting "model_changed" events.
//
// Requests (op, a, b, value) and their results (the page's side is wasmRequest, wasmEngine.ts):
//   modelingProtocol                    fixed read-protocol declaration, unguarded
//   model, modelDiscovery, geomTypes, bbox   JSON (bbox: the shown geoms', or a="all" every geom's)
//     modelDiscovery is an unguarded internal snapshot that reports serializer errors.
//   mesh(a=geom id)                     binary "VSPM" mesh (format: web/frontend/src/api/mesh.ts)
//   addGeom(a=type, b=parent)           {"id":...}
//   deleteGeoms(a=comma-separated ids), liveDeleteGeom(a=geom id, value=clone delete policy)
//   liveCompPnt01 / liveCompNorm01(a=id,b="surface index,w",value=u) -> [x,y,z]
//   liveNumMainSurfs(a=id), liveUpdateGeom(a=id), liveSetGeomParent(a=id,b=parent)
//   liveCopyGeom(a=id), liveCutGeom(a=id,value=clone policy), livePasteGeom(a=parent)
//   guardedSetGeomName(a=geom id, b=name), guardedDeleteGeom(a=geom id)
//   setParm(a=parm id, value)           legacy unscoped write
//   geomSetParm(a=geom id, b=parm id, value), xsecSetParm(a=xsec id, b=parm id, value)
//     Single scoped write, not a transaction. Success value: {actual}; failure: error,
//     outcome ("not_written", "different", or "unknown") and actual (null if unknown).
//   agentGeometryInspectV1(a=geom id, b=UTF-8 field packet, value=0)
//     One unguarded live-geometry read with optional station, topology, parms and dimensions.
//     Scope failures are value objects with ok:false, code, message and current epoch if valid.
//   geomXSecs(a=geom id)                [{id, xsecs:[ids]}] in XSec surface/index order
//   fuselageXSecShapes(a=geom id)       [{id, xsecs:[{id, shape}]}] in surface/index order
//   wingXSecShapes(a=geom id)           same shape data, restricted to WING geoms
//   geomParmIDs(a=geom id), xsecParmIDs(a=xsec id)   linkable parm IDs
//   geomParm(a=geom id, b=parm id), xsecParm(a=xsec id, b=parm id)   parm metadata
//     Metadata: {id,value,type,name,group,container,lowerLimit,upperLimit,active}.
//     Non-finite numbers are null; errors are failed results, never default values.
//     Scope is precisely GetGeomParmIDs / GetXSecParmIDs (including their nested containers),
//     not every parm in the model. XSecs must be reachable from a current geom's XSec surfaces.
//     Page-side routes are defined in wasmEngine.ts; this is not a remote API.
//   guardedUpdate                        explicit Update(true), epoch-guarded and write-preflighted
//   liveXSecSurfXForm(a=surf id)   four rows of four numbers; liveSetXSecSurfXForm(a=surf id,
//     b=packet of the four rows) sets it
//   liveVecProjPnt01, liveVecAxisProjPnt01, liveVecFindRST, liveVecConvertRSTtoLMN,
//   liveVecConvertLMNtoRST, liveVecCurvature01
//     (a=geom, b=packet: surface, [axis], lists[, starting lists]) -> named arrays
//   liveBBoxSet, liveScaleIndependentBBoxSet(a=set)   {"ok":bool,"box":[xmin,ymin,zmin,xlen,ylen,zlen]}
//   liveAtmosphere(a=alt,b=delta_temp,value=type)     [temp,pres,pres_ratio,rho_ratio]
//   newModel, readFile(a=path), writeFile(a=path)   (paths in the in-memory file system)
//   snapshot(a=path): copy of the model for autosave, keeping its name and unsaved state
//   restoreSnapshot(a=path, b=name): load an autosave copy as unnamed and mark it unsaved
//   agentApplySnapshot(a=candidate scratch path, b=base scratch path + optional US and model name, value=base rev):
//         guarded atomic revision/base comparison and application as an unsaved edit
//   pick(a=geom id, b="1" to toggle)    select as if picked in the 3D view (shift/ctrl-click)
//   origin(a=geom id)                   [x,y,z] of the geom's origin
//   move(a=ids, b="dx,dy,dz")           move geoms by an offset (one undo step)
//   duplicate(a=ids)                    copy geoms in place and select the copies; {ids}
//   drawType(a=ids, value=type)         geoms' draw type (GEOM_DRAW_WIRE=0 ... NONE=4)
//   rotate(a=ids, b="ax,ay,az", value=degrees)  rotate geoms about a world axis, each about its
//                                       own origin (one undo step)

#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"
#include "custom_scripts.inc"

namespace webvsp
{
void RunImpl( const Job &j )
{
    if ( j.guarded )
    {
        if ( !GuardedOpAllowed( j.op ) )
        {
            PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                  ",\"ok\":false,\"error\":\"Operation is not permitted by the guarded bridge\","
                  "\"outcome\":\"not_written\",\"actual\":null}" );
            return;
        }
        uint64_t expected;
        Vehicle *veh = VehicleMgr.GetVehicle();
        if ( !ParseModelEpoch( j.expected_epoch, expected ) || !veh ||
             !veh->IsModelEpochValid() || veh->GetModelEpoch() != expected )
        {
            PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                  ",\"ok\":false,\"error\":\"STALE_MODEL\",\"code\":\"STALE_MODEL\","
                  "\"outcome\":\"not_written\",\"actual\":null}" );
            return;
        }
        if ( GuardedWrite( j.op ) && !SafeWriteContext( veh, j ) )
        {
            PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                  ",\"ok\":false,\"error\":\"UNSAFE_SCRIPT_CONTEXT\",\"code\":\"UNSAFE_SCRIPT_CONTEXT\","
                  "\"outcome\":\"not_written\",\"actual\":null}" );
            return;
        }
    }
    // Static declaration, not a model health or write-safety check. It calls no
    // model API, so leave the pre-existing global error stack untouched.
    if ( j.op == "modelingProtocol" )
        return Result( j.id, "", "{\"protocol\":\"webvsp-modeling\",\"version\":1,\"operations\":["
            "\"modelDiscovery\",\"model\",\"geomTypes\",\"bbox\",\"origin\",\"geomXSecs\","
            "\"fuselageXSecShapes\",\"wingXSecShapes\",\"geomParmIDs\",\"xsecParmIDs\","
            "\"geomParm\",\"xsecParm\",\"parm_value_id\",\"parm_int_value_id\",\"parm_name_id\",\"parm_type_id\","
            "\"fuselageLength\",\"guardedEpochV1\"]}" );
    TakeErrors();
    if ( j.op == "agentGeometryInspectV1" ) return AgentGeometryInspect( j );
    if ( j.op == "nativeControlOutlines" ) return NativeControlOutlines( j );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    if ( j.op == "protocolErrorStackProbe" )
    {
        // Run both probes synchronously on the engine thread: the GUI pump and
        // watcher must not consume or add errors between injection and inspection.
        auto &mgr = vsp::ErrorMgrSingleton::getInstance();
        auto probe = [&]( const string &op )
        {
            mgr.AddError( vsp::VSP_INVALID_ID, "protocol sentinel first" );
            mgr.AddError( vsp::VSP_INVALID_PTR, "protocol sentinel second" );
            int before = mgr.GetNumTotalErrors();
            string nested;
            string *previous = g_GcProbeCapture;
            struct RestoreCapture
            {
                string *previous;
                explicit RestoreCapture( string *p ) : previous( p ) {}
                ~RestoreCapture() { g_GcProbeCapture = previous; }
            } restore( previous );
            g_GcProbeCapture = &nested;
            RunImpl( { -2147483000, op, "", "", 0, false, "" } );
            int after = mgr.GetNumTotalErrors();
            string errors = "[";
            bool first = true;
            while ( mgr.GetNumTotalErrors() )
            {
                vsp::ErrorObj error = mgr.PopLastError();
                if ( !first ) errors += ",";
                first = false;
                errors += "{\"code\":" + std::to_string( static_cast< int >( error.GetErrorCode() ) ) +
                    ",\"message\":" + Quote( error.GetErrorString() ) + "}";
            }
            errors += "]";
            return "{\"before\":" + std::to_string( before ) + ",\"after\":" + std::to_string( after ) +
                ",\"errors\":" + errors + ",\"reply\":" + ( nested.empty() ? "null" : nested ) + "}";
        };
        string protocol = probe( "modelingProtocol" );
        string control = probe( "webvspDefinitelyUnknownOperation" );
        return Result( j.id, "", "{\"protocol\":" + protocol + ",\"control\":" + control +
            ",\"firstCode\":" + std::to_string( static_cast< int >( vsp::VSP_INVALID_ID ) ) +
            ",\"secondCode\":" + std::to_string( static_cast< int >( vsp::VSP_INVALID_PTR ) ) + "}" );
    }
    if ( j.op == "guardedWriteErrorInjection" )
    {
        if ( j.a != "clear" && j.a != "FindGeoms" && j.a != "GetXSecSurfIDVec" &&
             j.a != "GetNumXSec" && j.a != "GetXSec" && j.a != "GetXSecParmIDs" && j.a != "GetGeomParmIDs" &&
             j.a != "metadata" && j.a != "setter" && j.a != "readback" &&
             j.a != "addUpdate" && j.a != "move" )
            return Result( j.id, "Invalid guarded write error point", "" );
        if ( j.a != "clear" && j.b != "empty" && j.b != "mixed" )
            return Result( j.id, "Invalid guarded write error mode", "" );
        g_WriteErrorArmed = j.a == "clear" ? "" : j.a;
        g_WriteErrorMode = j.b;
        return Result( j.id, "", "null" );
    }
    if ( j.op == "parmReadInjection" )
    {
        if ( j.a != "clear" && j.a != "FindGeoms" && j.a != "GetXSecSurfIDVec" &&
             j.a != "GetNumXSec" && j.a != "GetXSec" && j.a != "GetXSecShape" )
            return Result( j.id, "Invalid parameter read injection", "" );
        if ( j.b != "empty" && j.b != "message" && j.a != "clear" )
            return Result( j.id, "Invalid parameter read injection message", "" );
        g_ParmReadFault = j.a == "clear" ? "" : j.a;
        g_ParmReadFaultMessage = j.b == "empty" ? "" : "Injected parameter enumeration error";
        return Result( j.id, "", "null" );
    }
    if ( j.op == "serializerInjection" )
    {
        if ( j.a != "clear" && j.a != "model:early" && j.a != "model:middle" && j.a != "model:late" &&
             j.a != "bbox:early" && j.a != "bbox:middle" && j.a != "bbox:late" &&
             j.a != "agentGeometryInspectV1:early" && j.a != "agentGeometryInspectV1:middle" && j.a != "agentGeometryInspectV1:late" )
            return Result( j.id, "Invalid serializer injection", "" );
        g_SerializerFault = j.a == "clear" ? "" : j.a;
        return Result( j.id, "", "null" );
    }
    if ( j.op == "guardedWriteInjection" )
    {
        if ( j.a == "clear" )
        {
            g_InjectionArmed.clear();
            return Result( j.id, "", "{\"ok\":true}" );
        }
        if ( j.a != "pre" && j.a != "post" && j.a != "watch" && j.a != "control" )
            return Result( j.id, "Invalid injection phase", "" );
        if ( g_InjectionModule.empty() )
            g_InjectionModule = ScriptMgrSingleton::getInstance().ReadScriptFromMemory(
                "WebVSP_GuardedWriteInjection", "int main() { AddGeom(\"BLANK\"); return 0; }" );
        if ( g_InjectionModule.empty() ) return Result( j.id, "Could not compile injection script", "" );
        if ( j.a == "control" )
        {
            // Never leave a pending arm behind; execute the exact injection entry unguarded.
            g_InjectionArmed.clear();
            if ( g_GuardedWrite ) return Result( j.id, "Control requires an unguarded call", "" );
            int rc = ExecuteGuardedWriteInjection();
            string err = TakeErrors();
            if ( !err.empty() ) return Result( j.id, err, "" );
            return Result( j.id, "", "{\"rc\":" + std::to_string( rc ) + "}" );
        }
        g_InjectionArmed = j.a;
        return Result( j.id, "", "{\"ok\":true}" );
    }
    // Read-only observation; the fixture uses fixed sources and is test-build only.
    if ( j.op == "scriptSourceBuildState" )
        return Result( j.id, "", ScriptMgrSingleton::getInstance().TestSourceBuildAttempted() ? "true" : "false" );
    if ( j.op == "scriptSourceBuildFixture" )
    {
        ScriptMgrSingleton &mgr = ScriptMgrSingleton::getInstance();
        const string name = "WebVSP_SourceBuildDiagnostic";
        if ( j.a == "blocked" )
        {
            ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
            const string module = mgr.ReadScriptFromMemory( name, "int main() { return 0; } // blocked source probe" );
            return Result( j.id, "", string( "{\"blocked\":" ) + ( module.empty() ? "true" : "false" ) +
                ",\"attempted\":" + ( guard.Attempted() ? "true" : "false" ) + "}" );
        }
        if ( j.a == "failed" )
        {
            const string module = mgr.ReadScriptFromMemory( name, "int main( { invalid source probe" );
            return Result( j.id, "", string( "{\"failed\":" ) + ( module.empty() ? "true" : "false" ) + "}" );
        }
        if ( j.a == "success" )
        {
            const string module = mgr.ReadScriptFromMemory( name, "int main() { return 0; } // successful source probe" );
            const bool removed = !module.empty() && mgr.RemoveScript( module );
            return Result( j.id, "", string( "{\"success\":" ) + ( !module.empty() ? "true" : "false" ) +
                ",\"removed\":" + ( removed ? "true" : "false" ) + "}" );
        }
        return Result( j.id, "Invalid source build fixture", "" );
    }
    if ( j.op == "scriptPreflightFixture" ) return ScriptPreflightFixture( j );
    if ( j.op == "scriptModuleCacheGuardCheck" ) return ScriptModuleCacheGuardCheck( j.id, 0 );
    if ( j.op == "scriptModuleCacheGuardCreateFailure" ) return ScriptModuleCacheGuardCheck( j.id, 1 );
    if ( j.op == "scriptModuleCacheGuardRemoveFailure" ) return ScriptModuleCacheGuardCheck( j.id, 2 );
    if ( j.op == "scriptGuardCheck" ) return ScriptGuardCheck( j.id );
    if ( j.op == "scriptGcGuardCheck" ) return ScriptGcGuardCheck( j.id );
    if ( j.op == "scriptNormalGcAutoOff" || j.op == "scriptNormalGcAutoOn" || j.op == "scriptNormalGcPositive" ||
         j.op == "scriptParmGcAutoOff" || j.op == "scriptParmGcAutoOn" || j.op == "scriptParmGcPositive" ) return ScriptNormalGcProbe( j );
#ifdef WEBVSP_PARM_REENTRY_TEST
    if ( j.op == "scriptSetterGcProbe" ) return ScriptSetterGcProbe( j );
#endif
    if ( j.op == "scriptReleaseGuardCheck" ) return ScriptReleaseGuardCheck( j.id );
    if ( j.op == "advLinkGuardCheck" ) return AdvLinkGuardCheck( j.id );
    if ( j.op == "storedGeomTypesCheck" ) return StoredGeomTypesCheck( j.id );
#endif

#ifdef WEBVSP_SCRIPT_GUARD_TEST
    // Test-only detached copy with known IDs; never part of the public bridge. Use only
    // in a disposable model, with no intervening geom deletion/replacement: epoch and
    // pointer checks do not exclude an ABA reuse of both an ID and an address.
    static std::map< string, std::pair< uint64_t, Geom* > > parameter_test_copies;
    if ( j.op == "parameterDetachedFixture" )
    {
        Vehicle *veh = VehicleMgr.GetVehicle();
        string err;
        if ( !CurrentModelGeom( j.a, err ) ) return Result( j.id, err, "" );
        vector< string > copies = veh->CopyGeomVec( vector< string >( 1, j.a ) );
        if ( copies.size() != 1 ) return Result( j.id, "Could not create detached geom", "" );
        vector< string > ids = vsp::GetGeomParmIDs( copies[0] );
        err = TakeErrors();
        string sections;
        bool found = false;
        if ( err.empty() ) GeomXSecs( copies[0], sections, found, "", err );
        if ( !err.empty() )
        {
            veh->DeleteGeomVec( copies );
            return Result( j.id, err, "" );
        }
        parameter_test_copies[copies[0]] = { veh->GetModelEpoch(), veh->FindGeom( copies[0] ) };
        return Result( j.id, "", "{\"id\":" + Quote( copies[0] ) + ",\"parms\":" + StrArray( ids ) + ",\"surfaces\":" + sections + "}" );
    }
    if ( j.op == "parameterDetachedCleanup" )
    {
        Vehicle *veh = VehicleMgr.GetVehicle();
        auto it = parameter_test_copies.find( j.a );
        if ( it == parameter_test_copies.end() ) return Result( j.id, "Unknown test fixture", "" );
        uint64_t epoch = it->second.first;
        Geom *original = it->second.second;
        parameter_test_copies.erase( it );
        if ( !veh || !veh->IsModelEpochValid() || veh->GetModelEpoch() != epoch ||
             veh->FindGeom( j.a ) != original )
            return Result( j.id, "Test fixture model was replaced", "" );
        string err;
        if ( CurrentModelGeom( j.a, err ) ) return Result( j.id, "Refusing to delete current model geom", "" );
        if ( err != "Geom not found in the current model: " + j.a ) return Result( j.id, err, "" );
        veh->DeleteGeomVec( vector< string >( 1, j.a ) );
        return Result( j.id, "", "null" );
    }
#endif

    // ---- Native-like in-process analysis and results access ------------------
    // These run on the page's own model: a crash takes the session with it, and
    // analysis results stay in the page's ResultsMgr.

    // For analysis setters item 0 is the input name; remaining fields are values.

#ifdef WEBVSP_LIVE_BINARY_TEST
    // Fixed, test-only data in the real ResultsMgr; no caller-controlled values.
    if ( j.op == "liveBinaryStringTestFixture" )
    {
        Results *result = ResultsMgrSingleton::getInstance().CreateResults( "LiveBinaryStrings", "test only" );
        if ( !result ) return Result( j.id, "Could not create fixture", "" );
        const string big = string( 4095, 'a' ) + "\xE2\x82\xAC" + string( 8 * 1024 * 1024, 'b' );
        result->Add( new NameValData( "strings", vector< string >{ "", big, "\xF0\x9F\x98\x80", "tail" }, "test" ) );
        result->Add( new NameValData( "empty_strings", vector< string >{}, "test" ) );
        return Result( j.id, "", Quote( result->GetID() ) );
    }
    if ( j.op == "liveBinaryTestFixture" )
    {
        Results *result = ResultsMgrSingleton::getInstance().CreateResults( "LiveBinaryFixture", "test only" );
        if ( !result ) return Result( j.id, "Could not create fixture", "" );
        const double nan = std::numeric_limits< double >::quiet_NaN();
        const double inf = std::numeric_limits< double >::infinity();
        for ( size_t n : { size_t( 0 ), size_t( 4095 ), size_t( 4096 ), size_t( 4097 ), size_t( 8193 ) } )
        {
            vector< double > values( n );
            for ( size_t i = 0; i < n; ++i ) values[i] = static_cast< double >( i );
            if ( n >= 4096 ) { values[4093] = nan; values[4094] = inf; values[4095] = -inf; }
            if ( n > 4096 ) values[4096] = nan;
            result->Add( new NameValData( "n" + std::to_string( n ), values, "test" ) );
        }
        result->Add( new NameValData( "matrix", vector< vector< double > >{ {}, { nan, inf, -inf }, {}, vector< double >( 4097, 7.0 ) }, "test" ) );
        result->Add( new NameValData( "empty_matrix", vector< vector< double > >{}, "test" ) );
        result->Add( new NameValData( "ints", vector< int >{ INT32_MIN, 0, INT32_MAX }, "test" ) );
        result->Add( new NameValData( "points", vector< vec3d >{ vec3d( nan, inf, -inf ) }, "test" ) );
        return Result( j.id, "", Quote( result->GetID() ) );
    }
#endif
    // Explicit IDs only: one job, no traversal or relationship inference. VRM1
    // contains count, then (status, byte length, VRO1 bytes) for each input.

    // ---- Signature-driven generic API bridge -------------------------------
    // One line per native function lives in live_api_table.inc. The caller sends
    // the argument shape so this switch can unpack without a per-function branch.

    // ---- Live XSec / subsurface / set access (in-process mode) -------------

    // Check both transport representations before converting or calling OpenVSP.
    // stoi alone accepts prefixes such as "1.5" and "1e3".

    // ---- Editable XSec curves -----------------------------------------------

    // ---- Point cloud filters ------------------------------------------------
    // A point list travels as "x,y,z" lines; b splits into those lines plus the
    // operation's extra scalars, separated by \x1f.

    // ---- Measurement tools --------------------------------------------------

    // ---- Attributes ---------------------------------------------------------
    // Matrices travel as rows joined by ';' with cells joined by ','; vec3d lists
    // reuse the point encoding (entries by '\n', components by ',').

    // ---- Surface queries that need output parameters -----------------------
    // b carries the numeric arguments as decimal strings separated by \x1f.

    // ---- Vector surface queries: C++ out-parameters as JSON arrays --------
    // Each op takes a length-prefixed packet in b: the surface index first, then
    // the call's own items (point lists, coordinate lists, an axis index). The
    // out-parameters come back under fixed keys.

    if ( TryModelQueries( j ) ) return;
    if ( TryAnalysisOps( j ) ) return;
    if ( TryLiveApiBridge( j ) ) return;
    if ( TrySectionOps( j ) ) return;
    if ( TryParameterOps( j ) ) return;
    if ( TrySurfaceOps( j ) ) return;
    if ( TryUtilityOps( j ) ) return;
    if ( TryModelEdits( j ) ) return;
    if ( TryModelFiles( j ) ) return;
    Result( j.id, "unknown request: " + j.op, "" );
}

// Keep the guard alive across preflight, mutation, readback and Watch. Publish only
// after the guard has been removed and its final attempted state has been checked.
void Run( const Job &j )
{
    if ( !j.guarded || !GuardedWrite( j.op ) )
    {
        // A nested legacy/read job must not stage its result in an outer write.
        GuardedWriteState *previous = g_GuardedWrite;
        struct RestoreState
        {
            GuardedWriteState *previous;
            explicit RestoreState( GuardedWriteState *p ) : previous( p ) {}
            ~RestoreState() { g_GuardedWrite = previous; }
        } restore( previous );
        g_GuardedWrite = nullptr;
        return RunImpl( j );
    }

#ifdef WEBVSP_SCRIPT_GUARD_TEST
    // Consume before any preflight, including stale-epoch and unsafe-context failures.
    struct RestoreWriteError
    {
        string point, mode;
        RestoreWriteError() : point( std::move( g_WriteErrorActive ) ), mode( std::move( g_WriteErrorActiveMode ) )
        {
            g_WriteErrorActive = std::move( g_WriteErrorArmed );
            g_WriteErrorActiveMode = std::move( g_WriteErrorMode );
            g_WriteErrorArmed.clear();
            g_WriteErrorMode.clear();
        }
        ~RestoreWriteError() { g_WriteErrorActive = std::move( point ); g_WriteErrorActiveMode = std::move( mode ); }
    } restore_write_error;
    string previous_injection = std::move( g_InjectionActive );
    g_InjectionActive = std::move( g_InjectionArmed );
    g_InjectionArmed.clear();
    struct RestoreInjection
    {
        string previous;
        explicit RestoreInjection( string p ) : previous( std::move( p ) ) {}
        ~RestoreInjection() { g_InjectionActive = std::move( previous ); }
    } restore_injection( std::move( previous_injection ) );
#endif
    string result;
    {
        GuardedWriteState state;
        struct ResetState
        {
            GuardedWriteState *previous;
            explicit ResetState( GuardedWriteState *p ) : previous( p ) {}
            ~ResetState() { g_GuardedWrite = previous; }
        } reset( g_GuardedWrite );
        g_GuardedWrite = &state;
        bool threw = false;
        try { RunImpl( j ); }
        catch ( ... )
        {
            // Once mutation begins, preserve the engine's fail-stop behavior.
            if ( state.started ) throw;
            threw = true;
        }

#ifdef WEBVSP_SCRIPT_GUARD_TEST
        TestWriteBarrier( 2 ); // guard still alive, before its final state is checked
#endif
        if ( state.guard.Attempted() )
            PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                ",\"ok\":false,\"error\":\"SCRIPT_REENTRY_BLOCKED\",\"code\":\"SCRIPT_REENTRY_BLOCKED\",\"outcome\":" +
                Quote( state.started ? "unknown" : "not_written" ) + ",\"actual\":null}" );
        else if ( threw )
            ParmWriteFailure( j.id, "Write operation threw an exception", state.started ? "unknown" : "not_written", "null" );
        else if ( state.result.empty() )
            ParmWriteFailure( j.id, "Write operation produced no result", state.started ? "unknown" : "not_written", "null" );
        result = std::move( state.result );
    }
    Emit( result );
}

#ifdef WEBVSP_SCRIPT_GUARD_TEST
#include "script_normal_gc_probe.inc"
#ifdef WEBVSP_PARM_REENTRY_TEST
#include "script_setter_gc_probe.inc"
#endif
#endif

bool g_Gui = false;

// Keep each turn bounded even when producers continuously enqueue work. The clock is
// sampled only between jobs: an individual OpenVSP operation must run to completion.
// BEGIN queue turn implementation (also exercised by tests/queue_turn_test.py)
template < typename Clock >
void DrainJobTurn()
{
    constexpr size_t max_jobs = 32;
    const auto deadline = Clock::now() + std::chrono::milliseconds( 8 );
    for ( size_t count = 0; count < max_jobs; ++count )
    {
        if ( count && Clock::now() >= deadline ) break;
        Job j;
        {
            std::lock_guard< std::mutex > lock( g_Mutex );
            if ( g_Jobs.empty() ) break;
            j = std::move( g_Jobs.front() );
            g_Jobs.pop_front();
        }
        Run( j );
    }
}
// END queue turn implementation

} // namespace webvsp

using namespace webvsp;

//==== Engine thread ====//

int main()
{
    // OpenVSP discovers custom components once inside Vehicle::Init() (triggered
    // by VSPCheckSetup() below via CustomGeomMgr::ReadCustomScripts(), which guards
    // with a one-shot static flag). Stage embedded .vsppart scripts BEFORE calling
    // VSPCheckSetup() into both /CustomScripts and $HOME/CustomScripts so every
    // custom component type is discovered regardless of cwd (/work vs /).
    {
        auto stageCustomDir = []( const string &dir )
        {
            mkdir( dir.c_str(), 0755 );
            for ( int i = 0; i < kCustomScriptCount; ++i )
            {
                const string path = dir + "/" + kCustomScripts[i].name;
                if ( FILE *f = fopen( path.c_str(), "wb" ) )
                {
                    fwrite( kCustomScripts[i].body, 1, strlen( kCustomScripts[i].body ), f );
                    fclose( f );
                }
            }
        };
        stageCustomDir( "/CustomScripts" );
        if ( const char *home = getenv( "HOME" ); home && home[0] )
        {
            const string homeStr( home );
            if ( homeStr != "/" )
            {
                mkdir( homeStr.c_str(), 0755 );
                stageCustomDir( homeStr + "/CustomScripts" );
            }
        }
    }
    vsp::VSPCheckSetup();
    // Errors are collected per request (TakeErrors) and returned to the page, not printed.
    vsp::ErrorMgrSingleton::getInstance().SilenceErrors();
    // VSPAERO's programs, compiled to WebAssembly, are run by the page (WebProcess.h):
    // OpenVSP only checks that they exist, so give it a folder with placeholders.
    mkdir( "/bin", 0755 );
    for ( const char *exe : { "/bin/vspaero", "/bin/vsploads", "/bin/vspviewer" } )
    {
        if ( FILE *f = fopen( exe, "w" ) )
        {
            fputs( "run by the web page\n", f );
            fclose( f );
        }
    }
    vsp::SetVSPAEROPath( "/bin" );
    // Listen on the same channel the VSPAERO screen uses, without replacing it.
    GetSolverLog().SetName( "ScreenMgr" );
    GetSolverLog().Register();
#ifdef VSP_WASM_GUI
    vsp::InitGUI();
    vsp::MirrorEnable();
    g_Gui = true;
#endif
    TakeErrors();
    g_TreeSig = TreeSignature();
    vector< string > changed, removed;
    RefreshFingerprints( changed, removed );
    Emit( "{\"type\":\"engine_ready\",\"gui\":" + string( g_Gui ? "true" : "false" ) + "}" );

    auto last_watch = std::chrono::steady_clock::now();
    while ( true )
    {
        // Requests first, then let the GUI process timers/events and produce its diff.
        // DrainJobTurn preserves FIFO, never abandons a queued job, and yields after a
        // small count/time budget so GUI/watch work cannot starve under a request flood.
        DrainJobTurn< std::chrono::steady_clock >();
        if ( g_Gui )
        {
            vsp::MirrorPump( 0.005 );
        }
        else
        {
            // Wake immediately when the page queues a request; otherwise sample the
            // watch interval without a fixed 5 ms busy-poll.
            std::unique_lock< std::mutex > lock( g_Mutex );
            g_Cv.wait_for( lock, std::chrono::milliseconds( 50 ), [] { return !g_Jobs.empty(); } );
        }
        auto now = std::chrono::steady_clock::now();
        if ( now - last_watch > std::chrono::milliseconds( 150 ) )
        {
            last_watch = now;
            Watch();
        }
    }
    return 0;
}

//==== Called from the browser's main thread ====//

namespace
{

void Call( int id, const string &op, const string &a, const string &b, double value )
{
    std::lock_guard< std::mutex > lock( g_Mutex );
    g_Jobs.push_back( { id, op, a, b, value, false, "" } );
    g_Cv.notify_one();
}

void CallGuarded( int id, const string &op, const string &a, const string &b, double value,
                  const string &expected_epoch )
{
    // The guard travels in the very same queued job as the operation, not a separate request.
    std::lock_guard< std::mutex > lock( g_Mutex );
    g_Jobs.push_back( { id, op, a, b, value, true, expected_epoch } );
    g_Cv.notify_one();
}

void MirrorEvent( const string &json )
{
#ifdef VSP_WASM_GUI
    vsp::MirrorPostEvent( json ); // thread-safe: queued for the engine thread
#else
    (void)json;
#endif
}

string Take()
{
    string out;
    {
        std::lock_guard< std::mutex > lock( g_Mutex );
        out = "{\"out\":[";
        for ( size_t i = 0; i < g_Out.size(); i++ )
        {
            out += ( i ? "," : "" ) + g_Out[i];
        }
        g_Out.clear();
    }
#ifdef VSP_WASM_GUI
    out += "],\"mirror\":" + vsp::MirrorTakeOutput() + ",\"proc\":" + WebProcess::TakeRequests() + "}";
#else
    out += "],\"mirror\":[],\"proc\":" + WebProcess::TakeRequests() + "}";
#endif
    return out;
}

// A program's output and exit, from the page (see WebProcess.h).
void ProcessOutput( int id, const string &text )
{
    GetSolverLog().Append( text );
    WebProcess::Output( id, text );
}

void ProcessExit( int id, int code )
{
    WebProcess::Exit( id, code );
}

emscripten::val TakeBinary( int id )
{
    vector< uint8_t > b;
    {
        std::lock_guard< std::mutex > lock( g_Mutex );
        auto it = g_Binary.find( id );
        if ( it == g_Binary.end() )
        {
            return emscripten::val::null();
        }
        b = std::move( it->second );
        g_Binary.erase( it );
    }
    // Copied into an ordinary (non-shared) buffer owned by JS.
    return emscripten::val::global( "Uint8Array" ).new_( emscripten::typed_memory_view( b.size(), b.data() ) );
}

void RequestFull()
{
    vsp::MirrorRequestFull();
}

} // namespace

EMSCRIPTEN_BINDINGS( openvsp )
{
    emscripten::function( "call", &Call );
    emscripten::function( "callGuarded", &CallGuarded );
    emscripten::function( "mirrorEvent", &MirrorEvent );
    emscripten::function( "take", &Take );
    emscripten::function( "takeBinary", &TakeBinary );
    emscripten::function( "requestFull", &RequestFull );
    emscripten::function( "processOutput", &ProcessOutput );
    emscripten::function( "processExit", &ProcessExit );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    emscripten::function( "testBarrierArm", &TestBarrierArm );
    emscripten::function( "testBarrierState", &TestBarrierState );
    emscripten::function( "testBarrierRelease", &TestBarrierRelease );
#endif
}
