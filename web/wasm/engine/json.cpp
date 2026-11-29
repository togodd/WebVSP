#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
//==== Minimal JSON writing ====//

string Quote( const string &s )
{
    string out = "\"";
    for ( unsigned char c : s )
    {
        switch ( c )
        {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if ( c < 0x20 )
                {
                    char buf[8];
                    snprintf( buf, sizeof( buf ), "\\u%04x", c );
                    out += buf;
                }
                else
                {
                    out += ( char ) c;
                }
        }
    }
    return out + "\"";
}

string Num( double v )
{
    if ( !std::isfinite( v ) )
    {
        return "null";
    }
    char buf[32];
    snprintf( buf, sizeof( buf ), "%.17g", v );
    return buf;
}

string StrArray( const vector< string > &v )
{
    string out = "[";
    for ( size_t i = 0; i < v.size(); i++ )
    {
        out += ( i ? "," : "" ) + Quote( v[i] );
    }
    return out + "]";
}

// API errors raised since the last call, as one message (empty if none).
string TakeErrors()
{
    string msg;
    vsp::ErrorMgrSingleton &mgr = vsp::ErrorMgrSingleton::getInstance();
    while ( mgr.GetNumTotalErrors() )
    {
        string e = mgr.PopLastError().GetErrorString();
        msg = msg.empty() ? e : e + "; " + msg;
    }
    return msg;
}


}
