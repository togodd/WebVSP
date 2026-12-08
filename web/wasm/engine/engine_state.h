#pragma once
#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "VSP_Geom_API.h"
#include "ResultsMgr.h"
#include "APIErrorMgr.h"
#include "error_drain.h"
#include "AdvLinkMgr.h"
#include "DrawObj.h"
#include "MeshGeom.h"
#include "NGonMeshGeom.h"
#include "Vec3d.h"
#include "Vehicle.h"
#include "VehicleMgr.h"
#include "ParmMgr.h"
#include "AuxiliaryGeom.h"
#include "BORGeom.h"
#include "GearGeom.h"
#include "PropGeom.h"
#include "RoutingGeom.h"
#include "VSPAEROMgr.h"
#include "MessageMgr.h"
#include "WebProcess.h"
#include <angelscript.h>
#include "ScriptMgr.h"
#if defined(WEBVSP_SCRIPT_GUARD_TEST) && defined(WEBVSP_PARM_REENTRY_TEST)
#include "ParmMgr.h"
#include "ParmReentryTest.h"
#endif

#include <sys/stat.h>

#include <emscripten.h>
#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <algorithm>
#include <cerrno>
#include <cctype>
#include <cstdlib>
#include <chrono>
#include <condition_variable>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <functional>
#include <map>
#include <limits>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

using std::string;
using std::vector;


namespace webvsp
{
struct Job
{
    int id;
    string op, a, b;
    double value;
    bool guarded;
    string expected_epoch;
};

class SolverLog : public MessageBase
{
public:
    void MessageCallback( const MessageBase *, const MessageData &data ) override
    {
        if ( data.m_String != "VSPAEROSolverMessage" ) return;
        for ( const string &line : data.m_StringVec ) Append( line );
    }

    // The page hands the program output straight to ProcessOutput, which is the
    // reliable source; MessageMgr only carries the command line and "Done".
    void Append( const string &text )
    {
        std::lock_guard< std::mutex > lock( m_Mutex );
        m_Lines.push_back( text );
        m_Bytes += text.size();
        while ( m_Lines.size() > 400 || m_Bytes > 64 * 1024 )
        {
            m_Bytes -= m_Lines.front().size();
            m_Lines.erase( m_Lines.begin() );
        }
    }

    string Tail() const
    {
        std::lock_guard< std::mutex > lock( m_Mutex );
        string out;
        for ( const string &line : m_Lines ) out += line;
        return out;
    }

    void Clear()
    {
        std::lock_guard< std::mutex > lock( m_Mutex );
        m_Lines.clear();
        m_Bytes = 0;
    }

private:
    mutable std::mutex m_Mutex;
    vector< string > m_Lines;
    size_t m_Bytes = 0;
};

struct GuardedWriteState
{
    ScriptMgrSingleton::ExecuteScriptGuard guard;
    bool started = false;
    string result;
    GuardedWriteState() : guard( ScriptMgrSingleton::getInstance() ) {}
};

struct BatchResultCapture
{
    bool ok = false;
    string error;
    string value_json;
};

enum class MissingParmOwner { None, Geom, XSec };

constexpr size_t LIVE_MAX_VALUES = 400000;
constexpr size_t LIVE_MAX_CHARS = 6 * 1024 * 1024;
constexpr int INSPECT_CHILD_LIMIT = 256;
constexpr int INSPECT_TOPOLOGY_LIMIT = 64;
constexpr int INSPECT_LOOKUP_LIMIT = 16384;
constexpr size_t INSPECT_CONTAINER_LIMIT = 4096;
constexpr size_t INSPECT_SCAN_LIMIT = 16384;
constexpr size_t INSPECT_PARM_LIMIT = 48;
constexpr size_t INSPECT_DIMENSION_LIMIT = 24;
constexpr size_t INSPECT_SAMPLE_LIMIT = 24;
extern std::mutex g_Mutex;
extern std::condition_variable g_Cv;
extern std::deque< Job > g_Jobs;
extern vector< string > g_Out;
extern std::map< int, vector< uint8_t > > g_Binary;
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern string *g_GcProbeCapture;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern string g_SerializerFault;
#endif
extern int g_Rev;
extern bool g_Dirty;
extern string g_TreeSig;
extern std::unordered_map< string, size_t > g_Fingerprints;
string UndoStateJson();
string UndoHistoryJson( int max_steps = 32 );
extern thread_local GuardedWriteState *g_GuardedWrite;
extern thread_local BatchResultCapture *g_BatchCapture;
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern std::mutex g_TestBarrierMutex;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern std::condition_variable g_TestBarrierCv;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern int g_TestBarrierPhase;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern int g_TestBarrierState;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern string g_InjectionArmed, g_InjectionActive, g_InjectionModule;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern string g_ParmReadFault;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern string g_ParmReadFaultMessage;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern string g_WriteErrorArmed, g_WriteErrorMode, g_WriteErrorActive, g_WriteErrorActiveMode;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern string g_PreflightFixtureKind, g_PreflightFixtureGeom, g_PreflightFixtureLinkName;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern AdvLink *g_PreflightFixtureLink;
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
extern uint64_t g_PreflightFixtureEpoch;
#endif
extern bool g_Gui;
string Quote( const string &s );
string Num( double v );
string StrArray( const vector< string > &v );
string TakeErrors();
void Emit( const string &json );
void SerializerFault( const string &point );
void SerializerErrors( string *err );
string ModelJson( string *err = nullptr );
bool IsTriMesh( const string &type );
void Grow( double lo[3], double hi[3], double x, double y, double z );
string BBoxJson( bool all = false, string *err = nullptr );
SolverLog &GetSolverLog();
bool IsWireShadeObj( const string &geom_id, const string &obj_id );
void Put32( vector< uint8_t > &b, uint32_t v );
vector< uint8_t > MeshBytes( const string &id );
string TreeSignature();
size_t Fingerprint( const string &gid, std::unordered_map< string, size_t > &cache );
void RefreshFingerprints( vector< string > &changed, vector< string > &removed );
void EmitModelChanged( bool tree, const vector< string > &changed, const vector< string > &removed, const string &label );
void Watch( const string &label = "", bool force = false );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
bool TestBarrierArm( int phase );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
int TestBarrierState();
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void TestBarrierRelease();
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void TestWriteBarrier( int phase );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
int ExecuteGuardedWriteInjection();
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void InjectGuardedWriteScript( const char *phase );
#endif
void PublishResult( const string &json );
bool BeginGuardedWrite();
void Result( int id, const string &error, const string &value_json, bool binary = false );
string IntArrayJson( const vector< int > &values );
string LiveStringArray( const vector< string > &values );
bool LiveTooLarge( size_t n, string &err );
string LiveIntArray( const vector< int > &values );
string LiveDoubleArray( const vector< double > &values );
string LiveDoubleMatrix( const vector< vector< double > > &values, size_t &count );
string LiveVec3dArray( const vector< vec3d > &values );
string LiveTreeNumber( double value );
string LiveTreeValue( const NameValData *data );
vector< uint8_t > LiveBinaryObject( Results *result );
vector< uint8_t > LiveBinaryField( const NameValData *data, size_t row, size_t offset );
void LiveTreeAppend( const string &id, std::set< string > &seen, string &out, int depth = 0, bool *truncated = nullptr );
vector< string > SplitCsv( const string &s );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void InjectWriteError( const char *point );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void InjectParmReadFault( const char *point, bool guarded );
#endif
string TakeParmErrors( bool guarded );
DrainedErrors TakeWriteErrors();
bool TakeOwnerErrors( bool strict, bool guarded_read, string &err );
DrainedErrors TakeScopedWriteErrors( bool guarded );
bool CurrentModelGeom( const string &geom, string &err, MissingParmOwner *missing = nullptr, bool strict = false );
void ParmReadFailure( const Job &j, const string &err, MissingParmOwner missing );
bool GeomXSecs( const string &geom, string &json, bool &found, const string &wanted, string &err, bool guarded = false, bool strict = false );
bool ParmIDs( bool xsec, const string &owner, vector< string > &ids, string &err, MissingParmOwner *missing = nullptr, bool strict = false );
string ParmMetadataJson( const string &id, double value, int type, const string &name, const string &group,
                         const string &container, double lower, double upper, bool active );
bool ParmMetadata( const string &id, string &json, string &err, bool guarded = false );
bool FuselageLength( const string &geom, string &json, string &err, MissingParmOwner *missing = nullptr );
void ParmWriteFailure( int id, const string &error, const string &outcome, const string &actual );
void ScopedParmWrite( const Job &j, bool xsec );
bool ParseModelEpoch( const string &text, uint64_t &epoch );
bool LivePacket( const string &text, vector< string > &items );
string InspectLower( string text );
bool InspectInputText( const string &text );
bool InspectDimensionName( const string &name );
XSec *InspectOwnedXSec( const string &id, const string &surface_id );
void AgentGeometryInspect( const Job &j );
void NativeControlOutlines( const Job &j );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void ScriptModuleCacheGuardCheck( int id, int fault );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void ScriptGcGuardCheck( int id );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void ScriptReleaseGuardCheck( int id );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void ScriptPreflightFixture( const Job &j );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void AdvLinkGuardCheck( int id );
#endif
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void ScriptGuardCheck( int id );
#endif
bool GuardedOpAllowed( const string &op );
bool GuardedWrite( const string &op );
bool KnownNonCustomGeomType( int type );
bool SafeGeomTypeList( const vector< int > &types );
bool SafeStoredGeomTypes( const vector< Geom * > &geoms );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void StoredGeomTypesCheck( int id );
#endif
bool SafeWriteContext( Vehicle *veh, const Job &j );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
void ScriptNormalGcProbe( const Job &j );
#ifdef WEBVSP_PARM_REENTRY_TEST
void ScriptSetterGcProbe( const Job &j );
#endif
#endif
void RunImpl( const Job &j );
void Run( const Job &j );
bool TryModelQueries( const Job &j );
bool TryAnalysisOps( const Job &j );
bool TryLiveApiBridge( const Job &j );
bool TrySectionOps( const Job &j );
bool TryParameterOps( const Job &j );
bool TrySurfaceOps( const Job &j );
bool TryUtilityOps( const Job &j );
bool TryModelEdits( const Job &j );
bool TryModelFiles( const Job &j );

inline bool live_int_value( double value ) {
        return std::isfinite( value ) && std::trunc( value ) == value &&
               value >= std::numeric_limits< int >::min() && value <= std::numeric_limits< int >::max();
    }

inline bool live_int_text( const string &text, int &value ) {
        size_t i = 0;
        if ( !text.empty() && ( text[0] == '-' || text[0] == '+' ) ) i = 1;
        if ( i == text.size() ) return false;
        for ( ; i < text.size(); ++i ) if ( text[i] < '0' || text[i] > '9' ) return false;
        try { value = std::stoi( text ); return true; } catch ( ... ) { return false; }
    }

inline bool live_points( const string &text, vector< vec3d > &out )
    {
        out.clear();
        size_t pos = 0;
        while ( pos <= text.size() )
        {
            const size_t nl = text.find( '\n', pos );
            const string entry = text.substr( pos, nl == string::npos ? string::npos : nl - pos );
            if ( !entry.empty() )
            {
                const size_t c1 = entry.find( ',' ), c2 = entry.find( ',', c1 + 1 );
                if ( c1 == string::npos || c2 == string::npos ) return false;
                char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
                const string xs = entry.substr( 0, c1 ), ys = entry.substr( c1 + 1, c2 - c1 - 1 ), zs = entry.substr( c2 + 1 );
                const double x = std::strtod( xs.c_str(), &e1 ), y = std::strtod( ys.c_str(), &e2 ), z = std::strtod( zs.c_str(), &e3 );
                if ( xs.empty() || ys.empty() || zs.empty() || *e1 || *e2 || *e3 ||
                     !std::isfinite( x ) || !std::isfinite( y ) || !std::isfinite( z ) ) return false;
                out.push_back( vec3d( x, y, z ) );
            }
            if ( nl == string::npos ) break;
            pos = nl + 1;
        }
        return true;
    }

inline bool live_matrix( const string &text, vector< vector< double > > &rows )
    {
        rows.clear();
        size_t pos = 0;
        while ( pos <= text.size() )
        {
            const size_t semi = text.find( ';', pos );
            const string row = text.substr( pos, semi == string::npos ? string::npos : semi - pos );
            vector< double > cells;
            size_t cell = 0;
            while ( cell <= row.size() )
            {
                const size_t comma = row.find( ',', cell );
                const string part = row.substr( cell, comma == string::npos ? string::npos : comma - cell );
                char *end = nullptr;
                const double value = std::strtod( part.c_str(), &end );
                if ( part.empty() || end != part.c_str() + part.size() || !std::isfinite( value ) ) return false;
                cells.push_back( value );
                if ( comma == string::npos ) break;
                cell = comma + 1;
            }
            if ( cells.empty() ) return false;
            rows.push_back( cells );
            if ( semi == string::npos ) break;
            pos = semi + 1;
        }
        return !rows.empty();
    }

inline bool live_numbers( const string &text, vector< double > &values )
    {
        values.clear();
        size_t pos = 0;
        while ( pos <= text.size() )
        {
            const size_t sep = text.find( '\x1f', pos );
            const string part = text.substr( pos, sep == string::npos ? string::npos : sep - pos );
            char *end = nullptr;
            const double value = std::strtod( part.c_str(), &end );
            if ( part.empty() || end != part.c_str() + part.size() || !std::isfinite( value ) ) return false;
            values.push_back( value );
            if ( sep == string::npos ) break;
            pos = sep + 1;
        }
        return true;
    }
}
