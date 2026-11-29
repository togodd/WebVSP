#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
std::mutex g_Mutex;
std::condition_variable g_Cv;
std::deque< Job > g_Jobs;
vector< string > g_Out;                              // JSON messages for take()
std::map< int, vector< uint8_t > > g_Binary;         // results for takeBinary()

#ifdef WEBVSP_SCRIPT_GUARD_TEST
// Capture only the nested probe's private result; normal output remains unchanged.
string *g_GcProbeCapture = nullptr;
#endif
void Emit( const string &json )
{
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    if ( g_GcProbeCapture && json.find( "{\"t\":\"result\",\"id\":-2147483000," ) == 0 )
    {
        *g_GcProbeCapture = json;
        return;
    }
#endif
    std::lock_guard< std::mutex > lock( g_Mutex );
    g_Out.push_back( json );
}


}
