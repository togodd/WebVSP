#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
//==== Requests ====//

// Only results are staged: watcher events must remain observable as they happen.

thread_local GuardedWriteState *g_GuardedWrite = nullptr;
thread_local BatchResultCapture *g_BatchCapture = nullptr;

#ifdef WEBVSP_SCRIPT_GUARD_TEST
// Test-only rendezvous uses a separate lock: take() must remain usable while
// the engine pthread is paused. The browser never waits on this condition.
std::mutex g_TestBarrierMutex;
std::condition_variable g_TestBarrierCv;
int g_TestBarrierPhase = 0; // 1: Watch entry, 2: before final guard check
int g_TestBarrierState = 0; // 0: idle, 1: armed, 2: paused, 3: timed out

bool TestBarrierArm( int phase )
{
    std::lock_guard< std::mutex > lock( g_TestBarrierMutex );
    if ( ( phase != 1 && phase != 2 ) || g_TestBarrierState != 0 ) return false;
    g_TestBarrierPhase = phase;
    g_TestBarrierState = 1;
    return true;
}

int TestBarrierState()
{
    std::lock_guard< std::mutex > lock( g_TestBarrierMutex );
    return g_TestBarrierState;
}

void TestBarrierRelease()
{
    std::lock_guard< std::mutex > lock( g_TestBarrierMutex );
    g_TestBarrierState = 0;
    g_TestBarrierCv.notify_all();
}

void TestWriteBarrier( int phase )
{
    if ( !g_GuardedWrite ) return;
    std::unique_lock< std::mutex > lock( g_TestBarrierMutex );
    if ( g_TestBarrierState != 1 || g_TestBarrierPhase != phase ) return;
    g_TestBarrierState = 2;
    if ( !g_TestBarrierCv.wait_for( lock, std::chrono::seconds( 15 ), [] { return g_TestBarrierState != 2; } ) )
        g_TestBarrierState = 3;
}

string g_InjectionArmed, g_InjectionActive, g_InjectionModule;

int ExecuteGuardedWriteInjection()
{
    return ScriptMgrSingleton::getInstance().ExecuteScript( g_InjectionModule.c_str(), "int main()" );
}

void InjectGuardedWriteScript( const char *phase )
{
    if ( g_GuardedWrite && g_InjectionActive == phase )
    {
        g_InjectionActive.clear();
        ExecuteGuardedWriteInjection();
    }
}
#endif

void PublishResult( const string &json )
{
    if ( g_GuardedWrite ) g_GuardedWrite->result = json;
    else Emit( json );
}

// Called immediately before the first potentially mutating API call.
bool BeginGuardedWrite()
{
    if ( !g_GuardedWrite ) return true;
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectGuardedWriteScript( "pre" );
#endif
    if ( g_GuardedWrite->guard.Attempted() ) return false;
    g_GuardedWrite->started = true;
    return true;
}

void Result( int id, const string &error, const string &value_json, bool binary  )
{
    if ( g_BatchCapture && !binary )
    {
        g_BatchCapture->ok = error.empty();
        g_BatchCapture->error = error;
        g_BatchCapture->value_json = value_json.empty() ? string( "null" ) : value_json;
        return;
    }
    if ( !error.empty() )
    {
        PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( id ) + ",\"ok\":false,\"error\":" + Quote( error ) + "}" );
    }
    else
    {
        PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( id ) + ",\"ok\":true" +
              ( binary ? ",\"bin\":true" : ",\"value\":" + ( value_json.empty() ? string( "null" ) : value_json ) ) + "}" );
    }
}


}
