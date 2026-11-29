#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
// This diagnostic is absent unless explicitly compiled in (e.g. with
// -DWEBVSP_SCRIPT_GUARD_TEST). It accepts no script or other caller-controlled input.
#ifdef WEBVSP_SCRIPT_GUARD_TEST
// Fixed VM/cache probe; only a single engine owner job touches these fixtures.
// Diagnostic evidence only, not a safety guarantee; use an isolated test instance.
void ScriptModuleCacheGuardCheck( int id, int fault )
{
    static bool used = false;
    if ( used ) return Result( id, "Disposable probe already used; discard instance", "" );
    used = true; // Irreversible even on failure: this instance is disposable.
    ScriptMgrSingleton &mgr = ScriptMgrSingleton::getInstance();
    asIScriptEngine *engine = mgr.GetTestScriptEngine();
    const string name = "WebVSP_VMCacheProbe_f4a63be_839517";
    const string other = "WebVSP_VMCacheProbeOther_f4a63be_839517";
    const string source = "int WebVSP_VMCacheProbe_f4a63be_839517() { return 839517; }";
    const string changed = "int WebVSP_VMCacheProbe_f4a63be_839517() { return 839518; }";
    if ( !engine || asGetActiveContext() ||
         engine->GetModule( name.c_str(), asGM_ONLY_IF_EXISTS ) ||
         engine->GetModule( other.c_str(), asGM_ONLY_IF_EXISTS ) ||
         mgr.TestModuleFixtureConflict( name, other, source, changed ) )
        return Result( id, "Probe module already exists or VM unavailable", "" );

    try
    {
    const bool baseline = engine->GetModule( name.c_str(), asGM_ONLY_IF_EXISTS ) != nullptr;
    // The failure fixture has invalid syntax: builder may leave a VM module without
    // a map entry. Never discard it directly; destroy the disposable instance.
    string created = mgr.ReadScriptFromMemory( name, fault == 1 ? "int WebVSP_BrokenProbe( {" : source );
    if ( created != name ) return Result( id, "Tainted disposable instance: fixture creation failed", "" );
    asIScriptModule *module = engine->GetModule( name.c_str(), asGM_ONLY_IF_EXISTS );
    bool initial, cache_same, after_cache, changed_rejected, after_changed;
    bool remove_rejected, after_remove, sticky_after_cache, intact;
    {
        ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
        initial = guard.Attempted();
        cache_same = mgr.ReadScriptFromMemory( name, source ) == name &&
                     engine->GetModule( name.c_str(), asGM_ONLY_IF_EXISTS ) == module;
        after_cache = guard.Attempted();
        changed_rejected = mgr.ReadScriptFromMemory( other, changed ).empty() &&
                           !engine->GetModule( other.c_str(), asGM_ONLY_IF_EXISTS );
        after_changed = guard.Attempted();
        sticky_after_cache = mgr.ReadScriptFromMemory( name, source ) == name && guard.Attempted();
        remove_rejected = !mgr.RemoveScript( name );
        after_remove = guard.Attempted();
        intact = engine->GetModule( name.c_str(), asGM_ONLY_IF_EXISTS ) == module;
    }
    bool remove_initial, remove_alone_rejected, remove_alone_attempted;
    {
        ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
        remove_initial = guard.Attempted();
        remove_alone_rejected = !mgr.RemoveScript( name );
        remove_alone_attempted = guard.Attempted();
    }
    // Simulate a failed removal without mutating the fixture. No retry: discard
    // the whole instance. Real failure is handled identically.
    bool removed = fault == 2 ? false : mgr.RemoveScript( name );
    bool absent = !engine->GetModule( name.c_str(), asGM_ONLY_IF_EXISTS );
    if ( fault == 2 ) return Result( id, "Tainted disposable instance: injected cleanup failure", "" );
    if ( !removed || !absent ) return Result( id, "Tainted disposable instance: actual cleanup failed", "" );
    if ( baseline || !module || initial || !cache_same || after_cache || !changed_rejected ||
         !after_changed || !sticky_after_cache || !remove_rejected || !after_remove || !intact ||
         remove_initial || !remove_alone_rejected || !remove_alone_attempted )
        return Result( id, "Tainted disposable instance: diagnostic assertion failed", "" );
    auto b = []( bool value ) { return value ? "true" : "false"; };
    string json = string( "{\"baseline\":" ) + b( baseline ) + ",\"created\":" + b( module != nullptr ) +
        ",\"initial\":" + b( initial ) + ",\"cacheSame\":" + b( cache_same ) +
        ",\"afterCache\":" + b( after_cache ) + ",\"changedRejected\":" + b( changed_rejected ) +
        ",\"afterChanged\":" + b( after_changed ) + ",\"stickyAfterCache\":" + b( sticky_after_cache ) +
        ",\"removeRejected\":" + b( remove_rejected ) + ",\"afterRemove\":" + b( after_remove ) +
        ",\"intact\":" + b( intact ) + ",\"removeInitial\":" + b( remove_initial ) +
        ",\"removeAloneRejected\":" + b( remove_alone_rejected ) + ",\"removeAloneAttempted\":" + b( remove_alone_attempted ) +
        ",\"removed\":" + b( removed ) + ",\"absent\":" + b( absent ) + "}";
    return Result( id, "", json );
    }
    catch ( ... )
    {
        return Result( id, "Tainted disposable instance: probe exception", "" );
    }
}

// One-shot probe for a fresh, disposable module only. Empty geometry alone cannot
// prove a model is disposable: this operation must never be used on a user session.
void ScriptGcGuardCheck( int id )
{
    static bool used = false;
    Vehicle *veh = VehicleMgr.GetVehicle();
    ScriptMgrSingleton &mgr = ScriptMgrSingleton::getInstance();
    asIScriptEngine *engine = mgr.GetTestScriptEngine();
    asUINT gc_objects = 0;
    if ( engine ) engine->GetGCStatistics( &gc_objects );
    if ( used || !veh || !veh->IsModelEpochValid() || !veh->GetGeomStoreVec().empty() ||
         !vsp::FindGeoms().empty() || !AdvLinkMgr.GetLinks().empty() || !engine ||
         asGetActiveContext() || gc_objects != 0 )
        return Result( id, "Requires a fresh disposable empty test module", "" );
    used = true;

    // Cleanup runs on all ordinary exits and exceptions, with auto GC restored last.
    struct Cleanup
    {
        asIScriptEngine *engine;
        ScriptMgrSingleton &mgr;
        asPWORD auto_gc;
        string module, victim;
        ~Cleanup()
        {
            // Drain a partially constructed cycle before its module and victim disappear.
            engine->GarbageCollect( asGC_FULL_CYCLE );
            if ( !module.empty() ) mgr.RemoveScript( module );
            if ( !victim.empty() )
            {
                Vehicle *v = VehicleMgr.GetVehicle();
                if ( v && v->FindGeom( victim ) ) v->DeleteGeomVec( { victim } );
            }
            engine->SetEngineProperty( asEP_AUTO_GARBAGE_COLLECT, auto_gc );
        }
    } cleanup{ engine, mgr, engine->GetEngineProperty( asEP_AUTO_GARBAGE_COLLECT ), "", "" };

    if ( engine->SetEngineProperty( asEP_AUTO_GARBAGE_COLLECT, 0 ) < 0 )
        return Result( id, "Could not disable automatic GC", "" );
    cleanup.victim = vsp::AddGeom( "BLANK" );
    if ( cleanup.victim.empty() || !veh->FindGeom( cleanup.victim ) )
        return Result( id, "Could not create victim", "" );
    const string script = "int destroyed = 0; class Cycle { Cycle@ self; "
        "~Cycle() { destroyed++; DeleteGeom(\"" + cleanup.victim + "\"); } } "
        "int main() { Cycle@ c = Cycle(); @c.self = c; return 0; }";
    cleanup.module = mgr.ReadScriptFromMemory( "WebVSP_GcGuardProbe", script );
    if ( cleanup.module.empty() ) return Result( id, "Could not build GC fixture", "" );
    asIScriptModule *module = engine->GetModule( cleanup.module.c_str() );
    int index = module ? module->GetGlobalVarIndexByName( "destroyed" ) : -1;
    int *destroyed = index >= 0 ? static_cast< int * >( module->GetAddressOfGlobalVar( index ) ) : nullptr;
    if ( !destroyed ) return Result( id, "Could not read destructor counter", "" );
    int rc = mgr.ExecuteScript( cleanup.module.c_str(), "int main()" );
    bool alive_before = veh->FindGeom( cleanup.victim ) != nullptr;
    int before = *destroyed;
    bool initial = false, attempted = false;
    int gc_rc;
    {
        ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
        initial = guard.Attempted();
        gc_rc = engine->GarbageCollect( asGC_FULL_CYCLE );
        attempted = guard.Attempted();
    }
    int after = *destroyed;
    bool alive_after = veh->FindGeom( cleanup.victim ) != nullptr;
    auto boolean = []( bool value ) { return value ? "true" : "false"; };
    string json = "{\"executeRc\":" + std::to_string( rc ) + ",\"gcRc\":" + std::to_string( gc_rc ) +
        ",\"aliveBefore\":" + boolean( alive_before ) + ",\"aliveAfter\":" + boolean( alive_after ) +
        ",\"destroyedBefore\":" + std::to_string( before ) + ",\"destroyedAfter\":" + std::to_string( after ) +
        ",\"initial\":" + boolean( initial ) + ",\"attempted\":" + boolean( attempted ) + "}";
    string err = TakeErrors();
    return Result( id, err, json );
}

// Probe reference-count destruction, separately from cycle collection. Never run on a
// user session: empty geometry alone does not establish that a model is disposable.
void ScriptReleaseGuardCheck( int id )
{
    static bool used = false;
    Vehicle *veh = VehicleMgr.GetVehicle();
    ScriptMgrSingleton &mgr = ScriptMgrSingleton::getInstance();
    asIScriptEngine *engine = mgr.GetTestScriptEngine();
    asUINT gc_objects = 0;
    if ( engine ) engine->GetGCStatistics( &gc_objects );
    if ( used || !veh || !veh->IsModelEpochValid() || !veh->GetGeomStoreVec().empty() ||
         !vsp::FindGeoms().empty() || !AdvLinkMgr.GetLinks().empty() || !engine ||
         asGetActiveContext() || gc_objects != 0 )
        return Result( id, "Requires a fresh disposable empty test module", "" );
    used = true;

    struct Cleanup
    {
        asIScriptEngine *engine;
        ScriptMgrSingleton &mgr;
        asPWORD auto_gc;
        string module, victim;
        asITypeInfo *type = nullptr;
        void *object = nullptr;
        ~Cleanup()
        {
            if ( object ) engine->ReleaseScriptObject( object, type );
            if ( !module.empty() ) mgr.RemoveScript( module );
            if ( !victim.empty() )
            {
                Vehicle *v = VehicleMgr.GetVehicle();
                if ( v && v->FindGeom( victim ) ) v->DeleteGeomVec( { victim } );
            }
            engine->SetEngineProperty( asEP_AUTO_GARBAGE_COLLECT, auto_gc );
        }
    } cleanup{ engine, mgr, engine->GetEngineProperty( asEP_AUTO_GARBAGE_COLLECT ), "", "" };

    if ( engine->SetEngineProperty( asEP_AUTO_GARBAGE_COLLECT, 0 ) < 0 ||
         engine->GetEngineProperty( asEP_AUTO_GARBAGE_COLLECT ) != 0 )
        return Result( id, "Could not disable automatic GC", "" );
    cleanup.victim = vsp::AddGeom( "BLANK" );
    if ( cleanup.victim.empty() || !veh->FindGeom( cleanup.victim ) )
        return Result( id, "Could not create victim", "" );
    const string script = "int destroyed = 0; class Probe { ~Probe() { destroyed++; DeleteGeom(\"" +
        cleanup.victim + "\"); } }";
    cleanup.module = mgr.ReadScriptFromMemory( "WebVSP_ReleaseGuardProbe", script );
    if ( cleanup.module.empty() ) return Result( id, "Could not build release fixture", "" );
    asIScriptModule *module = engine->GetModule( cleanup.module.c_str() );
    cleanup.type = module ? module->GetTypeInfoByDecl( "Probe" ) : nullptr;
    int index = module ? module->GetGlobalVarIndexByName( "destroyed" ) : -1;
    int *destroyed = index >= 0 ? static_cast< int * >( module->GetAddressOfGlobalVar( index ) ) : nullptr;
    if ( !cleanup.type || !destroyed ) return Result( id, "Could not inspect release fixture", "" );
    cleanup.object = engine->CreateScriptObject( cleanup.type );
    if ( !cleanup.object ) return Result( id, "Could not create release fixture object", "" );
    bool alive_before = veh->FindGeom( cleanup.victim ) != nullptr;
    int before = *destroyed;
    bool initial, attempted;
    {
        ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
        initial = guard.Attempted();
        void *object = cleanup.object;
        cleanup.object = nullptr; // Ownership transfers to ReleaseScriptObject exactly once.
        engine->ReleaseScriptObject( object, cleanup.type );
        attempted = guard.Attempted();
    }
    int after = *destroyed;
    bool alive_after = veh->FindGeom( cleanup.victim ) != nullptr;
    auto boolean = []( bool value ) { return value ? "true" : "false"; };
    string json = string( "{\"aliveBefore\":" ) + boolean( alive_before ) + ",\"aliveAfter\":" + boolean( alive_after ) +
        ",\"destroyedBefore\":" + std::to_string( before ) + ",\"destroyedAfter\":" + std::to_string( after ) +
        ",\"initial\":" + boolean( initial ) + ",\"attempted\":" + boolean( attempted ) + "}";
    return Result( id, TakeErrors(), json );
}

// Test-only, fixed fixtures survive across jobs; never accepts user-supplied script.
// Use only a disposable model and do not mutate fixtures between setup and cleanup.
// Epoch, pointer/name and geom ID checks do not prevent ABA or ID reuse: cleanup
// could delete another object after intervening mutations, even in the same epoch.
string g_PreflightFixtureKind, g_PreflightFixtureGeom, g_PreflightFixtureLinkName;
AdvLink *g_PreflightFixtureLink = nullptr;
uint64_t g_PreflightFixtureEpoch = 0;

void ScriptPreflightFixture( const Job &j )
{
    Vehicle *veh = VehicleMgr.GetVehicle();
    if ( j.a != "advlink" && j.a != "custom-detached" && j.a != "cleanup" )
        return Result( j.id, "Unknown preflight fixture", "" );
    if ( j.a == "cleanup" )
    {
        if ( veh && veh->IsModelEpochValid() && veh->GetModelEpoch() == g_PreflightFixtureEpoch )
        {
            if ( !g_PreflightFixtureGeom.empty() && veh->FindGeom( g_PreflightFixtureGeom ) )
                veh->DeleteGeomVec( { g_PreflightFixtureGeom } );
            if ( g_PreflightFixtureLink )
            {
                for ( AdvLink *link : AdvLinkMgr.GetLinks() )
                    if ( link == g_PreflightFixtureLink && link->GetName() == g_PreflightFixtureLinkName )
                    {
                        AdvLinkMgr.DelLink( link );
                        break;
                    }
            }
        }
        g_PreflightFixtureKind.clear();
        g_PreflightFixtureGeom.clear();
        g_PreflightFixtureLinkName.clear();
        g_PreflightFixtureLink = nullptr;
        g_PreflightFixtureEpoch = 0;
        return Result( j.id, TakeErrors(), "{\"kind\":\"cleanup\",\"id\":\"\",\"detached\":false}" );
    }
    if ( !veh || !veh->IsModelEpochValid() ) return Result( j.id, "No valid fixture vehicle", "" );
    if ( !g_PreflightFixtureKind.empty() ) return Result( j.id, "Clean up the existing fixture first", "" );
    g_PreflightFixtureEpoch = veh->GetModelEpoch();
    if ( j.a == "advlink" )
    {
        // An unbuilt link is enough: preflight must reject any link, not just valid ones.
        g_PreflightFixtureLink = AdvLinkMgr.AddLink( "WebVSP_Preflight_Fixture" );
        if ( !g_PreflightFixtureLink ) return Result( j.id, "Could not create fixture link", "" );
        g_PreflightFixtureLinkName = g_PreflightFixtureLink->GetName();
    }
    else
    {
        // CreateGeom inserts directly into the store without attaching to the tree and
        // does not initialize or execute a custom script.
        g_PreflightFixtureGeom = veh->CreateGeom( GeomType( CUSTOM_GEOM_TYPE, "WebVSP_Preflight_Fixture" ) );
        Geom *geom = veh->FindGeom( g_PreflightFixtureGeom );
        vector< string > tree = vsp::FindGeoms();
        if ( !geom || geom->GetType().m_Type != CUSTOM_GEOM_TYPE ||
             std::find( tree.begin(), tree.end(), g_PreflightFixtureGeom ) != tree.end() )
        {
            if ( geom ) veh->DeleteGeomVec( { g_PreflightFixtureGeom } );
            g_PreflightFixtureGeom.clear();
            return Result( j.id, "Could not create detached custom fixture", "" );
        }
    }
    g_PreflightFixtureKind = j.a;
    return Result( j.id, TakeErrors(), "{\"kind\":" + Quote( j.a ) + ",\"id\":" + Quote( g_PreflightFixtureGeom ) +
                   ",\"detached\":" + ( j.a == "custom-detached" ? "true" : "false" ) + "}" );
}

// Disposable-model integration check: the script may only delete the separately
// created victim, never the geom/parm whose setter remains on the C++ stack.
// Both the script and its target are generated here, not supplied by the caller.
void AdvLinkGuardCheck( int id )
{
    const size_t before = vsp::FindGeoms().size();
    const string driver = vsp::AddGeom( "BLANK" );
    const string victim = vsp::AddGeom( "BLANK" );
    const string input = vsp::FindParm( driver, "X_Rel_Location", "XForm" );
    AdvLink *link = nullptr;
    bool built = false, initial = false, attempted = false;
    bool below_alive = false, guarded_alive = false, unguarded_alive = true;
    if ( !driver.empty() && !victim.empty() && !input.empty() )
    {
        link = AdvLinkMgr.AddLink( "WebVSP_Guard_AdvLink_Check" );
        AdvLinkMgr.AddInput( input, "input_value" );
        link->SetScriptCode( "if (input_value > 0.75) { DeleteGeom(\"" + victim + "\"); }" );
        built = link->BuildScript();
        if ( built )
        {
            auto alive = [&]() {
                vector< string > geoms = vsp::FindGeoms();
                return std::find( geoms.begin(), geoms.end(), victim ) != geoms.end();
            };
            vsp::SetParmVal( input, 0.5 );
            below_alive = alive();
            {
                ScriptMgrSingleton::ExecuteScriptGuard guard( ScriptMgrSingleton::getInstance() );
                initial = guard.Attempted();
                vsp::SetParmVal( input, 1.0 );
                attempted = guard.Attempted();
                guarded_alive = alive();
            }
            // Change the input again, rather than calling ExecuteScript directly.
            vsp::SetParmVal( input, 2.0 );
            unguarded_alive = alive();
        }
    }
    if ( link ) AdvLinkMgr.DelLink( link );
    vector< string > remaining = vsp::FindGeoms();
    vector< string > cleanup;
    for ( const string &geom : remaining )
        if ( geom == driver || geom == victim ) cleanup.push_back( geom );
    vsp::DeleteGeomVec( cleanup );
    vsp::Update();
    string err = TakeErrors();
    Watch( "Advanced link guard check", true );
    auto boolean = []( bool value ) { return value ? "true" : "false"; };
    string json = "{\"built\":" + string( boolean( built ) ) +
        ",\"belowAlive\":" + boolean( below_alive ) + ",\"initial\":" + boolean( initial ) +
        ",\"attempted\":" + boolean( attempted ) + ",\"guardedAlive\":" + boolean( guarded_alive ) +
        ",\"unguardedAlive\":" + boolean( unguarded_alive ) +
        ",\"before\":" + std::to_string( before ) + ",\"afterCleanup\":" + std::to_string( vsp::FindGeoms().size() ) + "}";
    Result( id, err, json );
}

void ScriptGuardCheck( int id )
{
    ScriptMgrSingleton &mgr = ScriptMgrSingleton::getInstance();
    // A unique fixed module; retain it for repeated checks. Never execute user input.
    const string module = mgr.ReadScriptFromMemory( "WebVSP_ExecuteScriptGuard_Check",
        "int main() { AddGeom(\"BLANK\"); return 0; } // WebVSP guard check" );
    if ( module.empty() ) return Result( id, "Could not compile fixed guard-check script", "" );
    const vector< string > before = vsp::FindGeoms();
    auto count = []() { return vsp::FindGeoms().size(); };
    auto execute = [&]() { return mgr.ExecuteScript( module.c_str(), "int main()" ); };
    int unguarded = execute();
    size_t after_unguarded = count(), after_nested, after_inner;
    int nested_rc, inner_destroyed_rc;
    bool initial, outer_attempted, inner_initial, inner_attempted, outer_nested;
    {
        ScriptMgrSingleton::ExecuteScriptGuard outer( mgr );
        initial = outer.Attempted();
        {
            ScriptMgrSingleton::ExecuteScriptGuard inner( mgr );
            inner_initial = inner.Attempted();
            nested_rc = execute();
            after_nested = count();
            inner_attempted = inner.Attempted();
            outer_nested = outer.Attempted();
        }
        outer_attempted = outer.Attempted();
        inner_destroyed_rc = execute();
        after_inner = count();
    }
    // Also unlink a non-head guard, then verify exception unwinding releases a guard.
    bool non_lifo_attempted, unwind_attempted = false;
    int non_lifo_rc, unwind_rc;
    auto *older = new ScriptMgrSingleton::ExecuteScriptGuard( mgr );
    {
        ScriptMgrSingleton::ExecuteScriptGuard newer( mgr );
        delete older;
        non_lifo_rc = execute();
        non_lifo_attempted = newer.Attempted();
    }
    try
    {
        ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
        unwind_rc = execute();
        unwind_attempted = guard.Attempted();
        throw 42;
    }
    catch ( int ) {}
    size_t after_extra_guards = count();
    int restored = execute();
    size_t after_restored = count();

    // This fixed, diagnostic-only module is removed at the end of each check, so the
    // guarded read is genuinely a new build even when the diagnostic is run again.
    const string init_name = "WebVSP_Guard_GlobalInitializer_Check";
    const string init_source =
        "string webvsp_guard_geom = AddGeom(\"BLANK\"); int main() { return 0; } // WebVSP guard initializer check";
    string blocked_module;
    bool build_initial, build_attempted;
    {
        ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
        build_initial = guard.Attempted();
        blocked_module = mgr.ReadScriptFromMemory( init_name, init_source );
        build_attempted = guard.Attempted();
    }
    size_t after_blocked_build = count();
    string init_module = mgr.ReadScriptFromMemory( init_name, init_source );
    size_t after_build = count();
    bool remove_initial, remove_attempted, blocked_remove;
    {
        ScriptMgrSingleton::ExecuteScriptGuard guard( mgr );
        remove_initial = guard.Attempted();
        blocked_remove = mgr.RemoveScript( init_module );
        remove_attempted = guard.Attempted();
    }
    // A successful call demonstrates that the rejected removal left the module intact.
    int retained_rc = init_module.empty() ? 1 : mgr.ExecuteScript( init_module.c_str(), "int main()" );
    bool removed = !init_module.empty() && mgr.RemoveScript( init_module );
    string rebuilt_module = mgr.ReadScriptFromMemory( init_name, init_source );
    size_t after_rebuild = count();
    bool removed_rebuilt = !rebuilt_module.empty() && mgr.RemoveScript( rebuilt_module );
    vector< string > after = vsp::FindGeoms();
    vector< string > added;
    for ( const string &geom : after )
        if ( std::find( before.begin(), before.end(), geom ) == before.end() ) added.push_back( geom );
    vsp::DeleteGeomVec( added );
    vsp::Update();
    string err = TakeErrors();
    Watch( "Script guard check", true );
    auto boolean = []( bool value ) { return value ? "true" : "false"; };
    string json = "{\"before\":" + std::to_string( before.size() ) +
        ",\"unguardedRc\":" + std::to_string( unguarded ) + ",\"afterUnguarded\":" + std::to_string( after_unguarded ) +
        ",\"outerInitial\":" + boolean( initial ) +
        ",\"outerAttempted\":" + boolean( outer_attempted ) +
        ",\"innerInitial\":" + boolean( inner_initial ) + ",\"nestedRc\":" + std::to_string( nested_rc ) +
        ",\"innerAttempted\":" + boolean( inner_attempted ) + ",\"outerNested\":" + boolean( outer_nested ) +
        ",\"afterNested\":" + std::to_string( after_nested ) + ",\"innerDestroyedRc\":" + std::to_string( inner_destroyed_rc ) +
        ",\"afterInner\":" + std::to_string( after_inner ) +
        ",\"nonLifoRc\":" + std::to_string( non_lifo_rc ) + ",\"nonLifoAttempted\":" + boolean( non_lifo_attempted ) +
        ",\"unwindRc\":" + std::to_string( unwind_rc ) + ",\"unwindAttempted\":" + boolean( unwind_attempted ) +
        ",\"afterExtraGuards\":" + std::to_string( after_extra_guards ) + ",\"restoredRc\":" + std::to_string( restored ) +
        ",\"afterRestored\":" + std::to_string( after_restored ) +
        ",\"buildInitial\":" + boolean( build_initial ) + ",\"buildAttempted\":" + boolean( build_attempted ) +
        ",\"buildBlocked\":" + boolean( blocked_module.empty() ) + ",\"afterBlockedBuild\":" + std::to_string( after_blocked_build ) +
        ",\"buildSucceeded\":" + boolean( !init_module.empty() ) + ",\"afterBuild\":" + std::to_string( after_build ) +
        ",\"removeInitial\":" + boolean( remove_initial ) + ",\"removeAttempted\":" + boolean( remove_attempted ) +
        ",\"removeBlocked\":" + boolean( !blocked_remove ) + ",\"retainedRc\":" + std::to_string( retained_rc ) +
        ",\"removed\":" + boolean( removed ) + ",\"rebuildSucceeded\":" + boolean( !rebuilt_module.empty() ) +
        ",\"afterRebuild\":" + std::to_string( after_rebuild ) + ",\"removedRebuilt\":" + boolean( removed_rebuilt ) +
        ",\"afterCleanup\":" + std::to_string( count() ) + "}";
    Result( id, err, json );
}
#endif


}
