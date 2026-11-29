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
//   syncProbeFile(a=random scratch path) fixed diagnostic: read and replace a bounded sentinel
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
//   agentApplySnapshot(a=candidate scratch path, b=base scratch path, value=base rev):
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
#include "live_api_table.inc"
#include "custom_scripts.inc"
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
#ifdef WEBVSP_SCRIPT_GUARD_TEST
#include <condition_variable>
#endif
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

namespace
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

//==== Shared state (browser main thread <-> engine thread) ====//

struct Job
{
    int id;
    string op, a, b;
    double value;
    bool guarded;
    string expected_epoch;
};

std::mutex g_Mutex;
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

//==== Model ====//

#ifdef WEBVSP_SCRIPT_GUARD_TEST
// One-shot, serializer-local fault; never enabled in production builds.
string g_SerializerFault;
void SerializerFault( const string &point )
{
    if ( g_SerializerFault == point )
    {
        g_SerializerFault.clear();
        vsp::ErrorMgrSingleton::getInstance().AddError( vsp::VSP_INVALID_PTR, "Injected serializer error: " + point );
    }
}
#else
void SerializerFault( const string & ) {}
#endif

// RunImpl clears the old stack at request entry. NoError only clears the flag,
// not the accumulated stack, so examine it after all serializer API calls.
// Concurrent/reentrant stack users and errors APIs never report are not covered.
void SerializerErrors( string *err )
{
    bool had_errors = vsp::ErrorMgrSingleton::getInstance().GetNumTotalErrors() != 0;
    string message = TakeErrors();
    if ( err ) *err = had_errors && message.empty() ? "OpenVSP serializer API error (no message)" : message;
}

string ModelJson( string *err = nullptr )
{
    string geoms = "[";
    vector< string > ids = vsp::FindGeoms();
    SerializerFault( "model:early" );
    for ( size_t i = 0; i < ids.size(); i++ )
    {
        const string &id = ids[i];
        string parent = vsp::GetGeomParent( id );
        SerializerFault( "model:middle" );
        vec3d color = vsp::GetGeomWireColor( id );
        geoms += i ? "," : "";
        geoms += "{\"id\":" + Quote( id ) +
                 ",\"name\":" + Quote( vsp::GetGeomName( id ) ) +
                 ",\"type\":" + Quote( vsp::GetGeomTypeName( id ) ) +
                 ",\"parent\":" + ( parent.empty() || parent == "NONE" ? string( "null" ) : Quote( parent ) ) +
                 ",\"children\":" + StrArray( vsp::GetGeomChildren( id ) ) +
                 ",\"shown\":" + ( vsp::GetSetFlag( id, vsp::SET_SHOWN ) ? "true" : "false" ) +
                 ",\"drawType\":" + std::to_string( vsp::GetGeomDrawType( id ) ) +
                 ",\"color\":[" + Num( color.x() / 255.0 ) + "," + Num( color.y() / 255.0 ) + "," +
                 Num( color.z() / 255.0 ) + "]" +
                 ",\"numXSecSurfs\":" + std::to_string( vsp::GetNumXSecSurfs( id ) ) + "}";
    }
    geoms += "]";
    string file = vsp::GetVSPFileName();
    string out = "{\"geoms\":" + geoms +
                 ",\"active\":" + StrArray( vsp::GetActiveGeoms() ) +
                 ",\"vehicleId\":" + Quote( vsp::GetVehicleID() ) +
                 ",\"fileName\":" + Quote( file ) +
                 ",\"version\":" + Quote( vsp::GetVSPVersion() ) + "}";
    SerializerFault( "model:late" );
    SerializerErrors( err );
    return out;
}

// Geoms drawn from triangles rather than surfaces (GetMeshGeomTriPnts): imported/CompGeom
// meshes, and NGon meshes such as VSPAERO's geometry.
bool IsTriMesh( const string &type )
{
    return type == "Mesh" || type == "NGonMesh";
}

void Grow( double lo[3], double hi[3], double x, double y, double z )
{
    const double p[3] = { x, y, z };
    for ( int k = 0; k < 3; k++ )
    {
        lo[k] = std::min( lo[k], p[k] );
        hi[k] = std::max( hi[k], p[k] );
    }
}

// The shown geoms' bounding box, or every geom's (hidden ones too) when all is set.
string BBoxJson( bool all = false, string *err = nullptr )
{
    double lo[3] = { INFINITY, INFINITY, INFINITY }, hi[3] = { -INFINITY, -INFINITY, -INFINITY };
    bool any = false;
    vector< string > ids = vsp::FindGeoms();
    SerializerFault( "bbox:early" );
    for ( const string &id : ids )
    {
        if ( !all && !vsp::GetSetFlag( id, vsp::SET_SHOWN ) )
        {
            continue;
        }
        int nsurf = vsp::GetTotalNumSurfs( id );
        SerializerFault( "bbox:middle" );
        for ( int s = 0; s < nsurf; s++ )
        {
            vec3d a = vsp::GetGeomBBoxMin( id, s, true ), b = vsp::GetGeomBBoxMax( id, s, true );
            Grow( lo, hi, a.x(), a.y(), a.z() );
            Grow( lo, hi, b.x(), b.y(), b.z() );
            any = true;
        }
        if ( nsurf == 0 && IsTriMesh( vsp::GetGeomTypeName( id ) ) )
        {
            vector< double > p = vsp::GetMeshGeomTriPnts( id );
            for ( size_t i = 0; i + 2 < p.size(); i += 3 )
            {
                Grow( lo, hi, p[i], p[i + 1], p[i + 2] );
                any = true;
            }
        }
    }
    SerializerFault( "bbox:late" );
    SerializerErrors( err );
    if ( !any )
    {
        return "null";
    }
    return "{\"min\":[" + Num( lo[0] ) + "," + Num( lo[1] ) + "," + Num( lo[2] ) + "],\"max\":[" +
           Num( hi[0] ) + "," + Num( hi[1] ) + "," + Num( hi[2] ) + "]}";
}

//==== Meshes: the GUI's own u/w tessellation, as a binary payload ====//

struct Surface
{
    uint32_t nu = 0, nw = 0; // nw = 0: triangle list of nu vertices
    vector< float > pos, nrm;
    vector< uint32_t > idx;
};

bool GridSurface( const string &id, int surf, Surface &out )
{
    vector< double > u, w;
    vsp::GetUWTess01( id, surf, u, w );
    if ( u.size() < 2 || w.size() < 2 )
    {
        return false;
    }
    vector< double > us, ws;
    us.reserve( u.size() * w.size() );
    ws.reserve( u.size() * w.size() );
    for ( double uu : u )
    {
        for ( double ww : w )
        {
            us.push_back( uu );
            ws.push_back( ww );
        }
    }
    vector< vec3d > p = vsp::CompVecPnt01( id, surf, us, ws );
    vector< vec3d > n = vsp::CompVecNorm01( id, surf, us, ws );
    out.nu = ( uint32_t ) u.size();
    out.nw = ( uint32_t ) w.size();
    for ( size_t k = 0; k < p.size(); k++ )
    {
        out.pos.insert( out.pos.end(), { ( float ) p[k].x(), ( float ) p[k].y(), ( float ) p[k].z() } );
        out.nrm.insert( out.nrm.end(), { ( float ) n[k].x(), ( float ) n[k].y(), ( float ) n[k].z() } );
    }
    // Two triangles per grid cell; winding made to agree with the normals overall
    // (symmetric copies are mirrored).
    double agree = 0;
    for ( uint32_t i = 0; i + 1 < out.nu; i++ )
    {
        for ( uint32_t j = 0; j + 1 < out.nw; j++ )
        {
            uint32_t a = i * out.nw + j, b = a + out.nw, c = b + 1, d = a + 1;
            out.idx.insert( out.idx.end(), { a, b, c, a, c, d } );
            vec3d fn = cross( p[b] - p[a], p[c] - p[a] );
            agree += dot( fn, n[a] + n[b] + n[c] );
        }
    }
    if ( agree < 0 )
    {
        for ( size_t t = 0; t + 2 < out.idx.size(); t += 3 )
        {
            std::swap( out.idx[t + 1], out.idx[t + 2] );
        }
    }
    return true;
}

bool TriangleSurface( const string &id, Surface &out )
{
    vector< double > p = vsp::GetMeshGeomTriPnts( id );
    if ( p.size() < 9 )
    {
        return false;
    }
    size_t nv = p.size() / 3;
    out.nu = ( uint32_t ) nv;
    out.nw = 0;
    out.pos.assign( p.begin(), p.end() );
    out.nrm.resize( p.size() );
    out.idx.resize( nv );
    for ( size_t t = 0; t + 2 < nv; t += 3 )
    {
        vec3d a( p[3 * t], p[3 * t + 1], p[3 * t + 2] );
        vec3d b( p[3 * t + 3], p[3 * t + 4], p[3 * t + 5] );
        vec3d c( p[3 * t + 6], p[3 * t + 7], p[3 * t + 8] );
        vec3d fn = cross( b - a, c - a );
        double len = fn.mag();
        if ( len > 0 )
        {
            fn = fn / len;
        }
        for ( size_t v = 0; v < 3; v++ )
        {
            out.nrm[3 * ( t + v )] = ( float ) fn.x();
            out.nrm[3 * ( t + v ) + 1] = ( float ) fn.y();
            out.nrm[3 * ( t + v ) + 2] = ( float ) fn.z();
        }
    }
    for ( size_t i = 0; i < nv; i++ )
    {
        out.idx[i] = ( uint32_t ) i;
    }
    return true;
}

// The desktop solver prints through MessageMgr into the VSPAERO screen. Python
// cannot see that screen, so keep a bounded tail of the same lines.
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

SolverLog &GetSolverLog()
{
    static SolverLog log;
    return log;
}

// How the desktop draws a surface beyond its triangles: a colour of its own (Mesh / NGon Mesh
// tags), and the polygon edges to draw instead of the triangles' (NGon Mesh faces).
struct Part
{
    bool colored = false;
    float rgb[3] = { 0, 0, 0 };
    vector< float > edges;
};

// The geom's own wire/shade draw objects are named "<geom id>_<index>".
bool IsWireShadeObj( const string &geom_id, const string &obj_id )
{
    if ( obj_id.size() <= geom_id.size() + 1 || obj_id.compare( 0, geom_id.size(), geom_id ) != 0 ||
         obj_id[geom_id.size()] != '_' )
    {
        return false;
    }
    for ( size_t i = geom_id.size() + 1; i < obj_id.size(); i++ )
    {
        if ( !isdigit( ( unsigned char ) obj_id[i] ) )
        {
            return false;
        }
    }
    return true;
}

// A Mesh or NGon Mesh geom as the desktop draws it, from its own draw objects: one triangle
// list per tag (component), coloured round the colour wheel when the desktop colours them
// (always for NGon meshes; for Mesh geoms when they're drawn by tag), with each tag's polygon
// edges (NGon meshes draw their faces' edges, not the triangles').
bool TagSurfaces( const string &id, vector< Surface > &surfs, vector< Part > &parts )
{
    Vehicle *veh = VehicleMgr.GetVehicle();
    Geom *g = veh ? veh->FindGeom( id ) : nullptr;
    if ( !g )
    {
        return false;
    }
    bool colored = dynamic_cast< NGonMeshGeom* >( g ) != nullptr;
    if ( MeshGeom *mg = dynamic_cast< MeshGeom* >( g ) )
    {
        colored = mg->m_DrawType() == MeshGeom::DRAW_TAGS && g->m_GuiDraw.GetDispSubSurfFlag();
    }
    vector< DrawObj* > objs;
    g->LoadDrawObjs( objs );
    // An NGon mesh lists every tag's edges, then every tag's faces, in the same tag order.
    vector< DrawObj* > faces, lines;
    for ( DrawObj *d : objs )
    {
        if ( !d || !IsWireShadeObj( id, d->m_GeomID ) )
        {
            continue;
        }
        if ( d->m_Type == DrawObj::VSP_LINES )
        {
            lines.push_back( d );
        }
        else if ( d->m_Type == DrawObj::VSP_WIRE_TRIS || d->m_Type == DrawObj::VSP_HIDDEN_TRIS ||
                  d->m_Type == DrawObj::VSP_SHADED_TRIS )
        {
            faces.push_back( d );
        }
    }
    for ( size_t k = 0; k < faces.size(); k++ )
    {
        const DrawObj *d = faces[k];
        size_t nv = d->m_PntVec.size() / 3 * 3;
        if ( nv < 3 )
        {
            continue;
        }
        bool normals = d->m_NormVec.size() == d->m_PntVec.size();
        Surface sf;
        sf.nu = ( uint32_t ) nv;
        sf.nw = 0;
        for ( size_t v = 0; v < nv; v++ )
        {
            const vec3d &p = d->m_PntVec[v];
            vec3d n;
            if ( normals )
            {
                n = d->m_NormVec[v];
            }
            else
            {
                size_t t = v / 3 * 3;
                n = cross( d->m_PntVec[t + 1] - d->m_PntVec[t], d->m_PntVec[t + 2] - d->m_PntVec[t] );
                n.normalize();
            }
            sf.pos.insert( sf.pos.end(), { ( float ) p.x(), ( float ) p.y(), ( float ) p.z() } );
            sf.nrm.insert( sf.nrm.end(), { ( float ) n.x(), ( float ) n.y(), ( float ) n.z() } );
            sf.idx.push_back( ( uint32_t ) v );
        }
        Part part;
        part.colored = colored;
        for ( int c = 0; c < 3; c++ )
        {
            part.rgb[c] = ( float ) d->m_LineColor.v[c];
        }
        if ( k < lines.size() )
        {
            for ( const vec3d &p : lines[k]->m_PntVec )
            {
                part.edges.insert( part.edges.end(), { ( float ) p.x(), ( float ) p.y(), ( float ) p.z() } );
            }
        }
        surfs.push_back( std::move( sf ) );
        parts.push_back( std::move( part ) );
    }
    return !surfs.empty();
}

void Put32( vector< uint8_t > &b, uint32_t v )
{
    uint8_t bytes[4];
    memcpy( bytes, &v, 4 ); // wasm is little-endian, as the format is
    b.insert( b.end(), bytes, bytes + 4 );
}

template < class T >
void PutVec( vector< uint8_t > &b, const vector< T > &v )
{
    const uint8_t *p = reinterpret_cast< const uint8_t * >( v.data() );
    b.insert( b.end(), p, p + v.size() * sizeof( T ) );
}

vector< uint8_t > MeshBytes( const string &id )
{
    vector< Surface > surfs;
    vector< Part > parts;
    // The viewer can ask for a Geom that has just been deleted: an empty mesh, quietly.
    vector< string > geoms = vsp::FindGeoms();
    int nsurf = std::find( geoms.begin(), geoms.end(), id ) == geoms.end() ? 0 : vsp::GetTotalNumSurfs( id );
    // Per surface: 1 for a disk (a propeller in disk mode), drawn see-through when shaded.
    vector< uint32_t > flags;
    // Per OpenVSP surface: its index among the surfaces written (-1: none).
    vector< int32_t > drawn( nsurf, -1 );
    Vehicle *veh = VehicleMgr.GetVehicle();
    Geom *geom = veh && nsurf > 0 ? veh->FindGeom( id ) : nullptr;
    for ( int s = 0; s < nsurf; s++ )
    {
        Surface sf;
        if ( GridSurface( id, s, sf ) )
        {
            drawn[s] = ( int32_t ) surfs.size();
            surfs.push_back( std::move( sf ) );
            const VspSurf *vs = geom ? geom->GetSurfPtr( s ) : nullptr;
            flags.push_back( vs && vs->GetSurfType() == vsp::DISK_SURF ? 1u : 0u );
        }
    }
    if ( surfs.empty() && nsurf == 0 && std::find( geoms.begin(), geoms.end(), id ) != geoms.end() &&
         IsTriMesh( vsp::GetGeomTypeName( id ) ) && !TagSurfaces( id, surfs, parts ) )
    {
        Surface sf;
        if ( TriangleSurface( id, sf ) )
        {
            surfs.push_back( std::move( sf ) );
        }
    }
    TakeErrors();

    vector< uint8_t > b = { 'V', 'S', 'P', 'M' };
    Put32( b, ( uint32_t ) surfs.size() );
    for ( const Surface &sf : surfs )
    {
        Put32( b, sf.nu );
        Put32( b, sf.nw );
        Put32( b, ( uint32_t ) sf.idx.size() );
        PutVec( b, sf.pos );
        PutVec( b, sf.nrm );
        PutVec( b, sf.idx );
    }
    // Then the outline (feature lines), as segments: count of points, then x,y,z floats.
    vector< float > feat;
    if ( nsurf > 0 )
    {
        for ( const vec3d &p : vsp::MirrorFeatureLines( id ) )
        {
            feat.insert( feat.end(), { ( float ) p.x(), ( float ) p.y(), ( float ) p.z() } );
        }
        TakeErrors();
    }
    Put32( b, ( uint32_t ) ( feat.size() / 3 ) );
    PutVec( b, feat );
    // Then, for Mesh / NGon Mesh tags, each surface's colour and polygon edges.
    Put32( b, ( uint32_t ) parts.size() );
    for ( const Part &p : parts )
    {
        vector< float > rgb = { p.colored ? p.rgb[0] : -1.0f, p.rgb[1], p.rgb[2] };
        PutVec( b, rgb );
        Put32( b, ( uint32_t ) ( p.edges.size() / 3 ) );
        PutVec( b, p.edges );
    }
    // Then a flag per surface (bit 0: a disk); 0 or the number of surfaces.
    flags.resize( flags.empty() ? 0 : surfs.size(), 0 );
    Put32( b, ( uint32_t ) flags.size() );
    PutVec( b, flags );
    // Then the symmetric copies, per OpenVSP surface (0 entries, or one per surface): the
    // surface it was written as (-1: none), the surface it is a copy of (itself for an
    // original), how many outline points it gave (in order; all 0 if the outline can't be split
    // by surface), and its transform (main surface to world, column-major). A move previewed on
    // the original is mirrored onto each copy with copy * original^-1.
    vector< Matrix4d > trans = geom ? geom->GetTransMatVec() : vector< Matrix4d >();
    if ( geom && ( int ) trans.size() == nsurf )
    {
        vector< uint32_t > outline( nsurf, 0 );
        const vector< SimpleFeatureTess > &ft = geom->GetFeatureTessVec();
        if ( ( int ) ft.size() == nsurf )
        {
            size_t total = 0;
            for ( int s = 0; s < nsurf; s++ )
            {
                for ( const vector< vec3d > &line : ft[s].m_ptline )
                {
                    outline[s] += line.size() > 1 ? 2 * ( uint32_t ) ( line.size() - 1 ) : 0;
                }
                total += outline[s];
            }
            if ( total != feat.size() / 3 )
            {
                std::fill( outline.begin(), outline.end(), 0 );
            }
        }
        Put32( b, ( uint32_t ) nsurf );
        for ( int s = 0; s < nsurf; s++ )
        {
            vector< int > copies;
            geom->GetSymmIndexs( geom->GetMainSurfID( s ), copies );
            int original = copies.empty() ? s : copies[0];
            Put32( b, ( uint32_t ) drawn[s] );
            Put32( b, ( uint32_t ) original );
            Put32( b, outline[s] );
            double m[16];
            trans[s].getMat( m );
            vector< float > mf( m, m + 16 );
            PutVec( b, mf );
        }
    }
    else
    {
        Put32( b, 0 );
    }
    return b;
}

//==== Change detection: which geoms changed, from parm fingerprints ====//

int g_Rev = 0;
bool g_Dirty = false;
string g_TreeSig;
std::unordered_map< string, size_t > g_Fingerprints;

// What the Geom Browser shows: changes here re-send the tree.
string TreeSignature()
{
    string sig;
    for ( const string &g : vsp::FindGeoms() )
    {
        sig += g + '\x1f' + vsp::GetGeomName( g ) + '\x1f' + vsp::GetGeomParent( g ) + '\x1f' +
               ( vsp::GetSetFlag( g, vsp::SET_SHOWN ) ? "1" : "0" ) + std::to_string( vsp::GetGeomDrawType( g ) ) + '\x1e';
    }
    for ( const string &g : vsp::GetActiveGeoms() )
    {
        sig += g + ',';
    }
    return sig + vsp::GetVSPFileName();
}

// Everything that shapes a Geom's surfaces: its Parms, its XSecs' Parms, and its parent's.
size_t Fingerprint( const string &gid, std::unordered_map< string, size_t > &cache )
{
    auto hit = cache.find( gid );
    if ( hit != cache.end() )
    {
        return hit->second;
    }
    std::hash< string > hs;
    std::hash< double > hd;
    size_t h = hs( gid );
    auto mix = [&h]( size_t v ) { h ^= v + 0x9e3779b97f4a7c15ULL + ( h << 6 ) + ( h >> 2 ); };
    for ( const string &pid : vsp::GetGeomParmIDs( gid ) )
    {
        mix( hs( pid ) );
        mix( hd( vsp::GetParmVal( pid ) ) );
    }
    for ( const string &surf : vsp::GetXSecSurfIDVec( gid ) )
    {
        mix( hs( surf ) );
        for ( int xi = 0; xi < vsp::GetNumXSec( surf ); xi++ )
        {
            string xs = vsp::GetXSec( surf, xi );
            mix( hs( xs ) );
            for ( const string &pid : vsp::GetXSecParmIDs( xs ) )
            {
                mix( hs( pid ) );
                mix( hd( vsp::GetParmVal( pid ) ) );
            }
        }
    }
    string parent = vsp::GetGeomParent( gid );
    if ( !parent.empty() && parent != "NONE" )
    {
        // Children move with their parent.
        mix( Fingerprint( parent, cache ) );
    }
    cache[gid] = h;
    return h;
}

void RefreshFingerprints( vector< string > &changed, vector< string > &removed )
{
    std::unordered_map< string, size_t > cache;
    vector< string > current = vsp::FindGeoms();
    for ( const string &g : current )
    {
        size_t fp = Fingerprint( g, cache );
        auto it = g_Fingerprints.find( g );
        if ( it == g_Fingerprints.end() || it->second != fp )
        {
            changed.push_back( g );
        }
    }
    for ( const auto &kv : g_Fingerprints )
    {
        if ( !cache.count( kv.first ) )
        {
            removed.push_back( kv.first );
        }
    }
    g_Fingerprints.clear();
    for ( const string &g : current )
    {
        g_Fingerprints[g] = cache[g];
    }
    TakeErrors();
}

const char *NO_UNDO = "{\"canUndo\":false,\"canRedo\":false,\"undoLabel\":null,\"redoLabel\":null}";

void EmitModelChanged( bool tree, const vector< string > &changed, const vector< string > &removed, const string &label )
{
    g_Rev++;
    Emit( "{\"type\":\"model_changed\",\"rev\":" + std::to_string( g_Rev ) +
          ",\"tree\":" + ( tree || !removed.empty() ? "true" : "false" ) +
          ",\"changed\":" + StrArray( changed ) + ",\"removed\":" + StrArray( removed ) +
          ",\"label\":" + ( label.empty() ? string( "null" ) : Quote( label ) ) +
          ",\"undo\":" + NO_UNDO + "}" );
}

#ifdef WEBVSP_SCRIPT_GUARD_TEST
void InjectGuardedWriteScript( const char *phase );
void TestWriteBarrier( int phase );
#endif

// Every ~150 ms, and right after each edit: report what the GUI or a request changed.
void Watch( const string &label = "", bool force = false )
{
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectGuardedWriteScript( "post" );
    TestWriteBarrier( 1 ); // guarded Watch entry, after optional post injection
#endif
    bool updated = vsp::GetAndResetUpdateCount() > 0;
    string sig = TreeSignature();
    bool tree_changed = sig != g_TreeSig;
    if ( !updated && !tree_changed && !force )
    {
        return;
    }
    g_TreeSig = sig;
    vector< string > changed, removed;
    RefreshFingerprints( changed, removed );
    if ( !changed.empty() || !removed.empty() )
    {
        g_Dirty = true;
    }
    if ( !changed.empty() || !removed.empty() || tree_changed || force )
    {
        // A change made through the API -- the Python console included -- has to
        // ask the screens to re-lay out the way a screen's own edit does, or the
        // Geom Browser keeps its old rows until the next GUI interaction. The
        // message only marks the screens for the next timer tick (1/30 s), which
        // MirrorPump already runs.
        if ( Vehicle *veh = VehicleMgr.GetVehicle() )
        {
            veh->UpdateGUI();
        }
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectGuardedWriteScript( "watch" );
#endif
        EmitModelChanged( tree_changed, changed, removed, label );
    }
}

//==== Requests ====//

// Only results are staged: watcher events must remain observable as they happen.
struct GuardedWriteState
{
    ScriptMgrSingleton::ExecuteScriptGuard guard;
    bool started = false;
    string result;
    GuardedWriteState() : guard( ScriptMgrSingleton::getInstance() ) {}
};
thread_local GuardedWriteState *g_GuardedWrite = nullptr;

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

void Result( int id, const string &error, const string &value_json, bool binary = false )
{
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

// The fixed results diagnostic owns a short-lived ResultsMgr object on the engine
// thread.  The token is deliberately opaque: the native ResultsMgr ID never crosses
// the bridge, and only the fixed fields below can be queried.  The expiry is also the
// cleanup path when a Pyodide worker dies without running Python finally blocks.
struct SyncResultsFixtureState
{
    string token;
    string result_id;
    uint64_t serial = 0;
    std::chrono::steady_clock::time_point expires;
};
SyncResultsFixtureState g_SyncResultsFixture;

void ClearSyncResultsFixture()
{
    if ( !g_SyncResultsFixture.result_id.empty() )
        ResultsMgrSingleton::getInstance().DeleteResult( g_SyncResultsFixture.result_id );
    g_SyncResultsFixture.token.clear();
    g_SyncResultsFixture.result_id.clear();
    g_SyncResultsFixture.expires = std::chrono::steady_clock::time_point();
}

void ExpireSyncResultsFixture()
{
    if ( !g_SyncResultsFixture.token.empty() && std::chrono::steady_clock::now() >= g_SyncResultsFixture.expires )
        ClearSyncResultsFixture();
}

string IntArrayJson( const vector< int > &values )
{
    string out = "[";
    if ( values.size() > 64 ) return string();
    for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + std::to_string( values[i] );
    return out + "]";
}

string DoubleArrayJson( const vector< double > &values )
{
    string out = "[";
    if ( values.size() > 64 ) return string();
    for ( size_t i = 0; i < values.size(); ++i )
    {
        if ( !std::isfinite( values[i] ) ) return string();
        out += ( i ? "," : "" ) + Num( values[i] );
    }
    return out + "]";
}

string DoubleMatrixJson( const vector< vector< double > > &values )
{
    if ( values.size() > 16 ) return string();
    string out = "[";
    for ( size_t r = 0; r < values.size(); ++r )
    {
        if ( values[r].size() > 16 ) return string();
        string row = DoubleArrayJson( values[r] );
        if ( row.empty() ) return string();
        out += ( r ? "," : "" ) + row;
    }
    return out + "]";
}

string Vec3dArrayJson( const vector< vec3d > &values )
{
    if ( values.size() > 64 ) return string();
    string out = "[";
    for ( size_t i = 0; i < values.size(); ++i )
    {
        if ( !std::isfinite( values[i].x() ) || !std::isfinite( values[i].y() ) || !std::isfinite( values[i].z() ) ) return string();
        out += ( i ? "," : "" ) + string( "[" ) + Num( values[i].x() ) + "," + Num( values[i].y() ) + "," + Num( values[i].z() ) + "]";
    }
    return out + "]";
}

bool SyncFixtureField( const string &name )
{
    return name == "Int_Value" || name == "String_Value" || name == "Double_Value" ||
           name == "Double_Matrix" || name == "Vec3d_Value";
}

bool SyncFixtureToken( const string &token, string &result_id )
{
    ExpireSyncResultsFixture();
    if ( token.empty() || token != g_SyncResultsFixture.token ) return false;
    result_id = g_SyncResultsFixture.result_id;
    return !result_id.empty();
}

vector< string > SplitFixtureCommand( const string &command )
{
    vector< string > parts;
    size_t start = 0;
    while ( start <= command.size() )
    {
        size_t end = command.find( ':', start );
        parts.push_back( command.substr( start, end == string::npos ? string::npos : end - start ) );
        if ( end == string::npos ) break;
        start = end + 1;
    }
    return parts;
}

bool SyncFixtureData( const string &token, string &result_id, string &err )
{
    if ( !SyncFixtureToken( token, result_id ) )
    {
        err = "Results fixture is missing or expired";
        return false;
    }
    if ( !ResultsMgrSingleton::getInstance().ValidResultsID( result_id ) )
    {
        err = "Results fixture was deleted";
        ClearSyncResultsFixture();
        return false;
    }
    return true;
}

bool SyncFixtureFieldName( const string &name )
{
    return SyncFixtureField( name ) && name.size() <= 64;
}

bool SyncFixtureError( string &err )
{
    err = TakeErrors();
    return !err.empty();
}

string SyncFixtureStringArray( const vector< string > &values )
{
    if ( values.size() > 8 ) return string();
    for ( const string &value : values ) if ( value.size() > 64 ) return string();
    return StrArray( values );
}

// Live result reads have no fixture-sized limits; the transport caps the whole
// response instead. They still fail closed on absurd sizes and non-finite values.
constexpr size_t LIVE_MAX_VALUES = 400000;
constexpr size_t LIVE_MAX_CHARS = 6 * 1024 * 1024;

string LiveStringArray( const vector< string > &values )
{
    return StrArray( values );
}

bool LiveTooLarge( size_t n, string &err )
{
    if ( n > LIVE_MAX_VALUES ) { err = "Result field too large for the synchronous transport"; return true; }
    return false;
}

string LiveIntArray( const vector< int > &values )
{
    string out = "[";
    for ( size_t i = 0; i < values.size(); ++i )
    {
        out += ( i ? "," : "" ) + std::to_string( values[i] );
        if ( out.size() > LIVE_MAX_CHARS ) return string();
    }
    return out + "]";
}

string LiveDoubleArray( const vector< double > &values )
{
    string out = "[";
    for ( size_t i = 0; i < values.size(); ++i )
    {
        if ( !std::isfinite( values[i] ) ) return string();
        out += ( i ? "," : "" ) + Num( values[i] );
        if ( out.size() > LIVE_MAX_CHARS ) return string();
    }
    return out + "]";
}

string LiveDoubleMatrix( const vector< vector< double > > &values, size_t &count )
{
    string out = "[";
    count = 0;
    for ( size_t r = 0; r < values.size(); ++r )
    {
        count += values[r].size();
        if ( count > LIVE_MAX_VALUES ) return string();
        const string row = LiveDoubleArray( values[r] );
        if ( row.empty() && !values[r].empty() ) return string();
        out += ( r ? "," : "" ) + row;
    }
    return out + "]";
}

string LiveVec3dArray( const vector< vec3d > &values )
{
    string out = "[";
    for ( size_t i = 0; i < values.size(); ++i )
    {
        if ( !std::isfinite( values[i].x() ) || !std::isfinite( values[i].y() ) || !std::isfinite( values[i].z() ) ) return string();
        out += ( i ? "," : "" ) + string( "[" ) + Num( values[i].x() ) + "," + Num( values[i].y() ) + "," + Num( values[i].z() ) + "]";
    }
    return out + "]";
}

// Phase 3 result-tree snapshot. This is a JSON control-plane optimization:
// one engine request walks the ResultsMgr graph and returns all metadata and
// fields reachable from a root. Non-finite doubles are represented as null;
// Phase 4 replaces this payload with a binary protocol that preserves them.
string LiveTreeNumber( double value )
{
    return std::isfinite( value ) ? Num( value ) : "null";
}

string LiveTreeValue( const NameValData *data )
{
    if ( !data ) return "null";
    switch ( data->GetType() )
    {
    case vsp::INT_DATA: return IntArrayJson( data->GetIntData() );
    case vsp::DOUBLE_DATA:
    {
        string out = "[";
        const auto &values = data->GetDoubleData();
        for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + LiveTreeNumber( values[i] );
        return out + "]";
    }
    case vsp::STRING_DATA: return StrArray( data->GetStringData() );
    case vsp::VEC3D_DATA:
    {
        string out = "[";
        const auto &values = data->GetVec3dData();
        for ( size_t i = 0; i < values.size(); ++i )
        {
            out += ( i ? "," : "" ) + string( "[" ) + LiveTreeNumber( values[i].x() ) + "," +
                   LiveTreeNumber( values[i].y() ) + "," + LiveTreeNumber( values[i].z() ) + "]";
        }
        return out + "]";
    }
    case vsp::INT_MATRIX_DATA:
    {
        string out = "[";
        const auto &rows = data->GetIntMatData();
        for ( size_t r = 0; r < rows.size(); ++r ) out += ( r ? "," : "" ) + IntArrayJson( rows[r] );
        return out + "]";
    }
    case vsp::DOUBLE_MATRIX_DATA:
    {
        string out = "[";
        const auto &rows = data->GetDoubleMatData();
        for ( size_t r = 0; r < rows.size(); ++r )
        {
            out += ( r ? "," : "" ) + string( "[" );
            for ( size_t c = 0; c < rows[r].size(); ++c ) out += ( c ? "," : "" ) + LiveTreeNumber( rows[r][c] );
            out += "]";
        }
        return out + "]";
    }
    default: return "null";
    }
}

// VRO1 is one bounded Results object, index zero only; strings are never IDs.
// Every length is checked before copying, including metadata and empty rows.
vector< uint8_t > LiveBinaryObject( Results *result )
{
    constexpr size_t MAX_BYTES = 512 * 1024, MAX_ITEMS = 32768, MAX_FIELDS = 1024;
    vector< uint8_t > out = { 'V', 'R', 'O', '1' };
    size_t items = 0;
    auto room = [&]( size_t n ) { return n <= MAX_BYTES - out.size(); };
    auto put32 = [&]( size_t n ) { if ( n > UINT32_MAX || !room( 4 ) ) return false; Put32( out, n ); return true; };
    auto text = [&]( const string &s ) {
        if ( s.size() > MAX_BYTES - 4 || !room( 4 + s.size() ) ) return false;
        Put32( out, s.size() ); out.insert( out.end(), s.begin(), s.end() ); return true;
    };
    auto count = [&]( size_t n ) { if ( n > MAX_ITEMS - items ) return false; items += n; return true; };
    auto numeric = [&]( const auto &v ) {
        if ( !count( v.size() ) || v.size() > ( MAX_BYTES - 4 ) / sizeof( v[0] ) ||
             !room( 4 + v.size() * sizeof( v[0] ) ) ) return false;
        Put32( out, v.size() );
        if ( !v.empty() ) { const auto *p = reinterpret_cast< const uint8_t * >( v.data() ); out.insert( out.end(), p, p + v.size() * sizeof( v[0] ) ); }
        return true;
    };
    const auto names = result->GetAllDataNames();
    if ( names.size() > MAX_FIELDS || !text( result->GetName() ) || !put32( names.size() ) ) return {};
    for ( const auto &name : names )
    {
        const NameValData *d = result->FindPtr( name, 0 );
        if ( !d || !text( name ) || !put32( d->GetType() ) ) return {};
        switch ( d->GetType() )
        {
        case vsp::INT_DATA: if ( !numeric( d->GetIntData() ) ) return {}; break;
        case vsp::DOUBLE_DATA: if ( !numeric( d->GetDoubleData() ) ) return {}; break;
        case vsp::STRING_DATA:
        {
            const auto &v = d->GetStringData();
            if ( !count( v.size() ) || !put32( v.size() ) ) return {};
            for ( const auto &s : v ) if ( !text( s ) ) return {};
            break;
        }
        case vsp::DOUBLE_MATRIX_DATA:
        {
            const auto &v = d->GetDoubleMatData();
            if ( !count( v.size() ) || !put32( v.size() ) ) return {};
            for ( const auto &row : v ) if ( !numeric( row ) ) return {};
            break;
        }
        case vsp::VEC3D_DATA:
        {
            const auto &v = d->GetVec3dData();
            if ( !count( v.size() ) || v.size() > ( MAX_BYTES - 4 ) / 24 || !room( 4 + 24 * v.size() ) ) return {};
            Put32( out, v.size() );
            for ( const auto &p : v ) { const double xyz[] = { p.x(), p.y(), p.z() }; const auto *b = reinterpret_cast< const uint8_t * >( xyz ); out.insert( out.end(), b, b + sizeof( xyz ) ); }
            break;
        }
        default: return {};
        }
    }
    return out;
}

// VRB2: type, row count, row index, row length, offset, count, then
// at most 4096 native little-endian values (or UTF-8 bytes for strings).
// Empty matrices and string vectors use row == rows.
// Reading directly from NameValData avoids an unbounded intermediate copy.
vector< uint8_t > LiveBinaryField( const NameValData *data, size_t row, size_t offset )
{
    if ( !data ) return {};
    const int type = data->GetType();
    size_t rows = 0, length = 0;
    if ( type == vsp::INT_DATA || type == vsp::DOUBLE_DATA ) rows = 1;
    else if ( type == vsp::INT_MATRIX_DATA ) rows = data->GetIntMatData().size();
    else if ( type == vsp::DOUBLE_MATRIX_DATA ) rows = data->GetDoubleMatData().size();
    else if ( type == vsp::VEC3D_DATA ) rows = data->GetVec3dData().size();
    else if ( type == vsp::STRING_DATA ) rows = data->GetStringData().size();
    else return {};
    if ( rows > UINT32_MAX || row > rows || ( row == rows && ( rows != 0 || offset != 0 ) ) ) return {};
    if ( row < rows )
    {
        if ( type == vsp::INT_DATA ) length = data->GetIntData().size();
        else if ( type == vsp::DOUBLE_DATA ) length = data->GetDoubleData().size();
        else if ( type == vsp::INT_MATRIX_DATA ) length = data->GetIntMatData()[row].size();
        else if ( type == vsp::DOUBLE_MATRIX_DATA ) length = data->GetDoubleMatData()[row].size();
        else if ( type == vsp::STRING_DATA ) length = data->GetStringData()[row].size();
        else length = 3;
    }
    if ( length > UINT32_MAX || offset > length ) return {};
    const size_t count = std::min( size_t( 4096 ), length - offset );
    vector< uint8_t > out = { 'V', 'R', 'B', '2' };
    Put32( out, type ); Put32( out, rows ); Put32( out, row );
    Put32( out, length ); Put32( out, offset ); Put32( out, count );
    auto append = [&]( const auto &values ) {
        if ( count )
        {
            const uint8_t *p = reinterpret_cast< const uint8_t * >( values.data() + offset );
            out.insert( out.end(), p, p + count * sizeof( values[0] ) );
        }
    };
    if ( row < rows )
    {
        if ( type == vsp::INT_DATA ) append( data->GetIntData() );
        else if ( type == vsp::DOUBLE_DATA ) append( data->GetDoubleData() );
        else if ( type == vsp::INT_MATRIX_DATA ) append( data->GetIntMatData()[row] );
        else if ( type == vsp::DOUBLE_MATRIX_DATA ) append( data->GetDoubleMatData()[row] );
        else if ( type == vsp::STRING_DATA )
        {
            const string &value = data->GetStringData()[row];
            const size_t bytes = std::min( size_t( 4096 ), value.size() - offset );
            out.insert( out.end(), value.begin() + offset, value.begin() + offset + bytes );
        }
        else { const auto &p = data->GetVec3dData()[row]; const vector< double > xyz = { p.x(), p.y(), p.z() }; append( xyz ); }
    }
    return out;
}

void LiveTreeAppend( const string &id, std::set< string > &seen, string &out )
{
    if ( id.empty() || seen.count( id ) ) return;
    Results *result = ResultsMgrSingleton::getInstance().FindResultsPtr( id );
    if ( !result ) return;
    seen.insert( id );
    out += ( seen.size() == 1 ? "" : "," ) + string( "{\"id\":" ) + Quote( id ) +
           ",\"name\":" + Quote( result->GetName() ) + ",\"fields\":[";
    bool first = true;
    vector< string > children;
    for ( const string &name : result->GetAllDataNames() )
    {
        const int count = result->GetNumData( name );
        for ( int index = 0; index < count; ++index )
        {
            NameValData *data = result->FindPtr( name, index );
            if ( !data ) continue;
            if ( !first ) out += ",";
            first = false;
            out += "{\"name\":" + Quote( name ) + ",\"type\":" + std::to_string( data->GetType() ) +
                   ",\"index\":" + std::to_string( index ) + ",\"value\":" + LiveTreeValue( data ) + "}";
            if ( data->GetType() == vsp::STRING_DATA )
                for ( const string &child : data->GetStringData() ) if ( ResultsMgrSingleton::getInstance().FindResultsPtr( child ) ) children.push_back( child );
        }
    }
    out += "]}";
    for ( const string &child : children ) LiveTreeAppend( child, seen, out );
}

vector< string > SplitCsv( const string &s )
{
    vector< string > out;
    std::stringstream ss( s );
    string item;
    while ( std::getline( ss, item, ',' ) )
    {
        if ( !item.empty() )
        {
            out.push_back( item );
        }
    }
    return out;
}

enum class MissingParmOwner { None, Geom, XSec };

#ifdef WEBVSP_SCRIPT_GUARD_TEST
// One-shot fault at the API boundary, only for guarded parameter reads.
string g_ParmReadFault;
string g_ParmReadFaultMessage;
// Arms belong to exactly one guarded write, including early-return paths.
string g_WriteErrorArmed, g_WriteErrorMode, g_WriteErrorActive, g_WriteErrorActiveMode;
void InjectWriteError( const char *point )
{
    if ( !g_GuardedWrite || g_WriteErrorActive != point ) return;
    g_WriteErrorActive.clear();
    auto &mgr = vsp::ErrorMgrSingleton::getInstance();
    if ( g_WriteErrorActiveMode == "mixed" )
        mgr.AddError( vsp::VSP_INVALID_PTR, "Injected write error" );
    mgr.AddError( vsp::VSP_INVALID_ID, "" );
}
void InjectParmReadFault( const char *point, bool guarded )
{
    if ( guarded && g_ParmReadFault == point )
    {
        g_ParmReadFault.clear();
        vsp::ErrorMgrSingleton::getInstance().AddError( vsp::VSP_INVALID_ID, g_ParmReadFaultMessage );
    }
}
#endif

// A present error with an empty message must not look like successful enumeration.
// Preserve legacy behavior outside guarded parameter reads.
string TakeParmErrors( bool guarded )
{
    bool had_errors = guarded && vsp::ErrorMgrSingleton::getInstance().GetNumTotalErrors() != 0;
    string err = TakeErrors();
    return had_errors && err.empty() ? "OpenVSP parameter API error (no message)" : err;
}

// Strict writes must distinguish an empty error description from no error. Keep
// TakeErrors and guarded read formatting unchanged for their existing callers.
DrainedErrors TakeWriteErrors()
{
    return DrainErrors( vsp::ErrorMgrSingleton::getInstance(), "OpenVSP API error (no message)" );
}

bool TakeOwnerErrors( bool strict, bool guarded_read, string &err )
{
    if ( strict )
    {
        DrainedErrors errors = TakeWriteErrors();
        err = errors.message;
        return errors.had_errors;
    }
    err = TakeParmErrors( guarded_read );
    return !err.empty();
}

DrainedErrors TakeScopedWriteErrors( bool guarded )
{
    if ( guarded ) return TakeWriteErrors();
    DrainedErrors errors;
    errors.message = TakeErrors();
    errors.had_errors = !errors.message.empty();
    return errors;
}

// Parameter owners must be reachable from the current model, not merely registered in
// the vehicle's geom store (which also contains clipboard copies).
bool CurrentModelGeom( const string &geom, string &err, MissingParmOwner *missing = nullptr, bool strict = false )
{
    vector< string > geoms = vsp::FindGeoms();
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectParmReadFault( "FindGeoms", missing != nullptr );
    if ( strict ) InjectWriteError( "FindGeoms" );
#endif
    if ( TakeOwnerErrors( strict, missing != nullptr, err ) ) return false;
    if ( std::find( geoms.begin(), geoms.end(), geom ) == geoms.end() )
    {
        err = "Geom not found in the current model: " + geom;
        if ( missing ) *missing = MissingParmOwner::Geom;
        return false;
    }
    return true;
}

// Only guarded parameter reads expose owner absence as a structured code. Other failures,
// including failed enumeration, retain the ordinary engine-error result.
void ParmReadFailure( const Job &j, const string &err, MissingParmOwner missing )
{
    if ( j.guarded && missing != MissingParmOwner::None )
    {
        const char *code = missing == MissingParmOwner::Geom ? "GEOMETRY_NOT_FOUND" : "CROSS_SECTION_NOT_FOUND";
        PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                       ",\"ok\":false,\"error\":" + Quote( err ) + ",\"code\":" + Quote( code ) + "}" );
    }
    else Result( j.id, err, "" );
}

// Enumerate only live XSecs reachable through a geom; a globally registered XSec may be a
// clipboard or otherwise not part of the current model. Propagate errors even for empty lists.
bool GeomXSecs( const string &geom, string &json, bool &found, const string &wanted, string &err, bool guarded = false, bool strict = false )
{
    vector< string > surfaces = vsp::GetXSecSurfIDVec( geom );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectParmReadFault( "GetXSecSurfIDVec", guarded );
    if ( strict ) InjectWriteError( "GetXSecSurfIDVec" );
#endif
    if ( TakeOwnerErrors( strict, guarded, err ) ) return false;
    json = "[";
    for ( size_t s = 0; s < surfaces.size(); ++s )
    {
        int count = vsp::GetNumXSec( surfaces[s] );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectParmReadFault( "GetNumXSec", guarded );
        if ( strict ) InjectWriteError( "GetNumXSec" );
#endif
        if ( TakeOwnerErrors( strict, guarded, err ) ) return false;
        vector< string > ids;
        for ( int i = 0; i < count; ++i )
        {
            string id = vsp::GetXSec( surfaces[s], i );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
            InjectParmReadFault( "GetXSec", guarded );
            if ( strict ) InjectWriteError( "GetXSec" );
#endif
            if ( TakeOwnerErrors( strict, guarded, err ) ) return false;
            ids.push_back( id );
            if ( !wanted.empty() && id == wanted ) found = true;
        }
        json += ( s ? "," : "" ) + string( "{\"id\":" ) + Quote( surfaces[s] ) +
                ",\"xsecs\":" + StrArray( ids ) + "}";
    }
    json += "]";
    return true;
}

bool ParmIDs( bool xsec, const string &owner, vector< string > &ids, string &err, MissingParmOwner *missing = nullptr, bool strict = false )
{
    if ( xsec )
    {
        vector< string > geoms = vsp::FindGeoms();
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        InjectParmReadFault( "FindGeoms", missing != nullptr );
        if ( strict ) InjectWriteError( "FindGeoms" );
#endif
        if ( TakeOwnerErrors( strict, missing != nullptr, err ) ) return false;
        bool found = false;
        for ( const string &geom : geoms )
        {
            string unused;
            if ( !GeomXSecs( geom, unused, found, owner, err, missing != nullptr, strict ) ) return false;
            if ( found ) break;
        }
        if ( !found )
        {
            err = "XSec not found in the current model: " + owner;
            if ( missing ) *missing = MissingParmOwner::XSec;
            return false;
        }
        ids = vsp::GetXSecParmIDs( owner );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        if ( strict ) InjectWriteError( "GetXSecParmIDs" );
#endif
    }
    else
    {
        if ( !CurrentModelGeom( owner, err, missing, strict ) ) return false;
        ids = vsp::GetGeomParmIDs( owner );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
        if ( strict ) InjectWriteError( "GetGeomParmIDs" );
#endif
    }
    return !TakeOwnerErrors( strict, missing != nullptr, err );
}

string ParmMetadataJson( const string &id, double value, int type, const string &name, const string &group,
                         const string &container, double lower, double upper, bool active )
{
    return "{\"id\":" + Quote( id ) + ",\"value\":" + Num( value ) +
           ",\"type\":" + std::to_string( type ) + ",\"name\":" + Quote( name ) +
           ",\"group\":" + Quote( group ) + ",\"container\":" + Quote( container ) +
           ",\"lowerLimit\":" + Num( lower ) + ",\"upperLimit\":" + Num( upper ) +
           ",\"active\":" + ( active ? "true" : "false" ) + "}";
}

// Error stack entries persist across successful API calls, so inspect it before accepting any
// of the API's fallback values. Num renders NaN/infinity as JSON null, including for limits.
bool ParmMetadata( const string &id, string &json, string &err, bool guarded = false )
{
    double value = vsp::GetParmVal( id );
    int type = vsp::GetParmType( id );
    string name = vsp::GetParmName( id );
    string group = vsp::GetParmGroupName( id );
    string container = vsp::GetParmContainer( id );
    double lower = vsp::GetParmLowerLimit( id );
    double upper = vsp::GetParmUpperLimit( id );
    bool active = vsp::GetParmActiveFlag( id );
    if ( !( err = TakeParmErrors( guarded ) ).empty() ) return false;
    json = ParmMetadataJson( id, value, type, name, group, container, lower, upper, active );
    return true;
}

// Resolve the one top-level fuselage Length parameter in a single engine job. Geometry
// linkable lists can include nested XSec containers, so name/group alone is insufficient.
// All matches are counted; silently choosing the first would hide ambiguous data.
bool FuselageLength( const string &geom, string &json, string &err, MissingParmOwner *missing = nullptr )
{
    if ( !CurrentModelGeom( geom, err, missing ) ) return false;
    Vehicle *veh = VehicleMgr.GetVehicle();
    Geom *g = veh ? veh->FindGeom( geom ) : nullptr;
    if ( !g )
    {
        err = "Geom not found in the current model: " + geom;
        return false;
    }
    if ( g->GetType().m_Type != FUSELAGE_GEOM_TYPE )
    {
        err = "Geom is not a fuselage: " + geom;
        return false;
    }
    vector< string > ids;
    if ( !ParmIDs( false, geom, ids, err, missing ) ) return false;
    std::set< string > unique;
    vector< string > matches;
    for ( const string &id : ids )
    {
        if ( id.empty() || !unique.insert( id ).second )
        {
            err = "Invalid or duplicate geometry parameter ID";
            return false;
        }
        string name = vsp::GetParmName( id );
        string group = vsp::GetParmGroupName( id );
        string container = vsp::GetParmContainer( id );
        if ( !( err = TakeParmErrors( missing != nullptr ) ).empty() ) return false;
        if ( name == "Length" && group == "Design" && container == geom ) matches.push_back( id );
    }
    if ( matches.size() != 1 )
    {
        err = "Fuselage Design/Length parameter is missing or ambiguous";
        return false;
    }
    return ParmMetadata( matches[0], json, err, missing != nullptr );
}

// Failures before the setter are known not to have written. After invoking it, even an API
// error may follow side effects; readback is informative but cannot establish atomicity.
void ParmWriteFailure( int id, const string &error, const string &outcome, const string &actual )
{
    // `actual` is spliced in as JSON; an empty string would produce invalid
    // output and poison every later response, so default it to null.
    const string payload = actual.empty() ? string( "null" ) : actual;
    PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( id ) +
          ",\"ok\":false,\"error\":" + Quote( error ) + ",\"outcome\":" + Quote( outcome ) +
          ",\"actual\":" + payload + "}" );
}

void ScopedParmWrite( const Job &j, bool xsec )
{
    vector< string > ids;
    string err;
    if ( !ParmIDs( xsec, j.a, ids, err, nullptr, j.guarded ) )
        return ParmWriteFailure( j.id, err, "not_written", "null" );
    if ( std::find( ids.begin(), ids.end(), j.b ) == ids.end() )
        return ParmWriteFailure( j.id, "Parm is not linkable for the requested owner: " + j.b, "not_written", "null" );

    double old = vsp::GetParmVal( j.b );
    int type = vsp::GetParmType( j.b );
    double lower = vsp::GetParmLowerLimit( j.b );
    double upper = vsp::GetParmUpperLimit( j.b );
    bool active = vsp::GetParmActiveFlag( j.b );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectWriteError( "metadata" );
#endif
    DrainedErrors metadata_errors = TakeScopedWriteErrors( j.guarded );
    if ( metadata_errors.had_errors )
        return ParmWriteFailure( j.id, "Cannot read parm metadata: " + metadata_errors.message, "not_written", "null" );
    if ( !std::isfinite( j.value ) )
        return ParmWriteFailure( j.id, "Requested value must be finite", "not_written", Num( old ) );
    if ( !std::isfinite( old ) || std::isnan( lower ) || std::isnan( upper ) || lower > upper )
        return ParmWriteFailure( j.id, "Invalid parm value or limits", "not_written", Num( old ) );
    if ( !active )
        return ParmWriteFailure( j.id, "Parm is inactive", "not_written", Num( old ) );
    if ( j.value < lower || j.value > upper )
        return ParmWriteFailure( j.id, "Requested value is outside parm limits", "not_written", Num( old ) );

    switch ( type )
    {
    // The public API does not expose the quantization/paired-parameter constraints needed
    // for safe preflight; reject rather than let the setter silently change another value.
    case vsp::PARM_LIMITED_INT_TYPE:
    case vsp::PARM_POWER_INT_TYPE:
    case vsp::PARM_NOTEQ_TYPE:
        return ParmWriteFailure( j.id, "Parm type requires unsupported constraint validation", "not_written", Num( old ) );
    case vsp::PARM_INT_TYPE:
    case vsp::PARM_BOOL_TYPE:
        if ( std::trunc( j.value ) != j.value ||
             j.value < std::numeric_limits< int >::min() || j.value > std::numeric_limits< int >::max() ||
             ( type == vsp::PARM_BOOL_TYPE && j.value != 0 && j.value != 1 ) )
            return ParmWriteFailure( j.id, "Requested value is invalid for an integer or boolean parm", "not_written", Num( old ) );
        break;
    case vsp::PARM_DOUBLE_TYPE:
    case vsp::PARM_FRACTION_TYPE:
        break;
    default:
        return ParmWriteFailure( j.id, "Unsupported parm type: " + std::to_string( type ), "not_written", Num( old ) );
    }

    if ( !BeginGuardedWrite() ) return;
    vsp::SetParmValUpdate( j.b, j.value );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectWriteError( "setter" );
#endif
    DrainedErrors set_error = TakeScopedWriteErrors( j.guarded );
    double actual = vsp::GetParmVal( j.b );
#ifdef WEBVSP_SCRIPT_GUARD_TEST
    InjectWriteError( "readback" );
#endif
    DrainedErrors read_error = TakeScopedWriteErrors( j.guarded );
    Watch( "Parameter change", true );
    if ( set_error.had_errors || read_error.had_errors || !std::isfinite( actual ) )
    {
        string message = !set_error.had_errors ? "" : "SetParmValUpdate failed: " + set_error.message;
        if ( read_error.had_errors ) message += ( message.empty() ? "" : "; " ) + string( "Readback failed: " ) + read_error.message;
        else if ( !std::isfinite( actual ) ) message += ( message.empty() ? "" : "; " ) + string( "Readback is non-finite" );
        return ParmWriteFailure( j.id, message, "unknown", !read_error.had_errors ? Num( actual ) : "null" );
    }
    if ( actual != j.value )
        return ParmWriteFailure( j.id, "Readback differs from requested value; update may have side effects", "different", Num( actual ) );
    Result( j.id, "", "{\"actual\":" + Num( actual ) + "}" );
}

// Parse without locale, signs, leading zeroes, or unsigned wraparound. Never access the
// Vehicle on the submitting thread; both this check and the operation run on its owner.
bool ParseModelEpoch( const string &text, uint64_t &epoch )
{
    if ( text.empty() || ( text.size() > 1 && text[0] == '0' ) ) return false;
    uint64_t n = 0;
    for ( char c : text )
    {
        if ( c < '0' || c > '9' ) return false;
        unsigned digit = static_cast< unsigned >( c - '0' );
        if ( n > ( std::numeric_limits< uint64_t >::max() - digit ) / 10 ) return false;
        n = n * 10 + digit;
    }
    epoch = n;
    return true;
}

// Length-prefixed UTF-8 packet: "<count>;<len>:<bytes>...". Lengths count bytes,
// so fields may hold delimiters and newlines. Shared with the live API operations.
bool LivePacket( const string &text, vector< string > &items )
{
    size_t pos = 0;
    auto number = [&]( char stop, size_t &value )
    {
        size_t start = pos;
        value = 0;
        while ( pos < text.size() && text[pos] >= '0' && text[pos] <= '9' )
        {
            if ( pos - start == 9 ) return false;
            value = value * 10 + static_cast< size_t >( text[pos++] - '0' );
        }
        if ( start == pos || pos >= text.size() || text[pos] != stop ) return false;
        ++pos;
        return true;
    };
    size_t count;
    if ( !number( ';', count ) || count > 1024 ) return false;
    items.clear();
    items.reserve( count );
    for ( size_t i = 0; i < count; ++i )
    {
        size_t len;
        if ( !number( ':', len ) || len > text.size() - pos ) return false;
        items.push_back( text.substr( pos, len ) );
        pos += len;
    }
    return pos == text.size();
}

constexpr int INSPECT_CHILD_LIMIT = 256;
constexpr int INSPECT_TOPOLOGY_LIMIT = 64;  // both surfaces and stations per surface in the response
constexpr int INSPECT_LOOKUP_LIMIT = 16384;
constexpr size_t INSPECT_CONTAINER_LIMIT = 4096;
constexpr size_t INSPECT_SCAN_LIMIT = 16384;
constexpr size_t INSPECT_PARM_LIMIT = 48;
constexpr size_t INSPECT_DIMENSION_LIMIT = 24;
constexpr size_t INSPECT_SAMPLE_LIMIT = 24;

string InspectLower( string text )
{
    // Native Parm names/groups and IDs are normally ASCII. Don't case-map individual
    // bytes of UTF-8 input, nor change with the host locale.
    for ( char &c : text ) if ( c >= 'A' && c <= 'Z' ) c += 'a' - 'A';
    return text;
}

bool InspectInputText( const string &text )
{
    return text.size() <= 1024 && text.find( '\0' ) == string::npos;
}

struct InspectGeometryRequest
{
    enum class Selector { None, Id, Index } selector = Selector::None;
    string section, query;
    int surface_index = 0, section_index = 0;
    bool sections = false, parameters = false, dimensions = false;
    vector< string > names;
    std::set< string > refs;

    bool Parse( const Job &j )
    {
        vector< string > fields;
        if ( j.value != 0 || j.a.empty() || !InspectInputText( j.a ) || j.b.size() > 384 * 1024 ||
             !LivePacket( j.b, fields ) || fields.size() < 9 ) return false;
        for ( const auto &field : fields ) if ( !InspectInputText( field ) ) return false;
        if ( fields[0] == "none" && fields[1].empty() && fields[2].empty() ) selector = Selector::None;
        else if ( fields[0] == "id" && !fields[1].empty() && fields[2].empty() )
        {
            selector = Selector::Id;
            section = fields[1];
        }
        else if ( fields[0] == "index" )
        {
            uint64_t s, i;
            if ( !ParseModelEpoch( fields[1], s ) || !ParseModelEpoch( fields[2], i ) ||
                 s > std::numeric_limits< int >::max() || i > std::numeric_limits< int >::max() ) return false;
            selector = Selector::Index;
            surface_index = static_cast< int >( s );
            section_index = static_cast< int >( i );
        }
        else return false;
        for ( size_t i = 3; i <= 5; ++i ) if ( fields[i] != "0" && fields[i] != "1" ) return false;
        sections = fields[3] == "1";
        parameters = fields[4] == "1";
        dimensions = fields[5] == "1";
        query = InspectLower( fields[6] );

        uint64_t count;
        if ( !ParseModelEpoch( fields[7], count ) || count > 32 || count > fields.size() - 9 ) return false;
        size_t pos = 8;
        std::set< string > seen_names;
        for ( size_t end = pos + static_cast< size_t >( count ); pos < end; ++pos )
        {
            string name = InspectLower( fields[pos] );
            if ( name.empty() ) return false;
            if ( seen_names.insert( name ).second ) names.push_back( std::move( name ) );
        }
        if ( !ParseModelEpoch( fields[pos++], count ) || count > 256 || count != fields.size() - pos ) return false;
        for ( ; pos < fields.size(); ++pos )
        {
            if ( fields[pos].empty() ) return false;
            refs.insert( std::move( fields[pos] ) );
        }
        return true;
    }
};

bool InspectDimensionName( const string &name )
{
    return name == "TotalSpan" || name == "TotalArea" || name == "Span" || name == "Root_Chord" ||
           name == "Tip_Chord" || name == "Length" || name == "Diameter";
}

struct InspectParmScan
{
    const InspectGeometryRequest &req;
    std::map< string, size_t > exact;
    vector< vector< Parm* > > by_name;
    vector< size_t > exact_count;
    vector< Parm* > other;
    vector< string > sample, dimensions;
    std::set< string > seen;
    size_t ids = 0, containers = 0, matches = 0;
    bool incomplete = false, dimensions_truncated = false;
    bool invalid = false;

    explicit InspectParmScan( const InspectGeometryRequest &r ) : req( r ), by_name( r.names.size() ), exact_count( r.names.size() )
    {
        for ( size_t i = 0; i < req.names.size(); ++i ) exact.emplace( req.names[i], i );
    }

    bool Active() const { return ( req.parameters || req.dimensions ) && !incomplete && !invalid; }

    void Container( ParmContainer *owner, XSec *section = nullptr )
    {
        if ( !owner || !Active() ) return;
        if ( containers == INSPECT_CONTAINER_LIMIT || ids == INSPECT_SCAN_LIMIT )
        {
            incomplete = true;
            return;
        }
        ++containers;
        vector< string > own_ids;
        // Qualified *base* call with no link ID: enumerate only the actual container's IDs,
        // without rewriting any Parm::m_LinkContainerID (unlike GetGeomParmIDs).
        owner->ParmContainer::AddLinkableParms( own_ids );
        for ( const auto &id : own_ids )
        {
            if ( ids == INSPECT_SCAN_LIMIT ) { incomplete = true; break; }
            ++ids;
            if ( !req.refs.empty() && req.refs.count( id ) == 0 ) continue;
            if ( !seen.insert( id ).second ) continue;
            Parm *p = ParmMgr.FindParm( id );
            if ( id.empty() || !p || p->GetContainer() != owner ) { invalid = true; break; }
            if ( sample.size() < INSPECT_SAMPLE_LIMIT ) sample.push_back( id );
            const string name = p->GetName();
            if ( req.parameters )
            {
                auto named = exact.find( InspectLower( name ) );
                // Like the legacy inspector, a substring query takes precedence over exact
                // names. Refs always restrict membership; they never justify a global lookup.
                bool matched = req.query.empty() ? exact.empty() || named != exact.end() :
                    InspectLower( name + " " + p->GetGroupName() + " " + p->GetContainerID() ).find( req.query ) != string::npos;
                if ( matched )
                {
                    ++matches;
                    if ( named != exact.end() ) ++exact_count[named->second];
                    auto &page = named == exact.end() ? other : by_name[named->second];
                    if ( page.size() < INSPECT_PARM_LIMIT ) page.push_back( p );
                }
            }
            // Dimensions have their own filter, page and truncation; name/query filtering
            // and the parameter page must not hide geometry dimensions.
            if ( req.dimensions && InspectDimensionName( name ) && std::isfinite( p->Get() ) )
            {
                if ( dimensions.size() == INSPECT_DIMENSION_LIMIT ) dimensions_truncated = true;
                else dimensions.push_back( "{\"name\":" + Quote( name ) + ",\"value\":" + Num( p->Get() ) +
                                           ",\"parameter_ref\":" + Quote( id ) + ",\"section_id\":" +
                                           ( section ? Quote( section->GetID() ) : "null" ) + "}" );
            }
        }
    }

    void Section( XSec *section )
    {
        Container( section, section );
        Container( section->GetXSecCurve(), section );
        if ( auto *skin = dynamic_cast< SkinXSec* >( section ) )
        {
            for ( int i = 0; i < skin->NumSpines() && Active(); ++i ) Container( skin->GetSpine( i ), section );
        }
    }

    void GeomBase( Geom *geom )
    {
        Container( geom );
        for ( int i = 0, count = geom->NumSubSurfs(); i < count && Active(); ++i )
        {
            auto *sub = geom->GetSubSurf( i );
            Container( sub );
            if ( auto *curve = dynamic_cast< SSXSecCurve* >( sub ) ) Container( curve->GetXSecCurve() );
        }
    }

    void GeomExtras( Geom *geom )
    {
        if ( !Active() ) return;
        // Other containers visited by these Geom subclasses' AddLinkableParms overrides.
        if ( auto *bor = dynamic_cast< BORGeom* >( geom ) ) Container( bor->GetXSecCurve() );
        if ( auto *aux = dynamic_cast< AuxiliaryGeom* >( geom ) ) Container( aux->GetXSecCurve() );
        if ( auto *prop = dynamic_cast< PropGeom* >( geom ) )
        {
            for ( int i = 0; i < vsp::NUM_PROP_PCURVE && Active(); ++i ) Container( prop->GetPCurve( i ) );
        }
        if ( auto *gear = dynamic_cast< GearGeom* >( geom ) )
        {
            for ( auto *bogie : gear->GetBogieVec() ) { if ( !Active() ) break; Container( bogie ); }
        }
        if ( auto *route = dynamic_cast< RoutingGeom* >( geom ) )
        {
            for ( int i = 0, count = route->GetNumRoutePts(); i < count && Active(); ++i ) Container( route->GetPt( i ) );
        }
    }

    void Append( string &json, vector< string > &missing ) const
    {
        if ( !req.parameters && !req.dimensions ) return;
        if ( incomplete ) missing.push_back( "parameter_scan_truncated" );
        json += ",\"parameter_id_sample\":" + StrArray( sample );
        if ( req.parameters )
        {
            if ( matches > INSPECT_PARM_LIMIT ) missing.push_back( "parameter_results_truncated" );
            vector< string > ambiguous, unmatched;
            for ( size_t i = 0; i < req.names.size(); ++i )
            {
                if ( exact_count[i] > 1 ) ambiguous.push_back( req.names[i] );
                if ( exact_count[i] == 0 && !incomplete ) unmatched.push_back( req.names[i] );
            }
            if ( !ambiguous.empty() ) json += ",\"ambiguous_parameter_names\":" + StrArray( ambiguous );
            if ( !req.names.empty() && !incomplete ) json += ",\"unmatched_parameters\":" + StrArray( unmatched );

            json += ",\"parameters\":[";
            size_t written = 0;
            auto append = [&]( Parm *p )
            {
                if ( written++ ) json += ',';
                json += ParmMetadataJson( p->GetID(), p->Get(), p->GetType(), p->GetName(), p->GetGroupName(),
                                          p->GetContainerID(), p->GetLowerLimit(), p->GetUpperLimit(), p->GetActiveFlag() );
            };
            // Round-robin requested names so that repeated stations cannot consume the page
            // before another requested name gets a slot. Counts above cover the full scan.
            for ( size_t round = 0; written < INSPECT_PARM_LIMIT; ++round )
            {
                size_t before = written;
                for ( const auto &page : by_name )
                {
                    if ( written == INSPECT_PARM_LIMIT ) break;
                    if ( round < page.size() ) append( page[round] );
                }
                if ( written == before ) break;
            }
            for ( auto *p : other ) { if ( written == INSPECT_PARM_LIMIT ) break; append( p ); }
            json += ']';
        }
        if ( req.dimensions )
        {
            if ( dimensions_truncated ) missing.push_back( "dimension_results_truncated" );
            json += ",\"dimensions\":[";
            for ( size_t i = 0; i < dimensions.size(); ++i ) json += ( i ? "," : "" ) + dimensions[i];
            json += ']';
        }
    }
};

XSec *InspectOwnedXSec( const string &id, const string &surface_id )
{
    auto *section = dynamic_cast< XSec* >( ParmMgr.FindParmContainer( id ) );
    return section && section->GetParentContainer() == surface_id ? section : nullptr;
}

void AgentGeometryInspect( const Job &j )
{
    Vehicle *veh = VehicleMgr.GetVehicle();
    const string epoch = veh && veh->IsModelEpochValid() ? std::to_string( veh->GetModelEpoch() ) : "";
    auto fail = [&]( const char *code, const string &message )
    {
        // This is the request's value, not a failed transport result: the browser needs the
        // same-job epoch even on scope errors, to prefer a stale model over a missing ID.
        Result( j.id, "", "{\"ok\":false,\"code\":" + Quote( code ) + ",\"message\":" + Quote( message ) +
                ( epoch.empty() ? "" : ",\"modelEpoch\":" + Quote( epoch ) ) + "}" );
    };
    if ( epoch.empty() ) return fail( "STALE_MODEL", "The current model epoch is invalid" );
    InspectGeometryRequest req;
    if ( !req.Parse( j ) ) return fail( "INVALID_ARGUMENT", "Invalid geometry inspection arguments" );

    using Selector = InspectGeometryRequest::Selector;
    // FindGeom alone also accepts detached/clipboard geoms. Determine current-model
    // membership once; all section and Parm ownership below starts from this live geom.
    const auto live = veh->GetGeomVec();
    string err;
    SerializerFault( "agentGeometryInspectV1:early" );
    SerializerErrors( &err );
    if ( !err.empty() ) return fail( "ENGINE_ERROR", err );
    Geom *geom = veh->FindGeom( j.a );
    if ( !geom || std::find( live.begin(), live.end(), j.a ) == live.end() )
        return fail( "GEOMETRY_NOT_FOUND", "Geometry not found in the current model" );

    vector< string > missing;
    auto children = geom->GetChildIDVec();
    if ( children.size() > INSPECT_CHILD_LIMIT )
    {
        children.resize( INSPECT_CHILD_LIMIT );
        missing.push_back( "geometry_results_truncated" );
    }
    string parent = geom->GetParentID();
    string version = vsp::GetVSPVersion();
    string json = "{\"modelEpoch\":" + Quote( epoch ) + ",\"engineRevision\":" + std::to_string( g_Rev ) +
                  ",\"engineVersion\":" + Quote( version ) + ",\"geometry\":{\"id\":" + Quote( j.a ) +
                  ",\"name\":" + Quote( geom->GetName() ) + ",\"type\":" + Quote( geom->GetType().m_Name ) +
                  ",\"parentId\":" + ( parent.empty() || parent == "NONE" ? "null" : Quote( parent ) ) +
                  ",\"childIds\":" + StrArray( children ) +
                  ",\"shown\":" + ( geom->GetSetFlag( vsp::SET_SHOWN ) ? "true" : "false" ) + "}";
    SerializerFault( "agentGeometryInspectV1:middle" );
    SerializerErrors( &err );
    if ( !err.empty() ) return fail( "ENGINE_ERROR", err );

    InspectParmScan scan( req );
    const bool geom_scope = req.selector == Selector::None && scan.Active();
    if ( geom_scope ) scan.GeomBase( geom );
    const int surface_count = geom->GetNumXSecSurfs();
    if ( surface_count < 0 ) return fail( "ENGINE_ERROR", "Invalid live XSec surface count" );
    string parent_surface;
    if ( req.selector == Selector::Id )
    {
        auto *claimed = dynamic_cast< XSec* >( ParmMgr.FindParmContainer( req.section ) );
        if ( !claimed ) return fail( "CROSS_SECTION_NOT_FOUND", "The station is not in this geometry" );
        parent_surface = claimed->GetParentContainer();   // only a hint, not proof of ownership
    }
    if ( req.selector == Selector::Index && req.surface_index >= surface_count )
        return fail( "CROSS_SECTION_NOT_FOUND", "No station at those coordinates on the selected geometry" );

    const int rows = req.sections ? std::min( surface_count, INSPECT_TOPOLOGY_LIMIT ) : 0;
    int end = rows;
    if ( geom_scope ) end = std::max( end, std::min( surface_count, static_cast< int >( INSPECT_CONTAINER_LIMIT ) ) );
    if ( req.selector == Selector::Id ) end = std::min( surface_count, INSPECT_LOOKUP_LIMIT );
    if ( req.selector == Selector::Index ) end = std::max( end, req.surface_index + 1 );
    bool topology_truncated = req.sections && surface_count > rows;
    bool lookup_incomplete = false;
    string sections = "[";
    XSec *selected = nullptr;
    for ( int s = 0; s < end; ++s )
    {
        if ( s >= rows && req.selector == Selector::Index ) s = req.surface_index; // skip unrelated rows
        if ( s >= rows && !( geom_scope && scan.Active() ) && ( req.selector == Selector::None || selected ) ) break;
        XSecSurf *surface = geom->GetXSecSurf( s );
        if ( !surface ) return fail( "ENGINE_ERROR", "Invalid live XSec surface" );
        const string surface_id = surface->GetID();
        const int count = surface->NumXSec();
        if ( surface_id.empty() || count < 0 ) return fail( "ENGINE_ERROR", "Invalid live XSec surface metadata" );
        if ( geom_scope ) scan.Container( surface );
        const bool by_index = req.selector == Selector::Index && s == req.surface_index;
        const bool by_id = req.selector == Selector::Id && !selected && surface_id == parent_surface;
        if ( by_index && req.section_index >= count )
            return fail( "CROSS_SECTION_NOT_FOUND", "No station at those coordinates on the selected geometry" );
        const int prefix = s < rows ? std::min( count, INSPECT_TOPOLOGY_LIMIT ) : 0;
        if ( s < rows && count > prefix ) topology_truncated = true;
        if ( by_id && count > INSPECT_LOOKUP_LIMIT ) lookup_incomplete = true;

        vector< string > row;
        // The surface's ordered ID list is authoritative. Using GetXSecID and one registry
        // lookup per visited station avoids XSecSurf::FindXSec(int)'s linear search per ID.
        int i = 0;
        for ( ; i < count && ( i < prefix || ( geom_scope && scan.Active() ) ||
                              ( by_id && !selected && i < INSPECT_LOOKUP_LIMIT ) ); ++i )
        {
            const string id = surface->GetXSecID( i );
            if ( id.empty() ) return fail( "ENGINE_ERROR", "Invalid station ID in live topology" );
            if ( i < prefix ) row.push_back( id );
            const bool target = ( by_id && id == req.section ) || ( by_index && i == req.section_index );
            if ( ( geom_scope && scan.Active() ) || target )
            {
                XSec *station = InspectOwnedXSec( id, surface_id );
                if ( !station ) return fail( "ENGINE_ERROR", "Invalid station ownership in live topology" );
                if ( geom_scope ) scan.Section( station );
                if ( target ) selected = station;
            }
        }
        if ( by_index && !selected )
        {
            selected = InspectOwnedXSec( surface->GetXSecID( req.section_index ), surface_id );
            if ( !selected ) return fail( "ENGINE_ERROR", "Invalid station ownership in live topology" );
        }
        if ( s < rows ) sections += ( s ? "," : "" ) + string( "{\"id\":" ) + Quote( surface_id ) +
                                    ",\"xsecs\":" + StrArray( row ) + "}";
    }
    if ( req.selector != Selector::None && !selected )
    {
        if ( lookup_incomplete || surface_count > end ) return fail( "QUERY_LIMIT", "Station lookup exceeded the inspection limit" );
        return fail( "CROSS_SECTION_NOT_FOUND", "The station is not in this geometry" );
    }
    if ( geom_scope )
    {
        if ( surface_count > end ) scan.incomplete = true;
        scan.GeomExtras( geom );
    }
    else if ( selected && scan.Active() ) scan.Section( selected );
    if ( scan.invalid ) return fail( "ENGINE_ERROR", "Invalid live parameter ownership" );

    json += ",\"section_id\":" + ( selected ? Quote( selected->GetID() ) : "null" );
    if ( req.sections ) json += ",\"sections\":" + sections + "]";
    if ( topology_truncated ) missing.push_back( "section_results_truncated" );
    scan.Append( json, missing );
    SerializerFault( "agentGeometryInspectV1:late" );
    SerializerErrors( &err );
    if ( !err.empty() ) return fail( "ENGINE_ERROR", err );
    Result( j.id, "", json + ",\"missing\":" + StrArray( missing ) + "}" );
}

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

// Keep this list identical to GUARDED_OPS in wasmEngine.ts. The exported entry point
// can be called directly, bypassing the TypeScript bridge.
bool GuardedOpAllowed( const string &op )
{
    return op == "model" || op == "geomTypes" || op == "bbox" || op == "origin" || op == "move" ||
           op == "addGeom" || op == "geomXSecs" || op == "fuselageXSecShapes" || op == "wingXSecShapes" || op == "geomParmIDs" ||
           op == "xsecParmIDs" || op == "geomParm" || op == "xsecParm" ||
           op == "parm_value_id" || op == "parm_int_value_id" || op == "parm_name_id" || op == "parm_type_id" ||
           op == "fuselageLength" || op == "geomSetParm" || op == "xsecSetParm" || op == "guardedUpdate" ||
           op == "guardedSetGeomName" || op == "guardedDeleteGeom" || op == "agentApplySnapshot";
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
    if ( j.op == "model" || j.op == "modelDiscovery" )
    {
        string err;
        string m = ModelJson( j.guarded || j.op == "modelDiscovery" ? &err : nullptr );
        if ( !err.empty() ) return Result( j.id, err, "" );
        // Add the engine's own bookkeeping, as session.tree() does.
        m.pop_back();
        Vehicle *veh = VehicleMgr.GetVehicle();
        m += ",\"rev\":" + std::to_string( g_Rev ) + ",\"dirty\":" + ( g_Dirty ? "true" : "false" ) +
             ",\"undo\":" + NO_UNDO +
             ",\"modelEpoch\":" + Quote( veh ? std::to_string( veh->GetModelEpoch() ) : "" ) +
             ",\"modelEpochValid\":" + ( veh && veh->IsModelEpochValid() ? "true" : "false" ) + "}";
        return Result( j.id, "", m );
    }
    if ( j.op == "fuselageLength" )
    {
        string json, err;
        MissingParmOwner missing = MissingParmOwner::None;
        if ( !FuselageLength( j.a, json, err, j.guarded ? &missing : nullptr ) ) return ParmReadFailure( j, err, missing );
        return Result( j.id, "", json );
    }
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
    if ( j.op == "fuselageXSecShapes" || j.op == "wingXSecShapes" )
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
    if ( j.op == "geomXSecs" )
    {
        string json, err;
        MissingParmOwner missing = MissingParmOwner::None;
        if ( !CurrentModelGeom( j.a, err, j.guarded ? &missing : nullptr ) ) return ParmReadFailure( j, err, missing );
        bool found = false;
        GeomXSecs( j.a, json, found, "", err, j.guarded );
        return Result( j.id, err, json );
    }
    if ( j.op == "geomParmIDs" || j.op == "xsecParmIDs" ||
         j.op == "geomParm" || j.op == "xsecParm" )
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
    if ( j.op == "parm_value_id" || j.op == "parm_int_value_id" || j.op == "parm_name_id" || j.op == "parm_type_id" )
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
    if ( j.op == "results_fixture_open" )
    {
        ExpireSyncResultsFixture();
        if ( !g_SyncResultsFixture.token.empty() ) return Result( j.id, "A results fixture is already active", "" );
        ResultsMgrSingleton &mgr = ResultsMgrSingleton::getInstance();
        Results *results = mgr.CreateResults( "WebVSP_ResultsFixture", "Fixed diagnostic ResultsMgr fixture" );
        if ( !results ) return Result( j.id, "Could not create results fixture", "" );
        const string result_id = results->GetID();
        results->Add( new NameValData( "Int_Value", vector< int >( 1, 42 ), "fixture integer" ) );
        results->Add( new NameValData( "String_Value", vector< string >( 1, "fixture" ), "fixture string" ) );
        results->Add( new NameValData( "Double_Value", vector< double >( 1, 3.25 ), "fixture double" ) );
        results->Add( new NameValData( "Double_Matrix", vector< vector< double > >{ { 1.0, 2.0, 3.0 }, { 4.0, 5.0, 6.0 } }, "fixture matrix" ) );
        results->Add( new NameValData( "Vec3d_Value", vector< vec3d >( 1, vec3d( 1.0, 2.0, 3.0 ) ), "fixture vector" ) );
        ++g_SyncResultsFixture.serial;
        g_SyncResultsFixture.token = "fixture-" + std::to_string( g_SyncResultsFixture.serial );
        g_SyncResultsFixture.result_id = result_id;
        g_SyncResultsFixture.expires = std::chrono::steady_clock::now() + std::chrono::seconds( 30 );
        return Result( j.id, "", Quote( g_SyncResultsFixture.token ) );
    }
    if ( j.op == "results_fixture_close" )
    {
        string result_id, err;
        if ( !SyncFixtureData( j.a, result_id, err ) ) return Result( j.id, err, "" );
        ClearSyncResultsFixture();
        return Result( j.id, "", "null" );
    }
    if ( j.op == "results_fixture_data_names" || j.op == "results_fixture_name" || j.op == "results_fixture_type" ||
         j.op == "results_fixture_int" || j.op == "results_fixture_double" || j.op == "results_fixture_string" ||
         j.op == "results_fixture_matrix" || j.op == "results_fixture_vec3d" )
    {
        string result_id, err;
        if ( !SyncFixtureData( j.a, result_id, err ) ) return Result( j.id, err, "" );
        ResultsMgrSingleton &mgr = ResultsMgrSingleton::getInstance();
        if ( j.op == "results_fixture_name" ) return Result( j.id, "", Quote( vsp::GetResultsName( result_id ) ) );
        if ( j.op == "results_fixture_data_names" ) return Result( j.id, "", SyncFixtureStringArray( vsp::GetAllDataNames( result_id ) ) );
        if ( j.b.empty() || !SyncFixtureFieldName( j.b ) ) return Result( j.id, "Unknown results fixture field", "" );
        if ( j.op == "results_fixture_type" )
        {
            int type = vsp::GetResultsType( result_id, j.b );
            if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Unknown results fixture field", "" );
            return Result( j.id, "", std::to_string( type ) );
        }
        int index = static_cast< int >( j.value );
        if ( index < 0 || index > 3 ) return Result( j.id, "Results fixture index out of range", "" );
        if ( j.op == "results_fixture_int" )
        {
            vector< int > values = vsp::GetIntResults( result_id, j.b, index );
            if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Invalid integer result field or index", "" );
            return Result( j.id, "", IntArrayJson( values ) );
        }
        if ( j.op == "results_fixture_double" )
        {
            vector< double > values = vsp::GetDoubleResults( result_id, j.b, index );
            if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Invalid double result field or index", "" );
            return Result( j.id, "", DoubleArrayJson( values ) );
        }
        if ( j.op == "results_fixture_string" )
        {
            vector< string > values = vsp::GetStringResults( result_id, j.b, index );
            if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Invalid string result field or index", "" );
            return Result( j.id, "", SyncFixtureStringArray( values ) );
        }
        if ( j.op == "results_fixture_matrix" )
        {
            vector< vector< double > > values = vsp::GetDoubleMatResults( result_id, j.b, index );
            if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Invalid matrix result field or index", "" );
            return Result( j.id, "", DoubleMatrixJson( values ) );
        }
        vector< vec3d > values = vsp::GetVec3dResults( result_id, j.b, index );
        if ( !TakeParmErrors( true ).empty() ) return Result( j.id, "Invalid vec3d result field or index", "" );
        return Result( j.id, "", Vec3dArrayJson( values ) );
    }
    // ---- Native-like in-process analysis and results access ------------------
    // Unlike the P1 diagnostic these run on the page's own model: a crash takes
    // the session with it, and analysis results stay in the page's ResultsMgr.
    if ( j.op == "liveListAnalysis" )
        return Result( j.id, "", LiveStringArray( vsp::ListAnalysis() ) );
    if ( j.op == "liveAnalysisInputNames" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid analysis name", "" );
        return Result( j.id, "", LiveStringArray( vsp::GetAnalysisInputNames( j.a ) ) );
    }
    if ( j.op == "liveAnalysisInputType" )
    {
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid analysis input", "" );
        const int type = vsp::GetAnalysisInputType( j.a, j.b );
        TakeParmErrors( true ); // INVALID_TYPE is the discovery API's unknown-name sentinel.
        return Result( j.id, "", std::to_string( type ) );
    }
    // For analysis setters item 0 is the input name; remaining fields are values.
    const auto &live_packet = LivePacket;
    if ( j.op == "liveAnalysisGetInt" || j.op == "liveAnalysisGetDouble" || j.op == "liveAnalysisGetString" ||
         j.op == "liveAnalysisSetInt" || j.op == "liveAnalysisSetDouble" || j.op == "liveAnalysisSetString" )
    {
        const bool set = j.op.find( "liveAnalysisSet" ) == 0;
        const int expected = j.op.find( "Int" ) != string::npos ? vsp::INT_DATA :
                             j.op.find( "Double" ) != string::npos ? vsp::DOUBLE_DATA : vsp::STRING_DATA;
        vector< string > items;
        string name = j.b;
        if ( set && ( !live_packet( j.b, items ) || items.empty() || items[0].empty() ) )
            return Result( j.id, "Invalid analysis input", "" );
        if ( set ) name = items[0];
        if ( j.a.empty() || name.empty() ) return Result( j.id, "Invalid analysis input", "" );
        TakeParmErrors( true );
        const int type = vsp::GetAnalysisInputType( j.a, name );
        const string typeErr = TakeParmErrors( true );
        if ( !typeErr.empty() ) return Result( j.id, "Unsupported analysis input", "" );
        // Scripting languages pick the numeric setter loosely; the OpenVSP example
        // scripts pass a double list to int inputs (MachNpts). Accept the other
        // numeric type as long as the values still fit.
        const bool int_as_double = type == vsp::INT_DATA && expected == vsp::DOUBLE_DATA;
        const bool double_as_int = type == vsp::DOUBLE_DATA && expected == vsp::INT_DATA;
        if ( type != expected && !int_as_double && !double_as_int )
            return Result( j.id, "Unsupported analysis input", "" );
        if ( !std::isfinite( j.value ) || j.value < 0 || j.value > 2147483647 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid analysis input index", "" );
        const int index = static_cast< int >( j.value );
        const int count = vsp::GetNumAnalysisInputData( j.a, name );
        const string countErr = TakeParmErrors( true );
        if ( !countErr.empty() || index >= count ) return Result( j.id, "Invalid analysis input index", "" );
        if ( set )
        {
            std::vector< int > ints;
            std::vector< double > doubles;
            std::vector< string > strings;
            if ( type == vsp::INT_DATA )
            {
                for ( size_t i = 1; i < items.size(); ++i )
                {
                    const string &text = items[i];
                    char *end = nullptr;
                    const double value = std::strtod( text.c_str(), &end );
                    if ( text.empty() || end != text.c_str() + text.size() || !std::isfinite( value ) ||
                         std::floor( value ) != value || value < -2147483648.0 || value > 2147483647.0 )
                        return Result( j.id, "Invalid integer analysis input", "" );
                    ints.push_back( static_cast< int >( value ) );
                }
                vsp::SetIntAnalysisInput( j.a, name, ints, index );
            }
            else if ( type == vsp::DOUBLE_DATA )
            {
                for ( size_t i = 1; i < items.size(); ++i )
                {
                    const string &text = items[i];
                    char *end = nullptr;
                    const double value = std::strtod( text.c_str(), &end );
                    if ( text.empty() || end != text.c_str() + text.size() || !std::isfinite( value ) )
                        return Result( j.id, "Invalid double analysis input", "" );
                    doubles.push_back( value );
                }
                vsp::SetDoubleAnalysisInput( j.a, name, doubles, index );
            }
            else
            {
                for ( size_t i = 1; i < items.size(); ++i )
                {
                    if ( items[i].find( '\0' ) != string::npos )
                        return Result( j.id, "Invalid string analysis input", "" );
                    strings.push_back( items[i] );
                }
                vsp::SetStringAnalysisInput( j.a, name, strings, index );
            }
            return Result( j.id, TakeParmErrors( true ), "null" );
        }
        string out;
        if ( expected == vsp::INT_DATA ) out = LiveIntArray( vsp::GetIntAnalysisInput( j.a, name, index ) );
        else if ( expected == vsp::DOUBLE_DATA ) out = LiveDoubleArray( vsp::GetDoubleAnalysisInput( j.a, name, index ) );
        else out = LiveStringArray( vsp::GetStringAnalysisInput( j.a, name, index ) );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        if ( out.empty() ) return Result( j.id, "Analysis input cannot be represented", "" );
        return Result( j.id, "", out );
    }
    if ( j.op == "liveAnalysisDefaults" || j.op == "liveAnalysisRun" )
    {
        const bool degen = j.a == "DegenGeom", patches = j.a == "SurfacePatches", mass = j.a == "MassProp", comp = j.a == "CompGeom",
                   aeroGeom = j.a == "VSPAEROComputeGeometry", aero = j.a == "VSPAEROSweep",
                   // In-process analyses: they compute inside the engine and write
                   // nothing, so only the set/mode/file inputs need forcing.
                   parasite = j.a == "ParasiteDrag", wave = j.a == "WaveDrag", planar = j.a == "PlanarSlice",
                   projection = j.a == "Projection", bem = j.a == "BladeElement",
                   dgMesh = j.a == "DegenGeomMesh";
        // EmintonLord is registered but hangs on its default (empty) area curve,
        // so it stays refused until a caller can supply the curve.
        auto &errors = vsp::ErrorMgrSingleton::getInstance();
        if ( j.op == "liveAnalysisDefaults" )
        {
            TakeParmErrors( true );
            vsp::SetAnalysisInputDefaults( j.a );
            return Result( j.id, TakeParmErrors( true ), "null" );
        }
        if ( !degen && !patches && !mass && !comp && !aeroGeom && !aero &&
             !parasite && !wave && !planar && !projection && !bem && !dgMesh )
            return Result( j.id, "Unknown analysis", "" );
        if ( aeroGeom || aero )
        {
            // A relative model name would scatter the products in the engine cwd;
            // the Python workspace writes under /work.
            const string model = vsp::GetVSPFileName();
            if ( model.empty() || model[0] != '/' )
                return Result( j.id, "VSPAERO needs an absolute model path; call SetVSP3FileName('/work/<name>.vsp3') first", "" );
        }
        TakeParmErrors( true );
        auto setIntIfPresent = [&]( const char *name, int value )
        {
            if ( vsp::GetAnalysisInputType( j.a, name ) == vsp::INT_DATA )
                vsp::SetIntAnalysisInput( j.a, name, { value }, 0 );
        };
        auto setStringIfPresent = [&]( const char *name, const string &value )
        {
            if ( vsp::GetAnalysisInputType( j.a, name ) == vsp::STRING_DATA )
                vsp::SetStringAnalysisInput( j.a, name, { value }, 0 );
        };
        bool aeroStopBeforeRun = false;
        if ( aeroGeom || aero )
        {
            // The browser solver is single threaded and has no GUI to pick sets or
            // modes, so the thick set is the whole model and modes are always off.
            setIntIfPresent( "NCPU", 1 );
            setIntIfPresent( "UseModeFlag", 0 );
            // GeomSet / ThinGeomSet stay as the caller set them: VLM runs need the
            // thin set even though the browser has no set-picking UI. The native
            // "meshed twice" error covers the case where both name the same set.
            if ( aero && vsp::GetAnalysisInputType( j.a, "StopBeforeRun" ) == vsp::INT_DATA )
            {
                const vector< int > stop = vsp::GetIntAnalysisInput( j.a, "StopBeforeRun", 0 );
                aeroStopBeforeRun = !stop.empty() && stop[0] != 0;
            }
            // A solver run blocks this thread for its whole duration and needs the
            // page to spawn vspaero.wasm; the Python bridge allows that with a
            // per-op long timeout.
            if ( aero && !aeroStopBeforeRun ) GetSolverLog().Clear();
        }
        else if ( mass )
        {
            // Honour the caller's Set; never use modes (ModeID is a string input).
            setIntIfPresent( "UseModeFlag", 0 );
        }
        else if ( parasite )
        {
            // Whole model, no modes, and never write a sub-component file.
            setIntIfPresent( "GeomSet", vsp::SET_ALL );
            setIntIfPresent( "UseModeFlag", 0 );
            setIntIfPresent( "ExportSubCompFlag", 0 );
            setStringIfPresent( "FileName", "" );
        }
        else if ( wave || planar )
        {
            setIntIfPresent( "Set", vsp::SET_ALL );
            setIntIfPresent( "UseModeFlag", 0 );
        }
        else if ( bem )
        {
            // The BEM export writes a file next to the model; keep it off.
            setIntIfPresent( "ExportBEMFlag", 0 );
            setStringIfPresent( "BEMFileName", "" );
        }
        else if ( dgMesh )
        {
            setIntIfPresent( "Set", vsp::SET_ALL );
        }
        else if ( comp )
        {
            // Honour Set/DegenSet/HalfMesh/SubSurf; never write TXT/CSV or use modes.
            setIntIfPresent( "WriteTXTFlag", 0 );
            setIntIfPresent( "WriteCSVFlag", 0 );
            setIntIfPresent( "UseModeFlag", 0 );
        }
        else
        {
            // The helpers always run on the whole model, never write files, never use modes.
            setIntIfPresent( "Set", vsp::SET_ALL );
            if ( degen ) setIntIfPresent( "WriteCSVFlag", 0 );
            if ( degen ) setIntIfPresent( "WriteMFileFlag", 0 );
            setIntIfPresent( "UseModeFlag", 0 );
        }
        if ( errors.GetNumTotalErrors() ) return Result( j.id, errors.PopLastError().GetErrorString(), "" );
        const string root = vsp::ExecAnalysis( j.a );
        if ( errors.GetNumTotalErrors() ) return Result( j.id, errors.PopLastError().GetErrorString(), "" );
        // A stop-before-run sweep only writes files, so it has no root result.
        if ( root.empty() && aeroStopBeforeRun ) return Result( j.id, "", Quote( string() ) );
        if ( root.empty() ) return Result( j.id, "Analysis returned no root result", "" );
        return Result( j.id, "", Quote( root ) );
    }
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
    if ( j.op == "liveResultObjectsCapabilities" )
        return Result( j.id, "", "{\"version\":1,\"max_ids\":32,\"max_id_bytes\":128,\"max_bytes\":524288}" );
    if ( j.op == "liveResultObjects" )
    {
        constexpr size_t MAX_IDS = 32, MAX_ID_BYTES = 128, MAX_BYTES = 512 * 1024;
        vector<string> ids;
        if ( j.a.empty() ) return Result( j.id, "Invalid result IDs", "" );
        if ( !j.a.empty() )
        {
            size_t start = 0;
            while ( true )
            {
                size_t end = j.a.find( '\x1f', start );
                string id = j.a.substr( start, end == string::npos ? string::npos : end - start );
                if ( id.empty() || id.size() > MAX_ID_BYTES || ids.size() == MAX_IDS )
                    return Result( j.id, "Invalid result IDs", "" );
                for ( unsigned char c : id ) if ( c < 33 || c > 126 ) return Result( j.id, "Invalid result IDs", "" );
                ids.push_back( id );
                if ( end == string::npos ) break;
                start = end + 1;
            }
        }
        vector<uint8_t> out = { 'V', 'R', 'M', '1' };
        Put32( out, ids.size() );
        for ( size_t i = 0; i < ids.size(); ++i )
        {
            Results *r = ResultsMgrSingleton::getInstance().FindResultsPtr( ids[i] );
            vector<uint8_t> bytes = r ? LiveBinaryObject( r ) : vector<uint8_t>();
            // Reserve every remaining status header before adding a payload.
            const size_t reserved = 8 * ( ids.size() - i );
            unsigned status = !r ? 1 : ( bytes.empty() || bytes.size() > MAX_BYTES - out.size() - reserved ? 2 : 0 );
            Put32( out, status ); Put32( out, status == 0 ? bytes.size() : 0 );
            if ( status == 0 ) out.insert( out.end(), bytes.begin(), bytes.end() );
        }
        { std::lock_guard< std::mutex > lock( g_Mutex ); g_Binary[j.id] = std::move( out ); }
        return Result( j.id, "", "", true );
    }
    if ( j.op == "liveResultObject" )
    {
        Results *result = ResultsMgrSingleton::getInstance().FindResultsPtr( j.a );
        if ( !result ) return Result( j.id, "Unknown result ID", "" );
        vector< uint8_t > bytes = LiveBinaryObject( result );
        if ( bytes.empty() ) return Result( j.id, "", "null" );
        { std::lock_guard< std::mutex > lock( g_Mutex ); g_Binary[j.id] = std::move( bytes ); }
        return Result( j.id, "", "", true );
    }
    if ( j.op == "liveResultTree" )
    {
        if ( j.a.empty() || !ResultsMgrSingleton::getInstance().FindResultsPtr( j.a ) )
            return Result( j.id, "Unknown result ID", "" );
        std::set< string > seen;
        string objects;
        LiveTreeAppend( j.a, seen, objects );
        return Result( j.id, "", "{\"root\":" + Quote( j.a ) + ",\"objects\":[" + objects + "]}" );
    }
    if ( j.op == "liveResultsIds" )
        return Result( j.id, "", LiveStringArray( vsp::GetAllResultsIDs() ) );
    if ( j.op == "liveResultsNames" )
        return Result( j.id, "", LiveStringArray( vsp::GetAllResultsNames() ) );
    if ( j.op == "liveFindResultsId" )
    {
        // a = result name, value = index into results of that name.
        if ( j.a.empty() ) return Result( j.id, "Invalid result name", "" );
        if ( !std::isfinite( j.value ) || j.value < 0 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid result index", "" );
        const string id = vsp::FindResultsID( j.a, static_cast< int >( j.value ) );
        TakeErrors(); // A missing name/index queues a native error; return "" instead.
        return Result( j.id, "", Quote( id ) );
    }
    if ( j.op == "liveFindLatestResultsId" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid result name", "" );
        const string id = vsp::FindLatestResultsID( j.a );
        TakeErrors(); // No result of that name is reported as "" by this bridge.
        return Result( j.id, "", Quote( id ) );
    }
    if ( j.op == "liveNumResults" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid result name", "" );
        const int count = vsp::GetNumResults( j.a );
        string err = TakeErrors();
        return Result( j.id, err, std::to_string( count ) );
    }
    if ( j.op == "liveDeleteResult" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid result ID", "" );
        if ( !ResultsMgrSingleton::getInstance().FindResultsPtr( j.a ) )
            return Result( j.id, "", "null" ); // Unknown IDs are a no-op.
        vsp::DeleteResult( j.a );
        string err = TakeErrors();
        Watch( "Delete result", false );
        return Result( j.id, err, "null" );
    }
    if ( j.op == "liveDeleteAllResults" )
    {
        vsp::DeleteAllResults();
        string err = TakeErrors();
        Watch( "Delete all results", false );
        return Result( j.id, err, "null" );
    }
    if ( j.op == "liveResultName" || j.op == "liveResultNames" )
    {
        if ( j.a.empty() || !ResultsMgrSingleton::getInstance().FindResultsPtr( j.a ) )
            return Result( j.id, "Unknown result ID", "" );
        if ( j.op == "liveResultName" ) return Result( j.id, "", Quote( vsp::GetResultsName( j.a ) ) );
        return Result( j.id, "", LiveStringArray( vsp::GetAllDataNames( j.a ) ) );
    }
    if ( j.op == "liveResultNumData" || j.op == "liveResultType" )
    {
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid result field", "" );
        if ( j.op == "liveResultNumData" ) return Result( j.id, "", std::to_string( vsp::GetNumData( j.a, j.b ) ) );
        const int type = vsp::GetResultsType( j.a, j.b );
        if ( TakeParmErrors( true ) != "" ) return Result( j.id, "Unknown result field", "" );
        return Result( j.id, "", std::to_string( type ) );
    }
    if ( j.op == "liveResultShape" )
    {
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid result field", "" );
        const int index = static_cast< int >( j.value );
        const int type = vsp::GetResultsType( j.a, j.b );
        if ( TakeParmErrors( true ) != "" ) return Result( j.id, "Unknown result field", "" );
        size_t rows = 0, cols = 0, total = 0;
        if ( type == vsp::DOUBLE_MATRIX_DATA )
        {
            const auto m = vsp::GetDoubleMatResults( j.a, j.b, index );
            rows = m.size();
            for ( const auto &r : m ) { cols = std::max( cols, r.size() ); total += r.size(); }
        }
        else if ( type == vsp::INT_DATA ) total = vsp::GetIntResults( j.a, j.b, index ).size();
        else if ( type == vsp::DOUBLE_DATA ) total = vsp::GetDoubleResults( j.a, j.b, index ).size();
        else if ( type == vsp::STRING_DATA ) total = vsp::GetStringResults( j.a, j.b, index ).size();
        else if ( type == vsp::VEC3D_DATA ) total = vsp::GetVec3dResults( j.a, j.b, index ).size();
        if ( TakeParmErrors( true ) != "" ) return Result( j.id, "Invalid result field or index", "" );
        return Result( j.id, "", "{\"type\":" + std::to_string( type ) + ",\"rows\":" + std::to_string( rows ) +
                                 ",\"cols\":" + std::to_string( cols ) + ",\"total\":" + std::to_string( total ) + "}" );
    }
    if ( j.op == "liveResultBinaryField" )
    {
        Results *result = ResultsMgrSingleton::getInstance().FindResultsPtr( j.a );
        if ( !result ) return Result( j.id, "Unknown result ID", "" );
        if ( !std::isfinite( j.value ) || j.value < 0 || j.value > 2147483647 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid result index", "" );
        const size_t first = j.b.find( '\x1f' ), second = j.b.find( '\x1f', first == string::npos ? 0 : first + 1 );
        if ( first == string::npos || first == 0 || second == string::npos || j.b.find( '\x1f', second + 1 ) != string::npos )
            return Result( j.id, "Invalid binary chunk request", "" );
        auto parse = []( const string &s, size_t &n ) {
            if ( s.empty() ) return false;
            n = 0;
            for ( char c : s ) { if ( c < '0' || c > '9' || n > ( UINT32_MAX - ( c - '0' ) ) / 10 ) return false; n = n * 10 + ( c - '0' ); }
            return true;
        };
        size_t row, offset;
        if ( !parse( j.b.substr( first + 1, second - first - 1 ), row ) || !parse( j.b.substr( second + 1 ), offset ) )
            return Result( j.id, "Invalid binary chunk request", "" );
        const int index = static_cast< int >( j.value );
        NameValData *data = result->FindPtr( j.b.substr( 0, first ), index );
        vector< uint8_t > bytes = LiveBinaryField( data, row, offset );
        if ( bytes.empty() ) return Result( j.id, "Unsupported binary result field", "" );
        {
            std::lock_guard< std::mutex > lock( g_Mutex );
            g_Binary[j.id] = std::move( bytes );
        }
        return Result( j.id, "", "", true );
    }
    if ( j.op == "liveResultValues" )
    {
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid result field", "" );
        // "name" or "name<US>offset<US>limit": big fields are read in chunks.
        string field = j.b;
        size_t offset = 0, limit = 0;
        const size_t sep1 = field.find( '\x1f' );
        if ( sep1 != string::npos )
        {
            const size_t sep2 = field.find( '\x1f', sep1 + 1 );
            if ( sep2 == string::npos ) return Result( j.id, "Invalid result chunk", "" );
            offset = std::stoul( field.substr( sep1 + 1, sep2 - sep1 - 1 ) );
            limit = std::stoul( field.substr( sep2 + 1 ) );
            field = field.substr( 0, sep1 );
        }
        const int index = static_cast< int >( j.value );
        if ( index < 0 ) return Result( j.id, "Invalid result index", "" );
        const int type = vsp::GetResultsType( j.a, field );
        if ( TakeParmErrors( true ) != "" ) return Result( j.id, "Unknown result field", "" );
        auto slice = [&]( size_t n, size_t &from, size_t &count ) {
            from = 0; count = n;
            if ( limit )
            {
                from = std::min( offset, n );
                count = std::min( limit, n - from );
            }
            return true;
        };
        string value;
        if ( type == vsp::INT_DATA )
        {
            const auto all = vsp::GetIntResults( j.a, field, index );
            size_t from, count; slice( all.size(), from, count );
            string err;
            if ( !limit && LiveTooLarge( all.size(), err ) ) return Result( j.id, err, "" );
            const vector< int > v( all.begin() + from, all.begin() + from + count );
            value = LiveIntArray( v );
            if ( !limit ) value += "";
        }
        else if ( type == vsp::DOUBLE_DATA )
        {
            const auto all = vsp::GetDoubleResults( j.a, field, index );
            size_t from, count; slice( all.size(), from, count );
            string err;
            if ( !limit && LiveTooLarge( all.size(), err ) ) return Result( j.id, err, "" );
            const vector< double > v( all.begin() + from, all.begin() + from + count );
            value = LiveDoubleArray( v );
            if ( value.empty() && !v.empty() ) return Result( j.id, "Result field has a non-finite value or exceeds the transport", "" );
        }
        else if ( type == vsp::STRING_DATA )
        {
            const auto all = vsp::GetStringResults( j.a, field, index );
            size_t from, count; slice( all.size(), from, count );
            value = LiveStringArray( vector< string >( all.begin() + from, all.begin() + from + count ) );
        }
        else if ( type == vsp::DOUBLE_MATRIX_DATA )
        {
            size_t count = 0;
            value = LiveDoubleMatrix( vsp::GetDoubleMatResults( j.a, field, index ), count );
            if ( value.empty() ) return Result( j.id, "Invalid or oversized double matrix result", "" );
        }
        else if ( type == vsp::VEC3D_DATA )
        {
            const auto all = vsp::GetVec3dResults( j.a, field, index );
            size_t from, count; slice( all.size(), from, count );
            value = LiveVec3dArray( vector< vec3d >( all.begin() + from, all.begin() + from + count ) );
            if ( value.empty() && !all.empty() ) return Result( j.id, "Invalid vec3d result", "" );
        }
        else if ( type == vsp::INT_MATRIX_DATA )
        {
            string out = "[";
            const auto rows = ResultsMgrSingleton::getInstance().GetIntMatResults( j.a, j.b, index );
            for ( size_t i = 0; i < rows.size(); ++i ) out += ( i ? "," : "" ) + IntArrayJson( rows[i] );
            value = out + "]";
        }
        else return Result( j.id, "Unsupported result type", "" );
        if ( TakeParmErrors( true ) != "" ) return Result( j.id, "Invalid result field or index", "" );
        return Result( j.id, "", "{\"type\":" + std::to_string( type ) + ",\"value\":" + value + "}" );
    }
    if ( j.op == "liveParmGet" || j.op == "liveParmSet" )
    {
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid parameter name", "" );
        const string group = j.b.substr( 0, sep ), name = j.b.substr( sep + 1 );
        const double before = vsp::GetParmVal( j.a, name, group );
        const string readErr = TakeParmErrors( true );
        if ( !readErr.empty() ) return Result( j.id, "GetParmVal(" + group + "/" + name + "): " + readErr, "" );
        if ( j.op == "liveParmGet" ) return Result( j.id, "", Num( before ) );
        const double actual = vsp::SetParmVal( j.a, name, group, j.value );
        const string writeErr = TakeParmErrors( true );
        if ( !writeErr.empty() ) return Result( j.id, "SetParmVal(" + group + "/" + name + "): " + writeErr, "" );
        return Result( j.id, "", Num( actual ) );
    }
    // ---- Signature-driven generic API bridge -------------------------------
    // One line per native function lives in live_api_table.inc. The caller sends
    // the argument shape so this switch can unpack without a per-function branch.
    if ( j.op == "liveApi" )
    {
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid API call", "" );
        const string shape = j.b.substr( 0, sep );
        vector< string > items;
        if ( !live_packet( j.b.substr( sep + 1 ), items ) ) return Result( j.id, "Invalid API arguments", "" );
        auto need = [ & ]( size_t count ) { return items.size() == count; };
        auto as_int = [ & ]( size_t i, int &out )
        {
            char *end = nullptr;
            const long value = std::strtol( items[i].c_str(), &end, 10 );
            if ( items[i].empty() || end != items[i].c_str() + items[i].size() ||
                 value < -2147483648L || value > 2147483647L ) return false;
            out = static_cast< int >( value );
            return true;
        };
        auto as_bool = [ & ]( size_t i, bool &out )
        {
            if ( items[i] == "1" ) { out = true; return true; }
            if ( items[i] == "0" ) { out = false; return true; }
            return false;
        };
        auto as_double = [ & ]( size_t i, double &out )
        {
            char *end = nullptr;
            out = std::strtod( items[i].c_str(), &end );
            return !items[i].empty() && end == items[i].c_str() + items[i].size() && std::isfinite( out );
        };
        auto as_vec3d = [ & ]( size_t i, vec3d &out )
        {
            const size_t c1 = items[i].find( ',' );
            if ( c1 == string::npos ) return false;
            const size_t c2 = items[i].find( ',', c1 + 1 );
            if ( c2 == string::npos || items[i].find( ',', c2 + 1 ) != string::npos ) return false;
            const string xs = items[i].substr( 0, c1 ), ys = items[i].substr( c1 + 1, c2 - c1 - 1 ), zs = items[i].substr( c2 + 1 );
            char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
            const double x = std::strtod( xs.c_str(), &e1 ), y = std::strtod( ys.c_str(), &e2 ), z = std::strtod( zs.c_str(), &e3 );
            if ( xs.empty() || ys.empty() || zs.empty() || *e1 || *e2 || *e3 ||
                 !std::isfinite( x ) || !std::isfinite( y ) || !std::isfinite( z ) ) return false;
            out = vec3d( x, y, z );
            return true;
        };
        auto missing = [ & ]() { return Result( j.id, "Unknown API function or wrong arguments: " + j.a, "" ); };
        // Vector arguments ride in one item: entries separated by '\n', each
        // entry holding its components separated by ','.
        auto as_vec3d_list = [ & ]( const string &text, vector< vec3d > &out )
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
        };
        auto as_double_list = [ & ]( const string &text, vector< double > &out )
        {
            out.clear();
            size_t pos = 0;
            while ( pos <= text.size() )
            {
                const size_t nl = text.find( '\n', pos );
                const string entry = text.substr( pos, nl == string::npos ? string::npos : nl - pos );
                if ( !entry.empty() )
                {
                    char *end = nullptr;
                    const double value = std::strtod( entry.c_str(), &end );
                    if ( end != entry.c_str() + entry.size() || !std::isfinite( value ) ) return false;
                    out.push_back( value );
                }
                if ( nl == string::npos ) break;
                pos = nl + 1;
            }
            return true;
        };
        auto call_void_string = [ & ]( const std::map< string, std::function< void( const string & ) > > &table )
        {
            const auto it = table.find( j.a );
            if ( it == table.end() ) return false;
            it->second( items[0] );
            return true;
        };
        auto call_void_string_string = [ & ]( const std::map< string, std::function< void( const string &, const string & ) > > &table )
        {
            const auto it = table.find( j.a );
            if ( it == table.end() ) return false;
            it->second( items[0], items[1] );
            return true;
        };

        if ( shape == "s" || shape == "S" || shape == "I" || shape == "B" )
        {
            if ( !need( 1 ) ) return missing();
            if ( shape == "s" )
            {
                if ( !call_void_string( kApi_s ) ) return missing();
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "S" )
            {
                const auto it = kApi_S.find( j.a );
                if ( it == kApi_S.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0] ) ) );
            }
            if ( shape == "I" )
            {
                const auto it = kApi_I.find( j.a );
                if ( it == kApi_I.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0] ) ) );
            }
            const auto it = kApi_B.find( j.a );
            if ( it == kApi_B.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second( items[0] ) ? "true" : "false" );
        }
        if ( shape == "v" || shape == "V0" || shape == "I0" || shape == "S0" || shape == "B0" )
        {
            if ( !need( 0 ) ) return missing();
            if ( shape == "v" )
            {
                const auto it = kApi_v.find( j.a );
                if ( it == kApi_v.end() ) return missing();
                it->second();
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "V0" )
            {
                const auto it = kApi_V0.find( j.a );
                if ( it == kApi_V0.end() ) return missing();
                return Result( j.id, TakeErrors(), LiveStringArray( it->second() ) );
            }
            if ( shape == "I0" )
            {
                const auto it = kApi_I0.find( j.a );
                if ( it == kApi_I0.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second() ) );
            }
            if ( shape == "S0" )
            {
                const auto it = kApi_S0.find( j.a );
                if ( it == kApi_S0.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second() ) );
            }
            const auto it = kApi_B0.find( j.a );
            if ( it == kApi_B0.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second() ? "true" : "false" );
        }
        if ( shape == "D0" )
        {
            if ( !need( 0 ) ) return missing();
            const auto it = kApi_D0.find( j.a );
            if ( it == kApi_D0.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second() ) );
        }
        if ( shape == "d" || shape == "I1" || shape == "D1" || shape == "Dd" || shape == "Ddd" )
        {
            if ( !need( shape == "Ddd" ? 2 : 1 ) ) return missing();
            double a = 0;
            if ( !as_double( 0, a ) ) return Result( j.id, "Invalid numeric argument", "" );
            if ( shape == "d" )
            {
                const auto it = kApi_d.find( j.a );
                if ( it == kApi_d.end() ) return missing();
                it->second( a );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "I1" )
            {
                if ( std::floor( a ) != a || a < -2147483648.0 || a > 2147483647.0 ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_I1.find( j.a );
                if ( it == kApi_I1.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( static_cast< int >( a ) ) ) );
            }
            if ( shape == "D1" )
            {
                if ( std::floor( a ) != a || a < -2147483648.0 || a > 2147483647.0 ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_D1.find( j.a );
                if ( it == kApi_D1.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( static_cast< int >( a ) ) ) );
            }
            if ( shape == "Dd" )
            {
                const auto it = kApi_Dd.find( j.a );
                if ( it == kApi_Dd.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( a ) ) );
            }
            double b = 0;
            if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_Ddd.find( j.a );
            if ( it == kApi_Ddd.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( a, b ) ) );
        }
        if ( shape == "Vint" )
        {
            if ( !need( 1 ) ) return missing();
            const auto it = kApi_Vint.find( j.a );
            if ( it == kApi_Vint.end() ) return missing();
            const vector< int > values = it->second( items[0] );
            string out = "[";
            for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + std::to_string( values[i] );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "Ev" || shape == "EvI" )
        {
            if ( shape == "Ev" ? !need( 1 ) : !need( 2 ) ) return missing();
            vector< vec3d > values;
            if ( shape == "Ev" )
            {
                const auto it = kApi_Ev.find( j.a );
                if ( it == kApi_Ev.end() ) return missing();
                values = it->second( items[0] );
            }
            else
            {
                int b;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_EvI.find( j.a );
                if ( it == kApi_EvI.end() ) return missing();
                values = it->second( items[0], b );
            }
            const string out = LiveVec3dArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "siii" || shape == "siiii" )
        {
            const size_t count = shape == "siii" ? 4u : 5u;
            if ( !need( count ) ) return missing();
            int numbers[4] = { 0, 0, 0, 0 };
            for ( size_t i = 1; i < count; ++i )
                if ( !as_int( i, numbers[i - 1] ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siii" )
            {
                const auto it = kApi_siii.find( j.a );
                if ( it == kApi_siii.end() ) return missing();
                it->second( items[0], numbers[0], numbers[1], numbers[2] );
            }
            else
            {
                const auto it = kApi_siiii.find( j.a );
                if ( it == kApi_siiii.end() ) return missing();
                it->second( items[0], numbers[0], numbers[1], numbers[2], numbers[3] );
            }
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sbi" || shape == "siiS" )
        {
            if ( !need( 3 ) ) return missing();
            int c;
            if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "sbi" )
            {
                bool b;
                if ( !as_bool( 1, b ) ) return Result( j.id, "Invalid boolean argument", "" );
                const auto it = kApi_sbi.find( j.a );
                if ( it == kApi_sbi.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c ) ) );
            }
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_siiS.find( j.a );
            if ( it == kApi_siiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], b, c ) ) );
        }
        if ( shape == "sv" || shape == "sL" || shape == "sidd" || shape == "ssi" || shape == "iss" )
        {
            if ( shape == "sv" || shape == "sidd" )
            {
                if ( !need( shape == "sv" ? 2 : 4 ) ) return missing();
            }
            else if ( !need( 3 ) ) return missing();
            if ( shape == "sv" )
            {
                vector< vec3d > points;
                if ( !as_vec3d_list( items[1], points ) ) return Result( j.id, "Invalid point list", "" );
                const auto it = kApi_sv.find( j.a );
                if ( it == kApi_sv.end() ) return missing();
                it->second( items[0], points );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "sL" )
            {
                int b;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                vector< double > values;
                if ( !as_double_list( items[2], values ) ) return Result( j.id, "Invalid number list", "" );
                const auto it = kApi_sL.find( j.a );
                if ( it == kApi_sL.end() ) return missing();
                it->second( items[0], b, values );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "sidd" )
            {
                int b;
                double c, d;
                if ( !as_int( 1, b ) || !as_double( 2, c ) || !as_double( 3, d ) ) return Result( j.id, "Invalid argument", "" );
                const auto it = kApi_sidd.find( j.a );
                if ( it == kApi_sidd.end() ) return missing();
                it->second( items[0], b, c, d );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "ssi" )
            {
                int c;
                if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_ssi.find( j.a );
                if ( it == kApi_ssi.end() ) return missing();
                it->second( items[0], items[1], c );
                return Result( j.id, TakeErrors(), "null" );
            }
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_iss.find( j.a );
            if ( it == kApi_iss.end() ) return missing();
            it->second( a, items[1], items[2] );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Ed" )
        {
            if ( !need( 2 ) ) return missing();
            double b;
            if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_Ed.find( j.a );
            if ( it == kApi_Ed.end() ) return missing();
            const vec3d v = it->second( items[0], b );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "L" || shape == "Li" )
        {
            if ( shape == "L" )
            {
                if ( !need( 1 ) ) return missing();
                const auto it = kApi_L.find( j.a );
                if ( it == kApi_L.end() ) return missing();
                return Result( j.id, TakeErrors(), LiveDoubleArray( it->second( items[0] ) ) );
            }
            if ( !need( 2 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_Li.find( j.a );
            if ( it == kApi_Li.end() ) return missing();
            return Result( j.id, TakeErrors(), LiveDoubleArray( it->second( items[0], b ) ) );
        }
        if ( shape == "E" )
        {
            if ( !need( 1 ) ) return missing();
            const auto it = kApi_E.find( j.a );
            if ( it == kApi_E.end() ) return missing();
            const vec3d v = it->second( items[0] );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "sdd" )
        {
            if ( !need( 3 ) ) return missing();
            double b, c;
            if ( !as_double( 1, b ) || !as_double( 2, c ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_sdd.find( j.a );
            if ( it == kApi_sdd.end() ) return missing();
            it->second( items[0], b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Vs" )
        {
            if ( !need( 1 ) ) return missing();
            const auto it = kApi_Vs.find( j.a );
            if ( it == kApi_Vs.end() ) return missing();
            return Result( j.id, TakeErrors(), LiveStringArray( it->second( items[0] ) ) );
        }
        if ( shape == "ss" || shape == "SS" )
        {
            if ( !need( 2 ) ) return missing();
            if ( shape == "ss" )
            {
                if ( !call_void_string_string( kApi_ss ) ) return missing();
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_SS.find( j.a );
            if ( it == kApi_SS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1] ) ) );
        }
        if ( shape == "i" || shape == "N" || shape == "Vi" )
        {
            if ( !need( 1 ) ) return missing();
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "i" )
            {
                const auto it = kApi_i.find( j.a );
                if ( it == kApi_i.end() ) return missing();
                it->second( a );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "N" )
            {
                const auto it = kApi_N.find( j.a );
                if ( it == kApi_N.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( a ) ) );
            }
            const auto it = kApi_Vi.find( j.a );
            if ( it == kApi_Vi.end() ) return missing();
            return Result( j.id, TakeErrors(), LiveStringArray( it->second( a ) ) );
        }
        if ( shape == "n" || shape == "Ii" )
        {
            if ( !need( 2 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "n" )
            {
                const auto it = kApi_n.find( j.a );
                if ( it == kApi_n.end() ) return missing();
                it->second( items[0], b );
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_Ii.find( j.a );
            if ( it == kApi_Ii.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b ) ) );
        }
        if ( shape == "Si" )
        {
            if ( !need( 2 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_Si.find( j.a );
            if ( it == kApi_Si.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], b ) ) );
        }
        if ( shape == "sb" || shape == "sd" )
        {
            if ( !need( 2 ) ) return missing();
            if ( shape == "sb" )
            {
                bool b;
                if ( !as_bool( 1, b ) ) return Result( j.id, "Invalid boolean argument", "" );
                const auto it = kApi_sb.find( j.a );
                if ( it == kApi_sb.end() ) return missing();
                it->second( items[0], b );
                return Result( j.id, TakeErrors(), "null" );
            }
            double b;
            if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_sd.find( j.a );
            if ( it == kApi_sd.end() ) return missing();
            it->second( items[0], b );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ns" )
        {
            if ( !need( 2 ) ) return missing();
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_ns.find( j.a );
            if ( it == kApi_ns.end() ) return missing();
            it->second( a, items[1] );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "nn" || shape == "ib" )
        {
            if ( !need( 2 ) ) return missing();
            int a;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "nn" )
            {
                int b;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_nn.find( j.a );
                if ( it == kApi_nn.end() ) return missing();
                it->second( a, b );
                return Result( j.id, TakeErrors(), "null" );
            }
            bool b;
            if ( !as_bool( 1, b ) ) return Result( j.id, "Invalid boolean argument", "" );
            const auto it = kApi_ib.find( j.a );
            if ( it == kApi_ib.end() ) return missing();
            it->second( a, b );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sis" || shape == "sii" )
        {
            if ( !need( 3 ) ) return missing();
            int b;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "sis" )
            {
                const auto it = kApi_sis.find( j.a );
                if ( it == kApi_sis.end() ) return missing();
                it->second( items[0], b, items[2] );
                return Result( j.id, TakeErrors(), "null" );
            }
            int c;
            if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sii.find( j.a );
            if ( it == kApi_sii.end() ) return missing();
            it->second( items[0], b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "b" )
        {
            if ( !need( 1 ) ) return missing();
            bool a;
            if ( !as_bool( 0, a ) ) return Result( j.id, "Invalid boolean argument", "" );
            const auto it = kApi_b.find( j.a );
            if ( it == kApi_b.end() ) return missing();
            it->second( a );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ddd" )
        {
            if ( !need( 3 ) ) return missing();
            double a = 0, b = 0, c = 0;
            if ( !as_double( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) )
                return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_ddd.find( j.a );
            if ( it == kApi_ddd.end() ) return missing();
            it->second( a, b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "iii" || shape == "iiiS" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0, b = 0, c = 0;
            if ( !as_int( 0, a ) || !as_int( 1, b ) || !as_int( 2, c ) )
                return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "iii" )
            {
                const auto it = kApi_iii.find( j.a );
                if ( it == kApi_iii.end() ) return missing();
                it->second( a, b, c );
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_iiiS.find( j.a );
            if ( it == kApi_iiiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, b, c ) ) );
        }
        if ( shape == "ibi" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0, c = 0;
            bool b = false;
            if ( !as_int( 0, a ) || !as_bool( 1, b ) || !as_int( 2, c ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_ibi.find( j.a );
            if ( it == kApi_ibi.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, b, c ) ) );
        }
        if ( shape == "id" || shape == "iddd" || shape == "iE" || shape == "iEddddb" )
        {
            const size_t count = shape == "id" ? 2 : ( shape == "iddd" ? 4 : ( shape == "iE" ? 2 : 7 ) );
            if ( !need( count ) ) return missing();
            int a = 0;
            double d1 = 0, d2 = 0, d3 = 0, d4 = 0;
            vec3d v;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "id" )
            {
                if ( !as_double( 1, d1 ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_id.find( j.a );
                if ( it == kApi_id.end() ) return missing();
                it->second( a, d1 );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "iddd" )
            {
                if ( !as_double( 1, d1 ) || !as_double( 2, d2 ) || !as_double( 3, d3 ) )
                    return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_iddd.find( j.a );
                if ( it == kApi_iddd.end() ) return missing();
                it->second( a, d1, d2, d3 );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( !as_vec3d( 1, v ) ) return Result( j.id, "Invalid vec3d argument", "" );
            if ( shape == "iE" )
            {
                const auto it = kApi_iE.find( j.a );
                if ( it == kApi_iE.end() ) return missing();
                it->second( a, v );
                return Result( j.id, TakeErrors(), "null" );
            }
            bool scale_translations = false;
            if ( !as_double( 2, d1 ) || !as_double( 3, d2 ) || !as_double( 4, d3 ) ||
                 !as_double( 5, d4 ) || !as_bool( 6, scale_translations ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_iEddddb.find( j.a );
            if ( it == kApi_iEddddb.end() ) return missing();
            it->second( a, v, d1, d2, d3, d4, scale_translations );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ssiS" || shape == "sisiS" || shape == "sssiS" )
        {
            const size_t count = shape == "ssiS" ? 3 : 4;
            if ( !need( count ) ) return missing();
            int number = 0;
            if ( shape == "ssiS" )
            {
                if ( !as_int( 2, number ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_ssiS.find( j.a );
                if ( it == kApi_ssiS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1], number ) ) );
            }
            if ( shape == "sisiS" )
            {
                if ( !as_int( 1, number ) ) return Result( j.id, "Invalid integer argument", "" );
                int d = 0;
                if ( !as_int( 3, d ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_sisiS.find( j.a );
                if ( it == kApi_sisiS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0], number, items[2], d ) ) );
            }
            if ( !as_int( 3, number ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sssiS.find( j.a );
            if ( it == kApi_sssiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1], items[2], number ) ) );
        }
        if ( shape == "siiI" || shape == "ssiI" || shape == "siiE" || shape == "ssiE" )
        {
            if ( !need( 3 ) ) return missing();
            int c = 0;
            if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siiI" || shape == "siiE" )
            {
                int b = 0;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                if ( shape == "siiI" )
                {
                    const auto it = kApi_siiI.find( j.a );
                    if ( it == kApi_siiI.end() ) return missing();
                    return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c ) ) );
                }
                const auto it = kApi_siiE.find( j.a );
                if ( it == kApi_siiE.end() ) return missing();
                const vec3d v = it->second( items[0], b, c );
                return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
            }
            if ( shape == "ssiI" )
            {
                const auto it = kApi_ssiI.find( j.a );
                if ( it == kApi_ssiI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], items[1], c ) ) );
            }
            const auto it = kApi_ssiE.find( j.a );
            if ( it == kApi_ssiE.end() ) return missing();
            const vec3d v = it->second( items[0], items[1], c );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "siEiidd" )
        {
            if ( !need( 7 ) ) return missing();
            int b = 0, d = 0, e = 0;
            double f = 0, g = 0;
            vec3d c;
            if ( !as_int( 1, b ) || !as_vec3d( 2, c ) || !as_int( 3, d ) || !as_int( 4, e ) ||
                 !as_double( 5, f ) || !as_double( 6, g ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_siEiidd.find( j.a );
            if ( it == kApi_siEiidd.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c, d, e, f, g ) ) );
        }
        if ( shape == "siEdI" || shape == "siEddI" )
        {
            if ( shape == "siEdI" ? !need( 4 ) : !need( 5 ) ) return missing();
            int b = 0;
            double d = 0, e = 0;
            vec3d c;
            if ( !as_int( 1, b ) || !as_vec3d( 2, c ) || !as_double( 3, d ) )
                return Result( j.id, "Invalid argument", "" );
            if ( shape == "siEdI" )
            {
                const auto it = kApi_siEdI.find( j.a );
                if ( it == kApi_siEdI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c, d ) ) );
            }
            if ( !as_double( 4, e ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_siEddI.find( j.a );
            if ( it == kApi_siEddI.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, c, d, e ) ) );
        }
        if ( shape == "sivd" || shape == "sivL" || shape == "sivdd" || shape == "sivLL" )
        {
            const bool two_values = shape == "sivdd" || shape == "sivLL";
            const size_t count = two_values ? 5 : ( shape == "sivL" ? 4 : ( shape == "sivd" ? 4 : 4 ) );
            if ( !need( count ) ) return missing();
            int b = 0;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            vector< vec3d > points;
            if ( !as_vec3d_list( items[2], points ) ) return Result( j.id, "Invalid point list", "" );
            double d = 0, e = 0;
            vector< double > first, second;
            if ( shape == "sivd" || shape == "sivdd" )
            {
                if ( !as_double( 3, d ) ) return Result( j.id, "Invalid numeric argument", "" );
                if ( two_values && !as_double( 4, e ) ) return Result( j.id, "Invalid numeric argument", "" );
            }
            else
            {
                if ( !as_double_list( items[3], first ) ) return Result( j.id, "Invalid numeric list", "" );
                if ( shape == "sivLL" && !as_double_list( items[4], second ) )
                    return Result( j.id, "Invalid numeric list", "" );
            }
            if ( shape == "sivd" )
            {
                const auto it = kApi_sivd.find( j.a );
                if ( it == kApi_sivd.end() ) return missing();
                it->second( items[0], b, points, d );
            }
            else if ( shape == "sivL" )
            {
                const auto it = kApi_sivL.find( j.a );
                if ( it == kApi_sivL.end() ) return missing();
                it->second( items[0], b, points, first );
            }
            else if ( shape == "sivdd" )
            {
                const auto it = kApi_sivdd.find( j.a );
                if ( it == kApi_sivdd.end() ) return missing();
                it->second( items[0], b, points, d, e );
            }
            else
            {
                const auto it = kApi_sivLL.find( j.a );
                if ( it == kApi_sivLL.end() ) return missing();
                it->second( items[0], b, points, first, second );
            }
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "nnI" )
        {
            if ( !need( 2 ) ) return missing();
            int a = 0, b = 0;
            if ( !as_int( 0, a ) || !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_nnI.find( j.a );
            if ( it == kApi_nnI.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( a, b ) ) );
        }
        if ( shape == "idd" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0;
            double b = 0, c = 0;
            if ( !as_int( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_idd.find( j.a );
            if ( it == kApi_idd.end() ) return missing();
            it->second( a, b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "iEv" )
        {
            if ( !need( 1 ) ) return missing();
            int a = 0;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_iEv.find( j.a );
            if ( it == kApi_iEv.end() ) return missing();
            const vec3d v = it->second( a );
            return Result( j.id, TakeErrors(), "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
        }
        if ( shape == "isidddd" )
        {
            if ( !need( 7 ) ) return missing();
            int a = 0, c = 0;
            double d = 0, e = 0, f = 0, g = 0;
            if ( !as_int( 0, a ) || !as_int( 2, c ) || !as_double( 3, d ) || !as_double( 4, e ) ||
                 !as_double( 5, f ) || !as_double( 6, g ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_isidddd.find( j.a );
            if ( it == kApi_isidddd.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, items[1], c, d, e, f, g ) ) );
        }
        if ( shape == "Vii" )
        {
            if ( !need( 2 ) ) return missing();
            vector< int > ids;
            size_t pos = 0;
            const string &text = items[0];
            while ( pos <= text.size() )
            {
                const size_t nl = text.find( '\n', pos );
                const string entry = text.substr( pos, nl == string::npos ? string::npos : nl - pos );
                if ( !entry.empty() )
                {
                    char *end = nullptr;
                    const long value = std::strtol( entry.c_str(), &end, 10 );
                    if ( end != entry.c_str() + entry.size() || value < -2147483648L || value > 2147483647L )
                        return Result( j.id, "Invalid index list", "" );
                    ids.push_back( static_cast< int >( value ) );
                }
                if ( nl == string::npos ) break;
                pos = nl + 1;
            }
            int group = 0;
            if ( !as_int( 1, group ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_Vii.find( j.a );
            if ( it == kApi_Vii.end() ) return missing();
            it->second( ids, group );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Vint0" )
        {
            if ( !need( 0 ) ) return missing();
            const auto it = kApi_Vint0.find( j.a );
            if ( it == kApi_Vint0.end() ) return missing();
            const vector< int > values = it->second();
            string out = "[";
            for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + std::to_string( values[i] );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "sivB" )
        {
            if ( !need( 3 ) ) return missing();
            int b = 0;
            vector< vec3d > points;
            if ( !as_int( 1, b ) || !as_vec3d_list( items[2], points ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sivB.find( j.a );
            if ( it == kApi_sivB.end() ) return missing();
            const vector< bool > flags = it->second( items[0], b, points );
            string out = "[";
            for ( size_t i = 0; i < flags.size(); ++i ) out += ( i ? "," : "" ) + string( flags[i] ? "true" : "false" );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "EEii" )
        {
            if ( !need( 4 ) ) return missing();
            vec3d a, b;
            int c = 0, d = 0;
            if ( !as_vec3d( 0, a ) || !as_vec3d( 1, b ) || !as_int( 2, c ) || !as_int( 3, d ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_EEii.find( j.a );
            if ( it == kApi_EEii.end() ) return missing();
            const vector< vec3d > points = it->second( a, b, c, d );
            const string out = LiveVec3dArray( points );
            if ( out.empty() && !points.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "vEE" )
        {
            if ( !need( 3 ) ) return missing();
            vector< vec3d > points;
            vec3d b, c;
            if ( !as_vec3d_list( items[0], points ) || !as_vec3d( 1, b ) || !as_vec3d( 2, c ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_vEE.find( j.a );
            if ( it == kApi_vEE.end() ) return missing();
            const vector< double > values = it->second( points, b, c );
            const string out = LiveDoubleArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "EiD" )
        {
            if ( !need( 2 ) ) return missing();
            vec3d a;
            int b = 0;
            if ( !as_vec3d( 0, a ) || !as_int( 1, b ) ) return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_EiD.find( j.a );
            if ( it == kApi_EiD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( a, b ) ) );
        }
        if ( shape == "ddddv" )
        {
            if ( !need( 5 ) ) return missing();
            double a = 0, b = 0, c = 0, d = 0;
            vector< vec3d > points;
            if ( !as_double( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) || !as_double( 3, d ) ||
                 !as_vec3d_list( items[4], points ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_ddddv.find( j.a );
            if ( it == kApi_ddddv.end() ) return missing();
            const vector< double > values = it->second( a, b, c, d, points );
            const string out = LiveDoubleArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "siLLL" || shape == "siiLL" )
        {
            if ( !need( 5 ) ) return missing();
            int b = 0, c = 0;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            vector< double > first, second;
            if ( shape == "siLLL" )
            {
                vector< double > third;
                if ( !as_double_list( items[2], first ) || !as_double_list( items[3], second ) ||
                     !as_double_list( items[4], third ) )
                    return Result( j.id, "Invalid numeric list", "" );
                const auto it = kApi_siLLL.find( j.a );
                if ( it == kApi_siLLL.end() ) return missing();
                const vector< vec3d > points = it->second( items[0], b, first, second, third );
                const string out = LiveVec3dArray( points );
                if ( out.empty() && !points.empty() ) return Result( j.id, "Non-finite vector result", "" );
                return Result( j.id, TakeErrors(), out );
            }
            if ( !as_int( 2, c ) || c < 0 ) return Result( j.id, "Invalid integer argument", "" );
            if ( !as_double_list( items[3], first ) || !as_double_list( items[4], second ) )
                return Result( j.id, "Invalid numeric list", "" );
            const auto it = kApi_siiLL.find( j.a );
            if ( it == kApi_siiLL.end() ) return missing();
            const vector< vec3d > points = it->second( items[0], b, c, first, second );
            const string out = LiveVec3dArray( points );
            if ( out.empty() && !points.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "siLLi" )
        {
            if ( !need( 5 ) ) return missing();
            int b = 0, e = 0;
            vector< double > first, second;
            if ( !as_int( 1, b ) || !as_double_list( items[2], first ) ||
                 !as_double_list( items[3], second ) || !as_int( 4, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_siLLi.find( j.a );
            if ( it == kApi_siLLi.end() ) return missing();
            it->second( items[0], b, first, second, e );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ssd" )
        {
            if ( !need( 3 ) ) return missing();
            double c = 0;
            if ( !as_double( 2, c ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_ssd.find( j.a );
            if ( it == kApi_ssd.end() ) return missing();
            it->second( items[0], items[1], c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "ssI" || shape == "ssB" )
        {
            if ( !need( 2 ) ) return missing();
            if ( shape == "ssI" )
            {
                const auto it = kApi_ssI.find( j.a );
                if ( it == kApi_ssI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], items[1] ) ) );
            }
            const auto it = kApi_ssB.find( j.a );
            if ( it == kApi_ssB.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second( items[0], items[1] ) ? "true" : "false" );
        }
        if ( shape == "iB" )
        {
            if ( !need( 1 ) ) return missing();
            int a = 0;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_iB.find( j.a );
            if ( it == kApi_iB.end() ) return missing();
            return Result( j.id, TakeErrors(), it->second( a ) ? "true" : "false" );
        }
        if ( shape == "iVint" || shape == "siVint" )
        {
            if ( shape == "iVint" ? !need( 1 ) : !need( 2 ) ) return missing();
            vector< int > values;
            if ( shape == "iVint" )
            {
                int a = 0;
                if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_iVint.find( j.a );
                if ( it == kApi_iVint.end() ) return missing();
                values = it->second( a );
            }
            else
            {
                int b = 0;
                if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_siVint.find( j.a );
                if ( it == kApi_siVint.end() ) return missing();
                values = it->second( items[0], b );
            }
            string out = "[";
            for ( size_t i = 0; i < values.size(); ++i ) out += ( i ? "," : "" ) + std::to_string( values[i] );
            return Result( j.id, TakeErrors(), out + "]" );
        }
        if ( shape == "sddS" || shape == "idS" || shape == "sdI" || shape == "sidI" )
        {
            double number = 0;
            if ( shape == "sddS" )
            {
                if ( !need( 3 ) ) return missing();
                double b = 0, c = 0;
                if ( !as_double( 1, b ) || !as_double( 2, c ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_sddS.find( j.a );
                if ( it == kApi_sddS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( items[0], b, c ) ) );
            }
            if ( shape == "idS" )
            {
                if ( !need( 2 ) ) return missing();
                int a = 0;
                if ( !as_int( 0, a ) || !as_double( 1, number ) ) return Result( j.id, "Invalid argument", "" );
                const auto it = kApi_idS.find( j.a );
                if ( it == kApi_idS.end() ) return missing();
                return Result( j.id, TakeErrors(), Quote( it->second( a, number ) ) );
            }
            if ( shape == "sdI" )
            {
                if ( !need( 2 ) ) return missing();
                if ( !as_double( 1, number ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_sdI.find( j.a );
                if ( it == kApi_sdI.end() ) return missing();
                return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], number ) ) );
            }
            if ( !need( 3 ) ) return missing();
            int b = 0;
            if ( !as_int( 1, b ) || !as_double( 2, number ) ) return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sidI.find( j.a );
            if ( it == kApi_sidI.end() ) return missing();
            return Result( j.id, TakeErrors(), std::to_string( it->second( items[0], b, number ) ) );
        }
        if ( shape == "issS" )
        {
            if ( !need( 3 ) ) return missing();
            int a = 0;
            if ( !as_int( 0, a ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_issS.find( j.a );
            if ( it == kApi_issS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, items[1], items[2] ) ) );
        }
        if ( shape == "isi" || shape == "ssii" )
        {
            if ( !need( shape == "isi" ? 3 : 4 ) ) return missing();
            if ( shape == "isi" )
            {
                int a = 0, c = 0;
                if ( !as_int( 0, a ) || !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_isi.find( j.a );
                if ( it == kApi_isi.end() ) return missing();
                it->second( a, items[1], c );
                return Result( j.id, TakeErrors(), "null" );
            }
            int c = 0, d = 0;
            if ( !as_int( 2, c ) || !as_int( 3, d ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_ssii.find( j.a );
            if ( it == kApi_ssii.end() ) return missing();
            it->second( items[0], items[1], c, d );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sibsD" || shape == "sdbibsD" )
        {
            if ( shape == "sibsD" )
            {
                if ( !need( 4 ) ) return missing();
                int b = 0;
                bool c = false;
                if ( !as_int( 1, b ) || !as_bool( 2, c ) ) return Result( j.id, "Invalid argument", "" );
                const auto it = kApi_sibsD.find( j.a );
                if ( it == kApi_sibsD.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( items[0], b, c, items[3] ) ) );
            }
            if ( !need( 6 ) ) return missing();
            double b = 0;
            bool c = false, e = false;
            int d = 0;
            if ( !as_double( 1, b ) || !as_bool( 2, c ) || !as_int( 3, d ) || !as_bool( 4, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sdbibsD.find( j.a );
            if ( it == kApi_sdbibsD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( items[0], b, c, d, e, items[5] ) ) );
        }
        if ( shape == "sssd" || shape == "sssD" )
        {
            if ( shape == "sssd" )
            {
                if ( !need( 4 ) ) return missing();
                double d = 0;
                if ( !as_double( 3, d ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_sssd.find( j.a );
                if ( it == kApi_sssd.end() ) return missing();
                it->second( items[0], items[1], items[2], d );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( !need( 3 ) ) return missing();
            const auto it = kApi_sssD.find( j.a );
            if ( it == kApi_sssD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( items[0], items[1], items[2] ) ) );
        }
        if ( shape == "svL" )
        {
            if ( !need( 2 ) ) return missing();
            vector< double > values;
            if ( !as_double_list( items[1], values ) ) return Result( j.id, "Invalid numeric list", "" );
            const auto it = kApi_svL.find( j.a );
            if ( it == kApi_svL.end() ) return missing();
            it->second( items[0], values );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sEEEEdd" )
        {
            if ( !need( 7 ) ) return missing();
            vec3d b, c, d, e;
            double f = 0, g = 0;
            if ( !as_vec3d( 1, b ) || !as_vec3d( 2, c ) || !as_vec3d( 3, d ) || !as_vec3d( 4, e ) ||
                 !as_double( 5, f ) || !as_double( 6, g ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sEEEEdd.find( j.a );
            if ( it == kApi_sEEEEdd.end() ) return missing();
            it->second( items[0], b, c, d, e, f, g );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "siibb" )
        {
            if ( !need( 5 ) ) return missing();
            int b = 0, c = 0;
            bool d = false, e = false;
            if ( !as_int( 1, b ) || !as_int( 2, c ) || !as_bool( 3, d ) || !as_bool( 4, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_siibb.find( j.a );
            if ( it == kApi_siibb.end() ) return missing();
            it->second( items[0], b, c, d, e );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sss" )
        {
            if ( !need( 3 ) ) return missing();
            const auto it = kApi_sss.find( j.a );
            if ( it == kApi_sss.end() ) return missing();
            it->second( items[0], items[1], items[2] );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "siis" || shape == "siid" )
        {
            if ( !need( 4 ) ) return missing();
            int b = 0, c = 0;
            if ( !as_int( 1, b ) || !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siis" )
            {
                const auto it = kApi_siis.find( j.a );
                if ( it == kApi_siis.end() ) return missing();
                it->second( items[0], b, c, items[3] );
                return Result( j.id, TakeErrors(), "null" );
            }
            double d = 0;
            if ( !as_double( 3, d ) ) return Result( j.id, "Invalid numeric argument", "" );
            const auto it = kApi_siid.find( j.a );
            if ( it == kApi_siid.end() ) return missing();
            it->second( items[0], b, c, d );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "siiD" || shape == "siD" )
        {
            if ( shape == "siiD" ? !need( 3 ) : !need( 2 ) ) return missing();
            int b = 0;
            if ( !as_int( 1, b ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "siiD" )
            {
                int c = 0;
                if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_siiD.find( j.a );
                if ( it == kApi_siiD.end() ) return missing();
                return Result( j.id, TakeErrors(), Num( it->second( items[0], b, c ) ) );
            }
            const auto it = kApi_siD.find( j.a );
            if ( it == kApi_siD.end() ) return missing();
            return Result( j.id, TakeErrors(), Num( it->second( items[0], b ) ) );
        }
        if ( shape == "sid" )
        {
            if ( !need( 3 ) ) return missing();
            int b = 0;
            double c = 0;
            if ( !as_int( 1, b ) || !as_double( 2, c ) ) return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_sid.find( j.a );
            if ( it == kApi_sid.end() ) return missing();
            it->second( items[0], b, c );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sisi" )
        {
            if ( !need( 4 ) ) return missing();
            int b = 0, d = 0;
            if ( !as_int( 1, b ) || !as_int( 3, d ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sisi.find( j.a );
            if ( it == kApi_sisi.end() ) return missing();
            it->second( items[0], b, items[2], d );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "sssissiS" )
        {
            if ( !need( 7 ) ) return missing();
            int d = 0, g = 0;
            if ( !as_int( 3, d ) || !as_int( 6, g ) ) return Result( j.id, "Invalid integer argument", "" );
            const auto it = kApi_sssissiS.find( j.a );
            if ( it == kApi_sssissiS.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( items[0], items[1], items[2], d, items[4], items[5], g ) ) );
        }
        if ( shape == "svv" || shape == "siv" || shape == "ssvi" )
        {
            if ( !need( shape == "ssvi" ? 4 : 3 ) ) return missing();
            int number = 0;
            if ( shape == "siv" && !as_int( 1, number ) ) return Result( j.id, "Invalid integer argument", "" );
            if ( shape == "ssvi" && !as_int( 3, number ) ) return Result( j.id, "Invalid integer argument", "" );
            vector< vec3d > first;
            if ( !as_vec3d_list( items[2], first ) ) return Result( j.id, "Invalid point list", "" );
            if ( shape == "svv" )
            {
                vector< vec3d > second;
                if ( !as_vec3d_list( items[2], second ) ) return Result( j.id, "Invalid point list", "" );
                const auto it = kApi_svv.find( j.a );
                if ( it == kApi_svv.end() ) return missing();
                it->second( items[0], first, second );
                return Result( j.id, TakeErrors(), "null" );
            }
            if ( shape == "siv" )
            {
                const auto it = kApi_siv.find( j.a );
                if ( it == kApi_siv.end() ) return missing();
                it->second( items[0], number, first );
                return Result( j.id, TakeErrors(), "null" );
            }
            const auto it = kApi_ssvi.find( j.a );
            if ( it == kApi_ssvi.end() ) return missing();
            it->second( items[0], items[1], first, number );
            return Result( j.id, TakeErrors(), "null" );
        }
        if ( shape == "Evd" || shape == "Evs" || shape == "EvsI" || shape == "idddb" || shape == "idddd" )
        {
            const size_t count = ( shape == "Evd" || shape == "Evs" ) ? 2 : ( shape == "EvsI" ? 3 : 5 );
            if ( !need( count ) ) return missing();
            vector< vec3d > values;
            if ( shape == "Evd" )
            {
                double b = 0;
                if ( !as_double( 1, b ) ) return Result( j.id, "Invalid numeric argument", "" );
                const auto it = kApi_Evd.find( j.a );
                if ( it == kApi_Evd.end() ) return missing();
                values = it->second( items[0], b );
            }
            else if ( shape == "Evs" )
            {
                const auto it = kApi_Evs.find( j.a );
                if ( it == kApi_Evs.end() ) return missing();
                values = it->second( items[0], items[1] );
            }
            else if ( shape == "EvsI" )
            {
                int c = 0;
                if ( !as_int( 2, c ) ) return Result( j.id, "Invalid integer argument", "" );
                const auto it = kApi_EvsI.find( j.a );
                if ( it == kApi_EvsI.end() ) return missing();
                values = it->second( items[0], items[1], c );
            }
            else
            {
                int a = 0;
                double b = 0, c = 0, d = 0;
                if ( !as_int( 0, a ) || !as_double( 1, b ) || !as_double( 2, c ) || !as_double( 3, d ) )
                    return Result( j.id, "Invalid argument", "" );
                if ( shape == "idddb" )
                {
                    bool e = false;
                    if ( !as_bool( 4, e ) ) return Result( j.id, "Invalid boolean argument", "" );
                    const auto it = kApi_idddb.find( j.a );
                    if ( it == kApi_idddb.end() ) return missing();
                    values = it->second( a, b, c, d, e );
                }
                else
                {
                    double e = 0;
                    if ( !as_double( 4, e ) ) return Result( j.id, "Invalid numeric argument", "" );
                    const auto it = kApi_idddd.find( j.a );
                    if ( it == kApi_idddd.end() ) return missing();
                    values = it->second( a, b, c, d, e );
                }
            }
            const string out = LiveVec3dArray( values );
            if ( out.empty() && !values.empty() ) return Result( j.id, "Non-finite vector result", "" );
            return Result( j.id, TakeErrors(), out );
        }
        if ( shape == "iiEb" )
        {
            if ( !need( 4 ) ) return missing();
            int a = 0, b = 0;
            bool e = false;
            vec3d d;
            if ( !as_int( 0, a ) || !as_int( 1, b ) || !as_vec3d( 2, d ) || !as_bool( 3, e ) )
                return Result( j.id, "Invalid argument", "" );
            const auto it = kApi_iiEb.find( j.a );
            if ( it == kApi_iiEb.end() ) return missing();
            return Result( j.id, TakeErrors(), Quote( it->second( a, b, d, e ) ) );
        }
        return missing();
    }
    // ---- Live XSec / subsurface / set access (in-process mode) -------------
    if ( j.op == "liveXSecSurfIDs" )
    {
        const auto ids = vsp::GetXSecSurfIDVec( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
    if ( j.op == "liveXSecWidth" || j.op == "liveXSecHeight" )
    {
        const double value = j.op == "liveXSecWidth" ? vsp::GetXSecWidth( j.a ) : vsp::GetXSecHeight( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, Num( value ) );
    }
    if ( j.op == "liveXSecParm" )
    {
        const string id = vsp::GetXSecParm( j.a, j.b );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, Quote( id ) );
    }
    if ( j.op == "liveXSecSetWidth" || j.op == "liveXSecSetHeight" || j.op == "liveXSecSetWidthHeight" )
    {
        if ( !std::isfinite( j.value ) ) return Result( j.id, "Invalid XSec dimension", "" );
        if ( j.op == "liveXSecSetWidthHeight" )
        {
            char *end = nullptr;
            const double height = std::strtod( j.b.c_str(), &end );
            if ( j.b.empty() || end != j.b.c_str() + j.b.size() || !std::isfinite( height ) )
                return Result( j.id, "Invalid XSec height", "" );
            vsp::SetXSecWidthHeight( j.a, j.value, height );
        }
        else if ( j.op == "liveXSecSetWidth" ) vsp::SetXSecWidth( j.a, j.value );
        else vsp::SetXSecHeight( j.a, j.value );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveXSecSurfs" )
    {
        vector< string > out;
        const int n = vsp::GetNumXSecSurfs( j.a );
        string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        for ( int i = 0; i < n; ++i )
        {
            string id = vsp::GetXSecSurf( j.a, i );
            err = TakeParmErrors( true );
            if ( !err.empty() ) return Result( j.id, err, "" );
            out.push_back( id );
        }
        return Result( j.id, "", LiveStringArray( out ) );
    }
    if ( j.op == "liveXSecs" )
    {
        vector< string > out;
        const int n = vsp::GetNumXSec( j.a );
        string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        for ( int i = 0; i < n; ++i )
        {
            string id = vsp::GetXSec( j.a, i );
            err = TakeParmErrors( true );
            if ( !err.empty() ) return Result( j.id, err, "" );
            out.push_back( id );
        }
        return Result( j.id, "", LiveStringArray( out ) );
    }
    if ( j.op == "liveXSecIDs" )
    {
        const auto ids = vsp::GetXSecIDVec( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
    if ( j.op == "liveXSecShape" )
    {
        const int shape = vsp::GetXSecShape( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, std::to_string( shape ) );
    }
    if ( j.op == "liveXSecParmIDs" )
    {
        const auto ids = vsp::GetXSecParmIDs( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
    if ( j.op == "liveXSecAlias" || j.op == "liveXSecCurveAlias" )
    {
        const string alias = j.op == "liveXSecAlias" ? vsp::GetXSecAlias( j.a ) : vsp::GetXSecCurveAlias( j.a );
        return Result( j.id, TakeParmErrors( true ), Quote( alias ) );
    }
    if ( j.op == "liveXSecSetAlias" || j.op == "liveXSecSetCurveAlias" )
    {
        if ( j.op == "liveXSecSetAlias" ) vsp::SetXSecAlias( j.a, j.b );
        else vsp::SetXSecCurveAlias( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveXSecContinuity" )
    {
        const int c = vsp::GetXSecContinuity( j.a );
        return Result( j.id, TakeParmErrors( true ), std::to_string( c ) );
    }
    if ( j.op == "liveXSecSetContinuity" )
    {
        char *end = nullptr;
        const double c = std::strtod( j.b.c_str(), &end );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() || !std::isfinite( c ) || std::floor( c ) != c )
            return Result( j.id, "Invalid XSec continuity", "" );
        vsp::SetXSecContinuity( j.a, static_cast< int >( c ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveXSecTanAngles" || j.op == "liveXSecTanSlews" || j.op == "liveXSecTanStrengths" ||
         j.op == "liveXSecCurvatures" )
    {
        const int side = static_cast< int >( j.value );
        vector< double > values;
        if ( j.op == "liveXSecTanAngles" ) values = vsp::GetXSecTanAngles( j.a, side );
        else if ( j.op == "liveXSecTanSlews" ) values = vsp::GetXSecTanSlews( j.a, side );
        else if ( j.op == "liveXSecTanStrengths" ) values = vsp::GetXSecTanStrengths( j.a, side );
        else values = vsp::GetXSecCurvatures( j.a, side );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", LiveDoubleArray( values ) );
    }
    if ( j.op == "liveXSecSetTanAngles" || j.op == "liveXSecSetTanSlews" || j.op == "liveXSecSetTanStrengths" ||
         j.op == "liveXSecSetCurvatures" )
    {
        // Five unit-separated fields: side, top, right, bottom, left. Numbers
        // cannot contain the separator, so no framing is needed here.
        vector< double > fields;
        size_t pos = 0;
        while ( pos <= j.b.size() )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            const string text = j.b.substr( pos, sep == string::npos ? string::npos : sep - pos );
            char *end = nullptr;
            const double value = std::strtod( text.c_str(), &end );
            if ( text.empty() || end != text.c_str() + text.size() || !std::isfinite( value ) )
                return Result( j.id, "Invalid XSec curve value", "" );
            fields.push_back( value );
            if ( sep == string::npos ) break;
            pos = sep + 1;
        }
        if ( fields.size() != 5 ) return Result( j.id, "Invalid XSec curve values", "" );
        const int side = static_cast< int >( fields[0] );
        if ( j.op == "liveXSecSetTanAngles" ) vsp::SetXSecTanAngles( j.a, side, fields[1], fields[2], fields[3], fields[4] );
        else if ( j.op == "liveXSecSetTanSlews" ) vsp::SetXSecTanSlews( j.a, side, fields[1], fields[2], fields[3], fields[4] );
        else if ( j.op == "liveXSecSetTanStrengths" ) vsp::SetXSecTanStrengths( j.a, side, fields[1], fields[2], fields[3], fields[4] );
        else vsp::SetXSecCurvatures( j.a, side, fields[1], fields[2], fields[3], fields[4] );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    // Check both transport representations before converting or calling OpenVSP.
    // stoi alone accepts prefixes such as "1.5" and "1e3".
    const auto live_int_value = []( double value ) {
        return std::isfinite( value ) && std::trunc( value ) == value &&
               value >= std::numeric_limits< int >::min() && value <= std::numeric_limits< int >::max();
    };
    const auto live_int_text = []( const string &text, int &value ) {
        size_t i = 0;
        if ( !text.empty() && ( text[0] == '-' || text[0] == '+' ) ) i = 1;
        if ( i == text.size() ) return false;
        for ( ; i < text.size(); ++i ) if ( text[i] < '0' || text[i] > '9' ) return false;
        try { value = std::stoi( text ); return true; } catch ( ... ) { return false; }
    };
    if ( j.op == "liveInsertXSec" )
    {
        int shape;
        if ( !live_int_value( j.value ) || !live_int_text( j.b, shape ) ) return Result( j.id, "Invalid XSec index or shape", "" );
        vsp::InsertXSec( j.a, static_cast< int >( j.value ), shape );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveInsertXSecByID" )
    {
        int shape;
        if ( !live_int_text( j.b, shape ) ) return Result( j.id, "Invalid XSec shape", "" );
        const string id = vsp::InsertXSecByID( j.a, shape );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( id ) );
    }
    if ( j.op == "liveDeleteXSecByID" )
    {
        vsp::CutXSecByID( j.a );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveDeleteXSec" )
    {
        if ( !live_int_value( j.value ) ) return Result( j.id, "Invalid XSec index", "" );
        vsp::CutXSec( j.a, static_cast< int >( j.value ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveCopyXSec" || j.op == "livePasteXSec" )
    {
        if ( !live_int_value( j.value ) ) return Result( j.id, "Invalid XSec index", "" );
        if ( j.op == "liveCopyXSec" ) vsp::CopyXSec( j.a, static_cast< int >( j.value ) );
        else vsp::PasteXSec( j.a, static_cast< int >( j.value ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveCopyXSecByID" || j.op == "livePasteXSecByID" )
    {
        if ( j.op == "liveCopyXSecByID" ) vsp::CopyXSecByID( j.a );
        else vsp::PasteXSecByID( j.a );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveChangeXSecShape" )
    {
        int shape;
        if ( !live_int_text( j.b, shape ) ) return Result( j.id, "Invalid XSec shape", "" );
        vsp::ChangeXSecShapeByID( j.a, shape );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveSubSurfs" )
    {
        const auto ids = vsp::GetSubSurfIDVec( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
    if ( j.op == "liveSubSurfsByName" )
    {
        const auto ids = vsp::GetSubSurf( j.a, j.b );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
    if ( j.op == "liveSubSurfType" )
    {
        const int type = vsp::GetSubSurfType( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, std::to_string( type ) );
    }
    if ( j.op == "liveSubSurfParmIDs" )
    {
        const auto ids = vsp::GetSubSurfParmIDs( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
    if ( j.op == "liveSubSurfName" )
    {
        const string name = vsp::GetSubSurfName( j.a );
        return Result( j.id, TakeParmErrors( true ), Quote( name ) );
    }
    if ( j.op == "liveSubSurfNameGeom" )
    {
        const string name = vsp::GetSubSurfName( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), Quote( name ) );
    }
    if ( j.op == "liveSubSurfIndex" )
    {
        const int index = vsp::GetSubSurfIndex( j.a );
        return Result( j.id, TakeParmErrors( true ), std::to_string( index ) );
    }
    if ( j.op == "liveAllSubSurfs" )
    {
        const auto ids = vsp::GetAllSubSurfIDs();
        return Result( j.id, TakeParmErrors( true ), LiveStringArray( ids ) );
    }
    if ( j.op == "liveAddSubSurf" )
    {
        int type;
        if ( !live_int_value( j.value ) || !live_int_text( j.b, type ) ) return Result( j.id, "Invalid subsurface type or index", "" );
        const string id = vsp::AddSubSurf( j.a, type, static_cast< int >( j.value ) );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        if ( id.empty() ) return Result( j.id, "Could not add subsurface", "" );
        return Result( j.id, "", Quote( id ) );
    }
    if ( j.op == "liveDeleteSubSurf" )
    {
        vsp::DeleteSubSurf( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveDeleteSubSurfID" )
    {
        vsp::DeleteSubSurf( j.a );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveReorderSubSurf" )
    {
        if ( !live_int_value( j.value ) ) return Result( j.id, "Invalid reorder type", "" );
        vsp::ReorderSubSurf( j.a, j.b, static_cast< int >( j.value ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveSetSubSurfName" )
    {
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid subsurface name", "" );
        vsp::SetSubSurfName( j.a, j.b.substr( 0, sep ), j.b.substr( sep + 1 ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveSetSubSurfNameID" )
    {
        vsp::SetSubSurfName( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    if ( j.op == "liveNumSets" )
        return Result( j.id, "", std::to_string( vsp::GetNumSets() ) );
    if ( j.op == "liveSetName" )
        return Result( j.id, "", Quote( vsp::GetSetName( static_cast< int >( j.value ) ) ) );
    if ( j.op == "liveSetSetName" )
    {
        vsp::SetSetName( static_cast< int >( j.value ), j.b );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveSetIndex" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid set name", "" );
        return Result( j.id, "", std::to_string( vsp::GetSetIndex( j.a ) ) );
    }
    if ( j.op == "liveGeomSet" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid set name", "" );
        return Result( j.id, "", LiveStringArray( vsp::GetGeomSet( j.a ) ) );
    }
    if ( j.op == "liveGeomSetAtIndex" )
    {
        if ( !std::isfinite( j.value ) || j.value < 0 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid set index", "" );
        return Result( j.id, "", LiveStringArray( vsp::GetGeomSetAtIndex( static_cast< int >( j.value ) ) ) );
    }
    if ( j.op == "liveGetSetFlag" )
        return Result( j.id, "", vsp::GetSetFlag( j.a, static_cast< int >( j.value ) ) ? "true" : "false" );
    if ( j.op == "liveSetSetFlag" )
    {
        vsp::SetSetFlag( j.a, static_cast< int >( j.value ), std::stoi( j.b ) != 0 );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveParmInfo" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid parameter ID", "" );
        Parm *p = ParmMgr.FindParm( j.a );
        if ( !p ) return Result( j.id, "Unknown parameter", "" );
        // `group` stays the display group for compatibility; `groupName` is the
        // internal group FindParm/GetParmVal expect.
        return Result( j.id, "", "{\"id\":" + Quote( j.a ) +
            ",\"name\":" + Quote( vsp::GetParmName( j.a ) ) +
            ",\"group\":" + Quote( vsp::GetParmDisplayGroupName( j.a ) ) +
            ",\"groupName\":" + Quote( vsp::GetParmGroupName( j.a ) ) +
            ",\"container\":" + Quote( vsp::GetParmContainer( j.a ) ) +
            ",\"type\":" + std::to_string( vsp::GetParmType( j.a ) ) +
            ",\"active\":" + ( vsp::GetParmActiveFlag( j.a ) ? "true" : "false" ) +
            ",\"lower\":" + Num( vsp::GetParmLowerLimit( j.a ) ) +
            ",\"upper\":" + Num( vsp::GetParmUpperLimit( j.a ) ) +
            ",\"value\":" + Num( vsp::GetParmVal( j.a ) ) + "}" );
    }
    if ( j.op == "liveParmType" )
    {
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        return Result( j.id, "", std::to_string( vsp::GetParmType( j.a ) ) );
    }
    if ( j.op == "liveParmLimits" )
    {
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        return Result( j.id, "", "{\"lower\":" + Num( vsp::GetParmLowerLimit( j.a ) ) +
                                 ",\"upper\":" + Num( vsp::GetParmUpperLimit( j.a ) ) + "}" );
    }
    if ( j.op == "liveParmActive" )
    {
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        return Result( j.id, "", vsp::GetParmActiveFlag( j.a ) ? "true" : "false" );
    }
    if ( j.op == "liveParmName" || j.op == "liveParmGroup" || j.op == "liveParmDisplayGroup" || j.op == "liveParmValueById" )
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
    if ( j.op == "liveParmFind" )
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
    if ( j.op == "liveParmDescript" )
    {
        const string desc = vsp::GetParmDescript( j.a );
        return Result( j.id, TakeErrors(), Quote( desc ) );
    }
    if ( j.op == "liveParmSetDescript" )
    {
        vsp::SetParmDescript( j.a, j.b );
        const string err = TakeErrors();
        Watch( "Parameter description", true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveParmContainer" )
    {
        const string id = vsp::GetParmContainer( j.a );
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
    if ( j.op == "liveParmSetLimits" )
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
    if ( j.op == "liveParmSetUpdate" )
    {
        if ( j.a.empty() || !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        if ( !std::isfinite( j.value ) ) return Result( j.id, "Requested value must be finite", "" );
        const double actual = vsp::SetParmValUpdate( j.a, j.value );
        const string err = TakeParmErrors( true );
        Watch( "Parameter update", true );
        if ( !err.empty() ) return Result( j.id, "SetParmValUpdate failed: " + err, "" );
        return Result( j.id, "", Num( actual ) );
    }
    if ( j.op == "liveParmSetById" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid parameter ID", "" );
        if ( !ParmMgr.FindParm( j.a ) ) return Result( j.id, "Unknown parameter", "" );
        const double actual = vsp::SetParmVal( j.a, j.value );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, "SetParmVal failed: " + err, "" );
        return Result( j.id, "", Num( actual ) );
    }
    if ( j.op == "liveFindGeoms" )
        return Result( j.id, "", LiveStringArray( vsp::FindGeoms() ) );
    if ( j.op == "liveFindGeom" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid geometry name", "" );
        if ( !std::isfinite( j.value ) || j.value < 0 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid geometry index", "" );
        return Result( j.id, "", Quote( vsp::FindGeom( j.a, static_cast< int >( j.value ) ) ) );
    }
    if ( j.op == "liveGeomName" || j.op == "liveGeomTypeName" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid geometry ID", "" );
        const string value = j.op == "liveGeomName" ? vsp::GetGeomName( j.a ) : vsp::GetGeomTypeName( j.a );
        string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( value ) );
    }
    if ( j.op == "liveGeomParent" || j.op == "liveGeomChildren" )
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
    if ( j.op == "liveCompPnt01" || j.op == "liveCompNorm01" )
    {
        // b holds an integer surface index and a round-trip decimal w; value holds u.
        const size_t sep = j.b.find( ',' );
        if ( j.a.empty() || sep == string::npos || sep == 0 || sep + 1 == j.b.size() || !std::isfinite( j.value ) )
            return Result( j.id, "Invalid surface query arguments", "" );
        char *end = nullptr;
        errno = 0;
        const long index = std::strtol( j.b.c_str(), &end, 10 );
        if ( errno || end != j.b.c_str() + sep || index < std::numeric_limits<int>::min() || index > std::numeric_limits<int>::max() )
            return Result( j.id, "Invalid surface index", "" );
        const char *start = j.b.c_str() + sep + 1;
        const double w = std::strtod( start, &end );
        if ( end == start || *end != '\0' || !std::isfinite( w ) )
            return Result( j.id, "Invalid surface coordinate", "" );
        const vec3d v = j.op == "liveCompPnt01" ? vsp::CompPnt01( j.a, static_cast<int>( index ), j.value, w )
                                                  : vsp::CompNorm01( j.a, static_cast<int>( index ), j.value, w );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
    }
    // ---- Editable XSec curves -----------------------------------------------
    if ( j.op == "liveEditXSecCtrl" )
    {
        const vector< vec3d > points = vsp::GetEditXSecCtrlVec( j.a, j.b != "0" );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", LiveVec3dArray( points ) );
    }
    if ( j.op == "liveEditXSecSetPnts" )
    {
        // b = u list (',' separated) + \x1f + points + \x1f + w list.
        vector< string > parts;
        size_t pos = 0;
        while ( pos <= j.b.size() )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            parts.push_back( j.b.substr( pos, sep == string::npos ? string::npos : sep - pos ) );
            if ( sep == string::npos ) break;
            pos = sep + 1;
        }
        if ( parts.size() != 3 ) return Result( j.id, "Invalid edit curve arguments", "" );
        auto numbers = []( const string &text, vector< double > &out )
        {
            out.clear();
            if ( text.empty() ) return true;
            size_t at = 0;
            while ( at <= text.size() )
            {
                const size_t comma = text.find( ',', at );
                const string part = text.substr( at, comma == string::npos ? string::npos : comma - at );
                char *end = nullptr;
                const double value = std::strtod( part.c_str(), &end );
                if ( part.empty() || end != part.c_str() + part.size() || !std::isfinite( value ) ) return false;
                out.push_back( value );
                if ( comma == string::npos ) break;
                at = comma + 1;
            }
            return true;
        };
        vector< double > us, ws;
        vector< vec3d > points;
        if ( !numbers( parts[0], us ) || !numbers( parts[2], ws ) ) return Result( j.id, "Invalid edit curve arguments", "" );
        size_t at = 0;
        while ( at <= parts[1].size() )
        {
            const size_t nl = parts[1].find( '\n', at );
            const string entry = parts[1].substr( at, nl == string::npos ? string::npos : nl - at );
            if ( !entry.empty() )
            {
                const size_t c1 = entry.find( ',' ), c2 = entry.find( ',', c1 + 1 );
                if ( c1 == string::npos || c2 == string::npos ) return Result( j.id, "Invalid point list", "" );
                char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
                const string xs = entry.substr( 0, c1 ), ys = entry.substr( c1 + 1, c2 - c1 - 1 ), zs = entry.substr( c2 + 1 );
                const double x = std::strtod( xs.c_str(), &e1 ), y = std::strtod( ys.c_str(), &e2 ), z = std::strtod( zs.c_str(), &e3 );
                if ( xs.empty() || ys.empty() || zs.empty() || *e1 || *e2 || *e3 ) return Result( j.id, "Invalid point list", "" );
                points.push_back( vec3d( x, y, z ) );
            }
            if ( nl == string::npos ) break;
            at = nl + 1;
        }
        if ( us.size() != points.size() || ws.size() != points.size() )
            return Result( j.id, "Edit curve lists must have the same length", "" );
        if ( !BeginGuardedWrite() ) return;
        vsp::SetEditXSecPnts( j.a, us, points, ws );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Edit curve points", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveEditXSecSplit" )
    {
        if ( !std::isfinite( j.value ) ) return Result( j.id, "Invalid split coordinate", "" );
        if ( !BeginGuardedWrite() ) return;
        const int index = vsp::EditXSecSplit01( j.a, j.value );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Edit curve split", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", std::to_string( index ) );
    }
    if ( j.op == "liveEditXSecMovePnt" )
    {
        vector< string > parts;
        size_t pos = 0;
        while ( pos <= j.b.size() )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            parts.push_back( j.b.substr( pos, sep == string::npos ? string::npos : sep - pos ) );
            if ( sep == string::npos ) break;
            pos = sep + 1;
        }
        if ( parts.size() != 1 || !std::isfinite( j.value ) ) return Result( j.id, "Invalid edit curve point", "" );
        const size_t c1 = parts[0].find( ',' ), c2 = parts[0].find( ',', c1 + 1 );
        if ( c1 == string::npos || c2 == string::npos ) return Result( j.id, "Invalid edit curve point", "" );
        char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
        const string xs = parts[0].substr( 0, c1 ), ys = parts[0].substr( c1 + 1, c2 - c1 - 1 ), zs = parts[0].substr( c2 + 1 );
        const double x = std::strtod( xs.c_str(), &e1 ), y = std::strtod( ys.c_str(), &e2 ), z = std::strtod( zs.c_str(), &e3 );
        if ( xs.empty() || ys.empty() || zs.empty() || *e1 || *e2 || *e3 ) return Result( j.id, "Invalid edit curve point", "" );
        if ( !BeginGuardedWrite() ) return;
        vsp::MoveEditXSecPnt( j.a, static_cast<int>( j.value ), vec3d( x, y, z ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Edit curve point", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveEditXSecFixedU" )
    {
        const vector< bool > fixed = vsp::GetEditXSecFixedUVec( j.a );
        string out = "[";
        for ( size_t i = 0; i < fixed.size(); ++i ) out += ( i ? "," : "" ) + string( fixed[i] ? "true" : "false" );
        return Result( j.id, TakeErrors(), out + "]" );
    }
    if ( j.op == "liveEditXSecSetFixedU" )
    {
        vector< bool > fixed;
        size_t pos = 0;
        while ( pos <= j.b.size() )
        {
            const size_t comma = j.b.find( ',', pos );
            const string part = j.b.substr( pos, comma == string::npos ? string::npos : comma - pos );
            if ( part == "1" ) fixed.push_back( true );
            else if ( part == "0" ) fixed.push_back( false );
            else return Result( j.id, "Invalid fixed-u list", "" );
            if ( comma == string::npos ) break;
            pos = comma + 1;
        }
        if ( !BeginGuardedWrite() ) return;
        vsp::SetEditXSecFixedUVec( j.a, fixed );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Edit curve fixed u", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    // ---- Point cloud filters ------------------------------------------------
    // A point list travels as "x,y,z" lines; b splits into those lines plus the
    // operation's extra scalars, separated by \x1f.
    auto live_points = []( const string &text, vector< vec3d > &out )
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
    };
    if ( j.op == "livePtCloud" )
    {
        // b = operation + \x1f + points + \x1f + arguments; a is unused.
        vector< string > parts;
        size_t pos = 0;
        while ( pos <= j.b.size() )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            parts.push_back( j.b.substr( pos, sep == string::npos ? string::npos : sep - pos ) );
            if ( sep == string::npos ) break;
            pos = sep + 1;
        }
        if ( parts.size() < 2 ) return Result( j.id, "Invalid point cloud arguments", "" );
        const string kind = parts[0];
        vector< vec3d > points, other;
        if ( !live_points( parts[1], points ) ) return Result( j.id, "Invalid point list", "" );
        auto number = [ & ]( size_t i, double &value )
        {
            if ( i >= parts.size() ) return false;
            char *end = nullptr;
            value = std::strtod( parts[i].c_str(), &end );
            return !parts[i].empty() && end == parts[i].c_str() + parts[i].size() && std::isfinite( value );
        };
        auto point3 = [ & ]( size_t i, vec3d &value )
        {
            if ( i >= parts.size() ) return false;
            vector< vec3d > one;
            if ( !live_points( parts[i], one ) || one.size() != 1 ) return false;
            value = one[0];
            return true;
        };
        vector< vec3d > result;
        if ( kind == "create" )
        {
            if ( parts.size() != 4 ) return Result( j.id, "Invalid point cloud arguments", "" );
            if ( !BeginGuardedWrite() ) return;
            const string id = vsp::CreatePtCloudGeomFromPts( points, parts[3] );
            DrainedErrors errors = TakeWriteErrors();
            Watch( "Point cloud geometry", true );
            if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
            return Result( j.id, "", Quote( id ) );
        }
        if ( kind == "bbox" || kind == "neartp" )
        {
            vec3d a, b;
            double distance = 0;
            if ( kind == "bbox" ? !point3( 2, a ) || !point3( 3, b ) : !point3( 2, a ) || !number( 3, distance ) )
                return Result( j.id, "Invalid point cloud arguments", "" );
            if ( kind == "bbox" )
                result = parts.size() > 4 && parts[4] == "remove" ? vsp::RemovePtsInBBox( points, a, b )
                                                                  : vsp::KeepPtsInBBox( points, a, b );
            else
                result = parts.size() > 4 && parts[4] == "remove" ? vsp::RemovePtsNearPt( points, a, distance )
                                                                  : vsp::KeepPtsNearPt( points, a, distance );
        }
        else if ( kind == "range" )
        {
            double axis, low, high;
            if ( !number( 2, axis ) || !number( 3, low ) || !number( 4, high ) )
                return Result( j.id, "Invalid point cloud arguments", "" );
            result = parts.size() > 5 && parts[5] == "remove"
                ? vsp::RemovePtsInRange( points, static_cast<int>( axis ), low, high )
                : vsp::KeepPtsInRange( points, static_cast<int>( axis ), low, high );
        }
        else if ( kind == "above" || kind == "below" )
        {
            double axis, value;
            if ( !number( 2, axis ) || !number( 3, value ) ) return Result( j.id, "Invalid point cloud arguments", "" );
            result = kind == "above" ? vsp::KeepPtsAbove( points, static_cast<int>( axis ), value )
                                     : vsp::KeepPtsBelow( points, static_cast<int>( axis ), value );
        }
        else if ( kind == "neargeom" )
        {
            double axis, distance;
            if ( parts.size() < 5 || !number( 3, axis ) || !number( 4, distance ) )
                return Result( j.id, "Invalid point cloud arguments", "" );
            result = parts.size() > 5 && parts[5] == "remove"
                ? vsp::RemovePtsNearGeom( points, parts[2], static_cast<int>( axis ), distance )
                : vsp::KeepPtsNearGeom( points, parts[2], static_cast<int>( axis ), distance );
        }
        else if ( kind == "unique" )
        {
            double tolerance;
            if ( !number( 2, tolerance ) ) return Result( j.id, "Invalid point cloud arguments", "" );
            result = vsp::UniquePts( points, tolerance );
        }
        else if ( kind == "union" || kind == "intersect" || kind == "subtract" )
        {
            if ( parts.size() < 3 || !live_points( parts[2], other ) ) return Result( j.id, "Invalid point list", "" );
            double tolerance;
            if ( !number( 3, tolerance ) ) return Result( j.id, "Invalid point cloud arguments", "" );
            if ( kind == "union" ) result = vsp::UnionPts( points, other, tolerance );
            else if ( kind == "intersect" ) result = vsp::IntersectPts( points, other, tolerance );
            else result = vsp::SubtractPts( points, other, tolerance );
        }
        else if ( kind == "create_given" )
        {
            return Result( j.id, "Invalid point cloud arguments", "" );
        }
        else return Result( j.id, "Unknown point cloud operation: " + kind, "" );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", LiveVec3dArray( result ) );
    }
    // ---- Measurement tools --------------------------------------------------
    if ( j.op == "liveAddProbe" || j.op == "liveAddRSTProbe" )
    {
        // b = surface + \x1f + three coordinates + \x1f + name.
        const size_t sep = j.b.find( '\x1f' );
        const size_t sep2 = sep == string::npos ? string::npos : j.b.find( '\x1f', sep + 1 );
        if ( sep == string::npos || sep2 == string::npos ) return Result( j.id, "Invalid probe arguments", "" );
        vector< double > v;
        {
            const string numbers = j.b.substr( sep + 1, sep2 - sep - 1 );
            size_t pos = 0;
            while ( pos <= numbers.size() )
            {
                const size_t next = numbers.find( ',', pos );
                const string part = numbers.substr( pos, next == string::npos ? string::npos : next - pos );
                char *end = nullptr;
                const double value = std::strtod( part.c_str(), &end );
                if ( part.empty() || end != part.c_str() + part.size() || !std::isfinite( value ) )
                    return Result( j.id, "Invalid probe coordinates", "" );
                v.push_back( value );
                if ( next == string::npos ) break;
                pos = next + 1;
            }
        }
        if ( v.size() != 3 ) return Result( j.id, "Invalid probe coordinates", "" );
        const string name = j.b.substr( sep2 + 1 );
        string id;
        if ( j.op == "liveAddProbe" ) id = vsp::AddProbe( j.a, static_cast<int>( j.value ), v[0], v[1], name );
        else id = vsp::AddRSTProbe( j.a, static_cast<int>( j.value ), v[0], v[1], v[2], name );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( id ) );
    }
    if ( j.op == "liveAddRuler" || j.op == "liveAddProtractor" )
    {
        // b = "geom,surf,u,w" for each end (two for a ruler, three for a
        // protractor), then the name; entries separated by \x1f.
        vector< string > items;
        {
            size_t pos = 0;
            while ( pos <= j.b.size() )
            {
                const size_t sep = j.b.find( '\x1f', pos );
                items.push_back( j.b.substr( pos, sep == string::npos ? string::npos : sep - pos ) );
                if ( sep == string::npos ) break;
                pos = sep + 1;
            }
        }
        const size_t wanted = j.op == "liveAddRuler" ? 3u : 4u;
        if ( items.size() != wanted ) return Result( j.id, "Invalid measurement arguments", "" );
        vector< string > geom;
        vector< int > surf;
        vector< double > uvals, wvals;
        for ( size_t i = 0; i + 1 < items.size(); ++i )
        {
            size_t pos = 0;
            vector< string > parts;
            while ( pos <= items[i].size() )
            {
                const size_t comma = items[i].find( ',', pos );
                parts.push_back( items[i].substr( pos, comma == string::npos ? string::npos : comma - pos ) );
                if ( comma == string::npos ) break;
                pos = comma + 1;
            }
            if ( parts.size() != 4 || parts[0].empty() ) return Result( j.id, "Invalid measurement anchor", "" );
            char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
            const long index = std::strtol( parts[1].c_str(), &e1, 10 );
            const double u = std::strtod( parts[2].c_str(), &e2 ), w = std::strtod( parts[3].c_str(), &e3 );
            if ( parts[1].empty() || *e1 || parts[2].empty() || *e2 || parts[3].empty() || *e3 ||
                 !std::isfinite( u ) || !std::isfinite( w ) )
                return Result( j.id, "Invalid measurement anchor", "" );
            geom.push_back( parts[0] );
            surf.push_back( static_cast< int >( index ) );
            uvals.push_back( u );
            wvals.push_back( w );
        }
        const string name = items.back();
        string id;
        if ( j.op == "liveAddRuler" )
            id = vsp::AddRuler( geom[0], surf[0], uvals[0], wvals[0], geom[1], surf[1], uvals[1], wvals[1], name );
        else
            id = vsp::AddProtractor( geom[0], surf[0], uvals[0], wvals[0], geom[1], surf[1], uvals[1], wvals[1],
                                     geom[2], surf[2], uvals[2], wvals[2], name );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( id ) );
    }
    // ---- Attributes ---------------------------------------------------------
    // Matrices travel as rows joined by ';' with cells joined by ','; vec3d lists
    // reuse the point encoding (entries by '\n', components by ',').
    auto live_matrix = []( const string &text, vector< vector< double > > &rows )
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
    };
    if ( j.op == "liveAttributeFind" || j.op == "liveAttributeGetID" )
    {
        int index = 0;
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 || j.value > 2147483647.0 )
            return Result( j.id, "Invalid attribute index", "" );
        index = static_cast< int >( j.value );
        string id = j.op == "liveAttributeFind" ? vsp::FindAttributeInCollection( j.a, j.b, index )
                                                 : vsp::GetAttributeID( j.a, j.b, index );
        TakeErrors(); // A miss queues a native error, and GetAttributeID says "ID ERROR".
        if ( id == "ID ERROR" ) id.clear();
        return Result( j.id, "", Quote( id ) );
    }
    if ( j.op == "liveAttributeIDsByName" )
    {
        const vector< string > ids = vsp::FindAttributesInCollectionByName( j.a, j.b );
        TakeErrors();
        return Result( j.id, "", LiveStringArray( ids ) );
    }
    if ( j.op == "liveAttributeMatrix" )
    {
        const bool asInt = j.b == "int";
        string out = "[";
        if ( asInt )
        {
            const auto rows = vsp::GetAttributeIntMatrixVal( j.a );
            for ( size_t r = 0; r < rows.size(); ++r )
            {
                out += ( r ? "," : "" ) + string( "[" );
                for ( size_t c = 0; c < rows[r].size(); ++c ) out += ( c ? "," : "" ) + std::to_string( rows[r][c] );
                out += "]";
            }
        }
        else
        {
            const auto rows = vsp::GetAttributeDoubleMatrixVal( j.a );
            for ( size_t r = 0; r < rows.size(); ++r )
            {
                out += ( r ? "," : "" ) + string( "[" );
                for ( size_t c = 0; c < rows[r].size(); ++c ) out += ( c ? "," : "" ) + Num( rows[r][c] );
                out += "]";
            }
        }
        return Result( j.id, TakeErrors(), out + "]" );
    }
    if ( j.op == "liveAttributeSetMatrix" )
    {
        // b = "int"/"double" + \x1f + matrix rows.
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid matrix", "" );
        const string kind = j.b.substr( 0, sep );
        vector< vector< double > > rows;
        if ( !live_matrix( j.b.substr( sep + 1 ), rows ) ) return Result( j.id, "Invalid matrix", "" );
        if ( kind == "int" )
        {
            vector< vector< int > > ints( rows.size() );
            for ( size_t r = 0; r < rows.size(); ++r )
                for ( double cell : rows[r] )
                {
                    if ( std::floor( cell ) != cell || cell < -2147483648.0 || cell > 2147483647.0 )
                        return Result( j.id, "Invalid integer matrix", "" );
                    ints[r].push_back( static_cast< int >( cell ) );
                }
            vsp::SetAttributeIntMatrix( j.a, ints );
        }
        else vsp::SetAttributeDoubleMatrix( j.a, rows );
        return Result( j.id, TakeErrors(), "null" );
    }
    if ( j.op == "liveAttributeAdd" )
    {
        // b = kind + \x1f + name + \x1f + payload; collection is a.
        size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid attribute arguments", "" );
        const string kind = j.b.substr( 0, sep );
        const string rest = j.b.substr( sep + 1 );
        const size_t sep2 = rest.find( '\x1f' );
        if ( sep2 == string::npos ) return Result( j.id, "Invalid attribute arguments", "" );
        const string name = rest.substr( 0, sep2 ), payload = rest.substr( sep2 + 1 );
        string id;
        if ( kind == "bool" ) id = vsp::AddAttributeBool( j.a, name, payload == "1" );
        else if ( kind == "int" )
        {
            char *end = nullptr;
            const long value = std::strtol( payload.c_str(), &end, 10 );
            if ( payload.empty() || end != payload.c_str() + payload.size() || value < -2147483648L || value > 2147483647L )
                return Result( j.id, "Invalid integer attribute", "" );
            id = vsp::AddAttributeInt( j.a, name, static_cast< int >( value ) );
        }
        else if ( kind == "double" )
        {
            char *end = nullptr;
            const double value = std::strtod( payload.c_str(), &end );
            if ( payload.empty() || end != payload.c_str() + payload.size() || !std::isfinite( value ) )
                return Result( j.id, "Invalid double attribute", "" );
            id = vsp::AddAttributeDouble( j.a, name, value );
        }
        else if ( kind == "string" ) id = vsp::AddAttributeString( j.a, name, payload );
        else if ( kind == "parm" ) id = vsp::AddAttributeParm( j.a, name, payload );
        else if ( kind == "vec3d" )
        {
            vector< vec3d > points;
            size_t pos = 0;
            while ( pos <= payload.size() )
            {
                const size_t nl = payload.find( '\n', pos );
                const string entry = payload.substr( pos, nl == string::npos ? string::npos : nl - pos );
                if ( !entry.empty() )
                {
                    const size_t c1 = entry.find( ',' ), c2 = entry.find( ',', c1 + 1 );
                    if ( c1 == string::npos || c2 == string::npos ) return Result( j.id, "Invalid point list", "" );
                    char *e1 = nullptr, *e2 = nullptr, *e3 = nullptr;
                    const string xs = entry.substr( 0, c1 ), ys = entry.substr( c1 + 1, c2 - c1 - 1 ), zs = entry.substr( c2 + 1 );
                    const double x = std::strtod( xs.c_str(), &e1 ), y = std::strtod( ys.c_str(), &e2 ), z = std::strtod( zs.c_str(), &e3 );
                    if ( xs.empty() || ys.empty() || zs.empty() || *e1 || *e2 || *e3 ||
                         !std::isfinite( x ) || !std::isfinite( y ) || !std::isfinite( z ) )
                        return Result( j.id, "Invalid point list", "" );
                    points.push_back( vec3d( x, y, z ) );
                }
                if ( nl == string::npos ) break;
                pos = nl + 1;
            }
            id = vsp::AddAttributeVec3d( j.a, name, points );
        }
        else if ( kind == "int_matrix" || kind == "double_matrix" )
        {
            vector< vector< double > > rows;
            if ( !live_matrix( payload, rows ) ) return Result( j.id, "Invalid matrix", "" );
            if ( kind == "int_matrix" )
            {
                vector< vector< int > > ints( rows.size() );
                for ( size_t r = 0; r < rows.size(); ++r )
                    for ( double cell : rows[r] )
                    {
                        if ( std::floor( cell ) != cell || cell < -2147483648.0 || cell > 2147483647.0 )
                            return Result( j.id, "Invalid integer matrix", "" );
                        ints[r].push_back( static_cast< int >( cell ) );
                    }
                id = vsp::AddAttributeIntMatrix( j.a, name, ints );
            }
            else id = vsp::AddAttributeDoubleMatrix( j.a, name, rows );
        }
        else return Result( j.id, "Unknown attribute type", "" );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( id ) );
    }
    // ---- Surface queries that need output parameters -----------------------
    // b carries the numeric arguments as decimal strings separated by \x1f.
    auto live_numbers = []( const string &text, vector< double > &values )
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
    };
    if ( j.op == "liveXSecTangentU" || j.op == "liveXSecTangentW" )
    {
        vector< double > v;
        double u, w;
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos || !live_numbers( j.b, v ) || v.size() != 2 ) return Result( j.id, "Invalid surface query arguments", "" );
        u = v[0]; w = v[1];
        const vec3d t = j.op == "liveXSecTangentU" ? vsp::CompTanU01( j.a, static_cast<int>( j.value ), u, w )
                                                   : vsp::CompTanW01( j.a, static_cast<int>( j.value ), u, w );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( t.x() ) + "," + Num( t.y() ) + "," + Num( t.z() ) + "]" );
    }
    if ( j.op == "liveCompareGeomSurfaces" )
    {
        const double diff = vsp::CompareGeomSurfaces( j.a, j.b );
        return Result( j.id, TakeErrors(), Num( diff ) );
    }
    if ( j.op == "liveInsideSurf" )
    {
        vector< double > v;
        if ( !live_numbers( j.b, v ) || v.size() != 3 ) return Result( j.id, "Invalid surface point", "" );
        const bool inside = vsp::InsideSurf( j.a, static_cast<int>( j.value ), vec3d( v[0], v[1], v[2] ) );
        return Result( j.id, TakeErrors(), inside ? "true" : "false" );
    }
    if ( j.op == "liveCompPntRST" )
    {
        vector< double > v;
        if ( !live_numbers( j.b, v ) || v.size() != 3 ) return Result( j.id, "Invalid RST coordinates", "" );
        const vec3d p = vsp::CompPntRST( j.a, static_cast<int>( j.value ), v[0], v[1], v[2] );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( p.x() ) + "," + Num( p.y() ) + "," + Num( p.z() ) + "]" );
    }
    if ( j.op == "liveConvertRSTtoLMN" || j.op == "liveConvertLMNtoRST" )
    {
        vector< double > v;
        if ( !live_numbers( j.b, v ) || v.size() != 3 ) return Result( j.id, "Invalid coordinates", "" );
        double o1 = 0, o2 = 0, o3 = 0;
        if ( j.op == "liveConvertRSTtoLMN" )
            vsp::ConvertRSTtoLMN( j.a, static_cast<int>( j.value ), v[0], v[1], v[2], o1, o2, o3 );
        else
            vsp::ConvertLMNtoRST( j.a, static_cast<int>( j.value ), v[0], v[1], v[2], o1, o2, o3 );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( o1 ) + "," + Num( o2 ) + "," + Num( o3 ) + "]" );
    }
    if ( j.op == "liveProjPnt01Guess" || j.op == "liveAxisProjPnt01" || j.op == "liveAxisProjPnt01Guess" )
    {
        // b = x, y, z [, u0, w0]; value = surface index; c is not available, so the
        // axis variant packs iaxis first in b and the surface index in value.
        vector< double > v;
        if ( !live_numbers( j.b, v ) ) return Result( j.id, "Invalid projection arguments", "" );
        const vec3d pt = v.size() >= 3 ? vec3d( v[0], v[1], v[2] ) : vec3d();
        double u = 0, w = 0;
        double d = 0;
        if ( j.op == "liveProjPnt01Guess" )
        {
            if ( v.size() != 5 ) return Result( j.id, "Invalid projection arguments", "" );
            d = vsp::ProjPnt01Guess( j.a, static_cast<int>( j.value ), pt, v[3], v[4], u, w );
        }
        else if ( j.op == "liveAxisProjPnt01" )
        {
            if ( v.size() != 4 ) return Result( j.id, "Invalid projection arguments", "" );
            d = vsp::AxisProjPnt01( j.a, static_cast<int>( j.value ), static_cast<int>( v[3] ), pt, u, w );
        }
        else
        {
            if ( v.size() != 6 ) return Result( j.id, "Invalid projection arguments", "" );
            d = vsp::AxisProjPnt01Guess( j.a, static_cast<int>( j.value ), static_cast<int>( v[3] ), pt, v[4], v[5], u, w );
        }
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + Num( u ) + "," + Num( w ) + "]" );
    }
    if ( j.op == "liveProjPnt01I" || j.op == "liveAxisProjPnt01I" )
    {
        vector< double > v;
        const bool axis = j.op == "liveAxisProjPnt01I";
        if ( !live_numbers( j.b, v ) || v.size() != ( axis ? 4u : 3u ) )
            return Result( j.id, "Invalid projection arguments", "" );
        const vec3d pt( v[0], v[1], v[2] );
        int surf = 0;
        double u = 0, w = 0;
        double d;
        if ( !axis ) d = vsp::ProjPnt01I( j.a, pt, surf, u, w );
        else d = vsp::AxisProjPnt01I( j.a, static_cast<int>( v[3] ), pt, surf, u, w );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + std::to_string( surf ) + "," + Num( u ) + "," + Num( w ) + "]" );
    }
    if ( j.op == "liveFindRST" || j.op == "liveFindRSTGuess" )
    {
        vector< double > v;
        if ( !live_numbers( j.b, v ) ) return Result( j.id, "Invalid RST query arguments", "" );
        const bool guess = j.op == "liveFindRSTGuess";
        if ( guess ? v.size() != 6 : v.size() != 3 ) return Result( j.id, "Invalid RST query arguments", "" );
        const vec3d pt( v[0], v[1], v[2] );
        double r = 0, s = 0, t = 0;
        const double d = guess
            ? vsp::FindRSTGuess( j.a, static_cast<int>( j.value ), pt, v[3], v[4], v[5], r, s, t )
            : vsp::FindRST( j.a, static_cast<int>( j.value ), pt, r, s, t );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + Num( r ) + "," + Num( s ) + "," + Num( t ) + "]" );
    }
    if ( j.op == "liveCompVecPnt01" || j.op == "liveCompVecNorm01" )
    {
        // b is the ID-free packet: [surface, u0..un-1, w0..wn-1] as decimals.
        vector< string > items;
        if ( !live_packet( j.b, items ) || items.size() < 3 || items.size() % 2 == 0 )
            return Result( j.id, "Invalid surface query arguments", "" );
        char *end = nullptr;
        const long index = std::strtol( items[0].c_str(), &end, 10 );
        if ( items[0].empty() || end != items[0].c_str() + items[0].size() ||
             index < std::numeric_limits<int>::min() || index > std::numeric_limits<int>::max() )
            return Result( j.id, "Invalid surface index", "" );
        const size_t half = ( items.size() - 1 ) / 2;
        vector< double > us, ws;
        for ( size_t i = 0; i < half; ++i )
        {
            const string &ut = items[1 + i], &wt = items[1 + half + i];
            char *ue = nullptr, *we = nullptr;
            const double u = std::strtod( ut.c_str(), &ue ), w = std::strtod( wt.c_str(), &we );
            if ( ut.empty() || ue != ut.c_str() + ut.size() || !std::isfinite( u ) ||
                 wt.empty() || we != wt.c_str() + wt.size() || !std::isfinite( w ) )
                return Result( j.id, "Invalid surface coordinate", "" );
            us.push_back( u ); ws.push_back( w );
        }
        const vector< vec3d > values = j.op == "liveCompVecPnt01"
            ? vsp::CompVecPnt01( j.a, static_cast<int>( index ), us, ws )
            : vsp::CompVecNorm01( j.a, static_cast<int>( index ), us, ws );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        const string out = LiveVec3dArray( values );
        if ( out.empty() ) return Result( j.id, "Surface query returned a non-finite point", "" );
        return Result( j.id, "", out );
    }
    if ( j.op == "liveProjPnt01" )
    {
        // b = surface + \x1f + x + \x1f + y + \x1f + z; no field contains the separator.
        vector< double > fields;
        size_t pos = 0;
        while ( pos <= j.b.size() )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            const string text = j.b.substr( pos, sep == string::npos ? string::npos : sep - pos );
            char *end = nullptr;
            const double value = std::strtod( text.c_str(), &end );
            if ( text.empty() || end != text.c_str() + text.size() || !std::isfinite( value ) )
                return Result( j.id, "Invalid projection arguments", "" );
            fields.push_back( value );
            if ( sep == string::npos ) break;
            pos = sep + 1;
        }
        if ( fields.size() != 4 ) return Result( j.id, "Invalid projection arguments", "" );
        double u = 0, w = 0;
        const double d = vsp::ProjPnt01( j.a, static_cast<int>( fields[0] ), vec3d( fields[1], fields[2], fields[3] ), u, w );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( d ) + "," + Num( u ) + "," + Num( w ) + "]" );
    }
    if ( j.op == "liveCompCurvature01" )
    {
        // b = surface + \x1f + w; value = u.
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos || !std::isfinite( j.value ) ) return Result( j.id, "Invalid curvature arguments", "" );
        char *end = nullptr;
        const long index = std::strtol( j.b.c_str(), &end, 10 );
        if ( end != j.b.c_str() + sep ) return Result( j.id, "Invalid surface index", "" );
        const string text = j.b.substr( sep + 1 );
        char *we = nullptr;
        const double w = std::strtod( text.c_str(), &we );
        if ( text.empty() || we != text.c_str() + text.size() || !std::isfinite( w ) )
            return Result( j.id, "Invalid surface coordinate", "" );
        double k1 = 0, k2 = 0, ka = 0, kg = 0;
        vsp::CompCurvature01( j.a, static_cast<int>( index ), j.value, w, k1, k2, ka, kg );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( k1 ) + "," + Num( k2 ) + "," + Num( ka ) + "," + Num( kg ) + "]" );
    }
    if ( j.op == "liveUWTess01" )
    {
        char *end = nullptr;
        const long index = std::strtol( j.b.c_str(), &end, 10 );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() ||
             index < std::numeric_limits<int>::min() || index > std::numeric_limits<int>::max() )
            return Result( j.id, "Invalid surface index", "" );
        vector< double > us, ws;
        vsp::GetUWTess01( j.a, static_cast<int>( index ), us, ws );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + LiveDoubleArray( us ) + "," + LiveDoubleArray( ws ) + "]" );
    }
    if ( j.op == "liveVSPAERORefWing" )
    {
        return Result( j.id, TakeErrors(), Quote( vsp::GetVSPAERORefWingID() ) );
    }
    if ( j.op == "liveVSPAEROSetRefWing" )
    {
        const string id = vsp::SetVSPAERORefWingID( j.a );
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
    if ( j.op == "liveVSPAEROMode" || j.op == "liveVSPAEROCGMode" )
    {
        const string id = j.op == "liveVSPAEROMode" ? vsp::GetVSPAEROModeID() : vsp::GetVSPAEROCGModeID();
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
    if ( j.op == "liveVSPAEROSetMode" || j.op == "liveVSPAEROSetCGMode" )
    {
        if ( j.op == "liveVSPAEROSetMode" ) vsp::SetVSPAEROModeID( j.a );
        else vsp::SetVSPAEROCGModeID( j.a );
        return Result( j.id, TakeErrors(), "null" );
    }
    if ( j.op == "liveVSPAEROPath" )
    {
        return Result( j.id, TakeErrors(), Quote( vsp::GetVSPAEROPath() ) );
    }
    if ( j.op == "liveVSPAEROAddCSGroup" )
    {
        if ( !BeginGuardedWrite() ) return;
        const string id = vsp::AddVSPAEROControlSurfaceGroup();
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control group", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", Quote( id ) );
    }
    if ( j.op == "liveVSPAEROAutoGroup" )
    {
        if ( !BeginGuardedWrite() ) return;
        vsp::AutoGroupVSPAEROControlSurfaces();
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control groups", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveVSPAERODeleteCSGroup" || j.op == "liveVSPAEROAddAllCSGroup" || j.op == "liveVSPAERORemoveAllCSGroup" )
    {
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < 0 || j.value > 2147483647.0 )
            return ParmWriteFailure( j.id, "Invalid control surface group index", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        const int index = static_cast<int>( j.value );
        if ( j.op == "liveVSPAERODeleteCSGroup" ) vsp::DeleteVSPAEROControlSurfaceGroup( index );
        else if ( j.op == "liveVSPAEROAddAllCSGroup" ) vsp::AddAllToVSPAEROControlSurfaceGroup( index );
        else vsp::RemoveAllFromVSPAEROControlSurfaceGroup( index );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control group", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveVSPAEROGetCSName" )
    {
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 || j.value > 2147483647.0 )
            return Result( j.id, "Invalid control surface group index", "" );
        return Result( j.id, TakeErrors(), Quote( vsp::GetVSPAEROControlGroupName( static_cast<int>( j.value ) ) ) );
    }
    if ( j.op == "liveVSPAEROSetCSName" )
    {
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 || j.value > 2147483647.0 )
            return ParmWriteFailure( j.id, "Invalid control surface group index", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::SetVSPAEROControlGroupName( j.a, static_cast<int>( j.value ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "VSPAERO control group name", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveVSPAEROOutput" )
    {
        return Result( j.id, "", Quote( GetSolverLog().Tail() ) );
    }
    if ( j.op == "liveVSPAEROKill" )
    {
        // Same flag the VSPAERO screen's Kill Solver button raises.
        VSPAEROMgrSingleton::getInstance().KillSolverOrSlicer();
        TakeErrors();
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveVSPAEROFiles" )
    {
        // The standard VSPAERO products for the current model name, with whether
        // each exists. Python needs this to tell "setup written" from "solver ran".
        const string model = vsp::GetVSPFileName();
        if ( model.empty() || model[0] != '/' )
            return Result( j.id, "VSPAERO needs an absolute model path; call SetVSP3FileName('/work/<name>.vsp3') first", "" );
        string base = model;
        const size_t dot = base.rfind( '.' );
        const size_t slash = base.find_last_of( "/\\" );
        if ( dot != string::npos && ( slash == string::npos || dot > slash ) ) base.erase( dot );
        const char *suffixes[] = { ".vspgeom", ".vspaero", ".groups", ".history", ".polar", ".lod", ".adb", ".adb.cases" };
        string out = "[";
        for ( size_t i = 0; i < sizeof( suffixes ) / sizeof( suffixes[0] ); ++i )
        {
            const string path = base + suffixes[i];
            FILE *f = fopen( path.c_str(), "rb" );
            long size = -1;
            if ( f )
            {
                fseek( f, 0, SEEK_END );
                size = ftell( f );
                fclose( f );
            }
            out += ( i ? "," : "" ) + string( "{\"path\":" ) + Quote( path ) +
                   ",\"exists\":" + ( size >= 0 ? "true" : "false" ) + ",\"size\":" + std::to_string( size ) + "}";
        }
        return Result( j.id, "", out + "]" );
    }
    if ( j.op == "liveNumMainSurfs" )
    {
        const int count = vsp::GetNumMainSurfs( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", std::to_string( count ) );
    }
    if ( j.op == "liveGeomDrawType" || j.op == "liveGeomDisplayType" )
    {
        const int type = j.op == "liveGeomDrawType" ? vsp::GetGeomDrawType( j.a ) : vsp::GetGeomDisplayType( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", std::to_string( type ) );
    }
    if ( j.op == "liveGeomSetDrawType" || j.op == "liveGeomSetDisplayType" )
    {
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < -2147483648.0 || j.value > 2147483647.0 )
            return ParmWriteFailure( j.id, "Invalid display type", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        if ( j.op == "liveGeomSetDrawType" ) vsp::SetGeomDrawType( j.a, static_cast<int>( j.value ) );
        else vsp::SetGeomDisplayType( j.a, static_cast<int>( j.value ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry display type", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveGeomWireColor" )
    {
        const vec3d color = vsp::GetGeomWireColor( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( color.x() ) + "," + Num( color.y() ) + "," + Num( color.z() ) + "]" );
    }
    if ( j.op == "liveGeomSetWireColor" )
    {
        // b carries three unit-separated 0-255 channels; they contain no separator.
        vector< double > channels;
        size_t pos = 0;
        while ( channels.size() < 3 )
        {
            const size_t sep = j.b.find( '\x1f', pos );
            if ( sep == string::npos ) break;
            const string text = j.b.substr( pos, sep - pos );
            char *end = nullptr;
            const double value = std::strtod( text.c_str(), &end );
            if ( text.empty() || end != text.c_str() + text.size() || !std::isfinite( value ) || std::floor( value ) != value )
                return ParmWriteFailure( j.id, "Invalid wire colour", "not_written", "null" );
            channels.push_back( value );
            pos = sep + 1;
        }
        const string last = j.b.substr( pos );
        char *end = nullptr;
        const double tail = std::strtod( last.c_str(), &end );
        if ( last.empty() || end != last.c_str() + last.size() || !std::isfinite( tail ) || std::floor( tail ) != tail )
            return ParmWriteFailure( j.id, "Invalid wire colour", "not_written", "null" );
        channels.push_back( tail );
        if ( channels.size() != 3 ) return ParmWriteFailure( j.id, "Invalid wire colour", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::SetGeomWireColor( j.a, static_cast<int>( channels[0] ), static_cast<int>( channels[1] ), static_cast<int>( channels[2] ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry wire colour", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveGeomMaterial" )
    {
        const string name = vsp::GetGeomMaterialName( j.a );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( name ) );
    }
    if ( j.op == "liveGeomSetMaterial" )
    {
        if ( !BeginGuardedWrite() ) return;
        vsp::SetGeomMaterialName( j.a, j.b );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry material", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveGeomBBoxMin" || j.op == "liveGeomBBoxMax" )
    {
        // value holds the main surface index; b is "1" for the absolute frame.
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < -2147483648.0 || j.value > 2147483647.0 )
            return Result( j.id, "Invalid main surface index", "" );
        if ( j.b != "1" && j.b != "0" ) return Result( j.id, "Invalid reference frame", "" );
        const int surf = static_cast<int>( j.value );
        const bool absolute = j.b == "1";
        const vec3d v = j.op == "liveGeomBBoxMin" ? vsp::GetGeomBBoxMin( j.a, surf, absolute )
                                                  : vsp::GetGeomBBoxMax( j.a, surf, absolute );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( v.x() ) + "," + Num( v.y() ) + "," + Num( v.z() ) + "]" );
    }
    if ( j.op == "liveUpdateGeom" || j.op == "liveSetGeomParent" ||
         j.op == "liveCopyGeom" || j.op == "liveCutGeom" || j.op == "livePasteGeom" )
    {
        if ( j.op == "liveCutGeom" && ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value ||
             j.value < 0 || j.value >= vsp::CLONE_DELETE_NUM_TYPES ) )
            return ParmWriteFailure( j.id, "Invalid clone_delete", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vector< string > pasted;
        if ( j.op == "liveUpdateGeom" ) vsp::UpdateGeom( j.a );
        else if ( j.op == "liveSetGeomParent" ) vsp::SetGeomParent( j.a, j.b );
        else if ( j.op == "liveCopyGeom" ) vsp::CopyGeomToClipboard( j.a );
        else if ( j.op == "liveCutGeom" ) vsp::CutGeomToClipboard( j.a, static_cast<int>( j.value ) );
        else pasted = vsp::PasteGeomClipboard( j.a );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry edit", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", j.op == "livePasteGeom" ? LiveStringArray( pasted ) : "null" );
    }
    if ( j.op == "liveCloneGeomVec" || j.op == "liveDeleteGeomVec" )
    {
        // a is the same length-prefixed packet as the analysis inputs: count,
        // then byte lengths and payloads. b is the clone name suffix.
        vector< string > ids;
        if ( !live_packet( j.a, ids ) || ids.empty() ) return Result( j.id, "Invalid geometry ID list", "" );
        for ( const string &id : ids ) if ( id.empty() ) return Result( j.id, "Invalid geometry ID list", "" );
        if ( j.op == "liveDeleteGeomVec" )
        {
            if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 ||
                 j.value >= vsp::CLONE_DELETE_NUM_TYPES )
                return ParmWriteFailure( j.id, "Invalid clone_delete", "not_written", "null" );
        }
        if ( !BeginGuardedWrite() ) return;
        vector< string > clones;
        if ( j.op == "liveCloneGeomVec" ) clones = vsp::CloneGeomVec( ids, j.b );
        else vsp::DeleteGeomVec( ids, static_cast<int>( j.value ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Geometry list edit", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", j.op == "liveCloneGeomVec" ? LiveStringArray( clones ) : "null" );
    }
    if ( j.op == "liveCopyPasteSet" )
    {
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 ) return ParmWriteFailure( j.id, "Invalid set index", "not_written", "null" );
        char *end = nullptr;
        const long paste = std::strtol( j.b.c_str(), &end, 10 );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() || paste < 0 || paste > 2147483647L )
            return ParmWriteFailure( j.id, "Invalid set index", "not_written", "null" );
        if ( !BeginGuardedWrite() ) return;
        vsp::CopyPasteSet( static_cast<int>( j.value ), static_cast<int>( paste ) );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Set copy", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveGeomSetCollection" )
    {
        if ( !std::isfinite( j.value ) || std::floor( j.value ) != j.value || j.value < 0 || j.value > 2147483647.0 )
            return Result( j.id, "Invalid set index", "" );
        const string id = vsp::GetGeomSetCollection( static_cast<int>( j.value ) );
        return Result( j.id, TakeErrors(), Quote( id ) );
    }
    if ( j.op == "liveSetGeomName" )
    {
        // Same refusal as native for self-naming geometries; byte cap keeps the
        // request and the model's automatic naming bounded.
        if ( j.a.empty() ) return Result( j.id, "Invalid geometry ID", "" );
        if ( j.b.empty() || j.b.size() > 256 ) return Result( j.id, "Geometry name must be 1 to 256 bytes", "" );
        vsp::SetGeomName( j.a, j.b );
        string err = TakeErrors();
        Watch( "Rename", true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        const string actual = vsp::GetGeomName( j.a );
        string read_err = TakeErrors();
        if ( !read_err.empty() ) return Result( j.id, read_err, "" );
        if ( actual != j.b ) return Result( j.id, "Readback differs after rename: " + actual, "" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "liveUpdate" )
    {
        vsp::Update();
        if ( vsp::ErrorMgrSingleton::getInstance().GetNumTotalErrors() )
            return Result( j.id, vsp::ErrorMgrSingleton::getInstance().PopLastError().GetErrorString(), "" );
        return Result( j.id, "", "null" );
    }
    if ( j.op == "geomTypes" )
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
    if ( j.op == "bbox" )
    {
        string err;
        string box = BBoxJson( j.a == "all", j.guarded ? &err : nullptr );
        return Result( j.id, err, box );
    }
    if ( j.op == "mesh" )
    {
        vector< uint8_t > b = MeshBytes( j.a );
        {
            std::lock_guard< std::mutex > lock( g_Mutex );
            g_Binary[j.id] = std::move( b );
        }
        return Result( j.id, "", "", true );
    }
    if ( j.op == "guardedUpdate" )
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
    if ( j.op == "guardedSetGeomName" )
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
    if ( j.op == "guardedDeleteGeom" )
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
    if ( j.op == "addGeom" )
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
    if ( j.op == "liveDeleteGeom" )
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
    if ( j.op == "deleteGeoms" )
    {
        vsp::DeleteGeomVec( SplitCsv( j.a ) );
        vsp::Update();
        string err = TakeErrors();
        Watch( "Delete", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
    if ( j.op == "geomSetParm" || j.op == "xsecSetParm" )
    {
        return ScopedParmWrite( j, j.op == "xsecSetParm" );
    }
    if ( j.op == "setParm" )
    {
        vsp::SetParmValUpdate( j.a, j.value );
        string err = TakeErrors();
        Watch( "Parameter change", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
    if ( j.op == "move" )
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
    if ( j.op == "duplicate" )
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
    if ( j.op == "drawType" )
    {
        for ( const string &id : SplitCsv( j.a ) )
        {
            vsp::SetGeomDrawType( id, (int)j.value );
        }
        string err = TakeErrors();
        Watch( "Draw type", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
    if ( j.op == "rotate" )
    {
        vector< string > c = SplitCsv( j.b );
        vec3d axis( c.size() > 0 ? atof( c[0].c_str() ) : 0, c.size() > 1 ? atof( c[1].c_str() ) : 0,
                    c.size() > 2 ? atof( c[2].c_str() ) : 0 );
        vsp::MirrorRotateGeoms( SplitCsv( j.a ), axis, j.value );
        string err = TakeErrors();
        Watch( "Rotate", true );
        return Result( j.id, err, "{\"ok\":true}" );
    }
    if ( j.op == "origin" )
    {
        vec3d p = vsp::MirrorGeomOrigin( j.a );
        string err = TakeErrors();
        char buf[128];
        snprintf( buf, sizeof( buf ), "[%.17g,%.17g,%.17g]", p.x(), p.y(), p.z() );
        return Result( j.id, err, buf );
    }
    if ( j.op == "newModel" )
    {
        vsp::ClearVSPModel();
        string err = TakeErrors();
        if ( err.empty() )
        {
            vsp::Update();
            err = TakeErrors();
        }
        if ( !err.empty() )
        {
            // Clear or update may already have changed the model.
            g_Dirty = true;
            Watch( "New", true );
            return Result( j.id, err, "" );
        }
        g_Dirty = false;
        Watch( "New", true );
        g_Dirty = false;
        return Result( j.id, "", "{\"ok\":true}" );
    }
    if ( j.op == "syncProbeFile" )
    {
        // Fixed diagnostic only: never accept a user path or touch a linked/model file.
        const string prefix = "/tmp/webvsp-sync-probe-";
        const string suffix = ".txt";
        if ( j.a.size() != prefix.size() + 32 + suffix.size() || j.a.compare( 0, prefix.size(), prefix ) ||
             j.a.compare( j.a.size() - suffix.size(), suffix.size(), suffix ) ||
             !std::all_of( j.a.begin() + prefix.size(), j.a.end() - suffix.size(), []( char c ) { return ( c >= '0' && c <= '9' ) || ( c >= 'a' && c <= 'f' ); } ) )
            return Result( j.id, "Invalid diagnostic scratch path", "" );
        FILE *in = fopen( j.a.c_str(), "rb" );
        if ( !in ) return Result( j.id, "Diagnostic scratch file not found", "" );
        char buf[128];
        size_t count = fread( buf, 1, sizeof( buf ), in );
        const bool read_failed = ferror( in ) || !feof( in );
        fclose( in );
        if ( read_failed || string( buf, count ) != "python-to-openvsp\n" ) return Result( j.id, "Diagnostic input mismatch", "" );
        FILE *out = fopen( j.a.c_str(), "wb" );
        if ( !out ) return Result( j.id, "Diagnostic output open failed", "" );
        const string response = "openvsp-to-python\n";
        bool ok = fwrite( response.data(), 1, response.size(), out ) == response.size();
        if ( fclose( out ) != 0 ) ok = false;
        if ( !ok ) return Result( j.id, "Diagnostic output write failed", "" );
        return Result( j.id, "", "{\"matched\":true}" );
    }
    if ( j.op == "readFile" )
    {
        vsp::ClearVSPModel();
        string err = TakeErrors();
        if ( err.empty() )
        {
            vsp::ReadVSPFile( j.a );
            err = TakeErrors();
        }
        if ( err.empty() )
        {
            vsp::Update();
            err = TakeErrors();
        }
        if ( !err.empty() )
        {
            // The old model was cleared; a failed read is not rolled back.
            g_Dirty = true;
            Watch( "Open", true );
            return Result( j.id, err, "" );
        }
        Watch( "Open", true );
        g_Dirty = false;
        return Result( j.id, "", "{\"ok\":true}" );
    }
    if ( j.op == "writeFile" )
    {
        // A script may write into a folder it created on the Python side only;
        // make the engine's parent folders first.
        {
            const size_t slash = j.a.find_last_of( '/' );
            if ( slash != string::npos && slash > 0 )
            {
                string current;
                size_t pos = 1;
                while ( pos <= slash )
                {
                    const size_t next = j.a.find( '/', pos );
                    if ( next == string::npos || next > slash ) break;
                    current = j.a.substr( 0, next );
                    mkdir( current.c_str(), 0755 );
                    pos = next + 1;
                }
            }
        }
        vsp::SetVSP3FileName( j.a );
        string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        vsp::WriteVSPFile( j.a );
        err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        g_Dirty = false;
        Emit( "{\"type\":\"saved\",\"fileName\":" + Quote( j.a ) + "}" );
        return Result( j.id, "", "{\"path\":" + Quote( j.a ) + "}" );
    }
    if ( j.op == "setVspFileName" )
    {
        if ( j.a.empty() ) return Result( j.id, "Invalid file name", "" );
        vsp::SetVSP3FileName( j.a );
        string err = TakeErrors();
        Watch( "Rename model file", false );
        return Result( j.id, err, "null" );
    }
    if ( j.op == "liveXSecSurfXForm" || j.op == "liveSetXSecSurfXForm" )
    {
        // Matrix4d has no bridgeable value: the page sends and receives 16
        // numbers as four rows.
        if ( j.op == "liveXSecSurfXForm" )
        {
            const Matrix4d mat = vsp::GetXSecSurfGlobalXForm( j.a );
            const string err = TakeParmErrors( true );
            if ( !err.empty() ) return Result( j.id, err, "" );
            double m[16];
            mat.getMat( m );
            string out = "[";
            for ( int r = 0; r < 4; ++r )
            {
                out += r ? ",[" : "[";
                for ( int c = 0; c < 4; ++c )
                {
                    if ( !std::isfinite( m[r * 4 + c] ) ) return Result( j.id, "Non-finite matrix result", "" );
                    out += ( c ? "," : "" ) + Num( m[r * 4 + c] );
                }
                out += "]";
            }
            return Result( j.id, "", out + "]" );
        }
        vector< string > items;
        if ( !live_packet( j.b, items ) || items.size() != 4 )
            return Result( j.id, "Invalid matrix argument", "" );
        double m[16];
        for ( size_t r = 0; r < 4; ++r )
        {
            size_t pos = 0;
            for ( size_t c = 0; c < 4; ++c )
            {
                const size_t comma = items[r].find( ',', pos );
                const string entry = items[r].substr( pos, comma == string::npos ? string::npos : comma - pos );
                char *end = nullptr;
                const double value = std::strtod( entry.c_str(), &end );
                if ( entry.empty() || end != entry.c_str() + entry.size() || !std::isfinite( value ) )
                    return Result( j.id, "Invalid matrix argument", "" );
                m[r * 4 + c] = value;
                if ( c < 3 )
                {
                    if ( comma == string::npos ) return Result( j.id, "Invalid matrix argument", "" );
                    pos = comma + 1;
                }
                else if ( comma != string::npos ) return Result( j.id, "Invalid matrix argument", "" );
            }
        }
        Matrix4d mat;
        mat.initMat( m );
        vsp::SetXSecSurfGlobalXForm( j.a, mat );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
    // ---- Vector surface queries: C++ out-parameters as JSON arrays --------
    // Each op takes a length-prefixed packet in b: the surface index first, then
    // the call's own items (point lists, coordinate lists, an axis index). The
    // out-parameters come back under fixed keys.
    if ( j.op == "liveVecProjPnt01" || j.op == "liveVecAxisProjPnt01" || j.op == "liveVecFindRST" ||
         j.op == "liveVecConvertRSTtoLMN" || j.op == "liveVecConvertLMNtoRST" || j.op == "liveVecCurvature01" )
    {
        vector< string > items;
        if ( !live_packet( j.b, items ) || items.size() < 2 )
            return Result( j.id, "Invalid vector query arguments", "" );
        auto as_index = [ & ]( size_t i, int &out )
        {
            char *end = nullptr;
            const long value = std::strtol( items[i].c_str(), &end, 10 );
            if ( items[i].empty() || end != items[i].c_str() + items[i].size() ||
                 value < -2147483648L || value > 2147483647L ) return false;
            out = static_cast< int >( value );
            return true;
        };
        auto as_doubles = [ & ]( size_t i, vector< double > &out )
        {
            out.clear();
            size_t pos = 0;
            while ( pos <= items[i].size() )
            {
                const size_t nl = items[i].find( '\n', pos );
                const string entry = items[i].substr( pos, nl == string::npos ? string::npos : nl - pos );
                if ( !entry.empty() )
                {
                    char *end = nullptr;
                    const double value = std::strtod( entry.c_str(), &end );
                    if ( end != entry.c_str() + entry.size() || !std::isfinite( value ) ) return false;
                    out.push_back( value );
                }
                if ( nl == string::npos ) break;
                pos = nl + 1;
            }
            return true;
        };
        auto as_points = [ & ]( size_t i, vector< vec3d > &out )
        {
            out.clear();
            size_t pos = 0;
            while ( pos <= items[i].size() )
            {
                const size_t nl = items[i].find( '\n', pos );
                const string entry = items[i].substr( pos, nl == string::npos ? string::npos : nl - pos );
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
        };
        // Non-finite entries become null rather than failing the whole query: a
        // sharp edge makes the curvature NaN at that point, and the caller still
        // needs the other points' values.
        auto arrays_json = [ & ]( const vector< string > &keys, const vector< vector< double > > &values )
        {
            string out = "{";
            for ( size_t i = 0; i < keys.size(); ++i )
            {
                string encoded = "[";
                for ( size_t k = 0; k < values[i].size(); ++k )
                {
                    if ( k ) encoded += ",";
                    encoded += std::isfinite( values[i][k] ) ? Num( values[i][k] ) : string( "null" );
                }
                encoded += "]";
                out += ( i ? "," : "" ) + Quote( keys[i] ) + ":" + encoded;
            }
            return out + "}";
        };

        int surf = 0;
        if ( !as_index( 0, surf ) ) return Result( j.id, "Invalid surface index", "" );
        if ( j.op == "liveVecConvertRSTtoLMN" || j.op == "liveVecConvertLMNtoRST" )
        {
            vector< double > first, second, third;
            if ( !as_doubles( 1, first ) || !as_doubles( 2, second ) || !as_doubles( 3, third ) )
                return Result( j.id, "Invalid numeric list", "" );
            vector< double > outFirst, outSecond, outThird;
            if ( j.op == "liveVecConvertRSTtoLMN" )
                vsp::ConvertRSTtoLMNVec( j.a, surf, first, second, third, outFirst, outSecond, outThird );
            else
                vsp::ConvertLMNtoRSTVec( j.a, surf, first, second, third, outFirst, outSecond, outThird );
            string err = TakeParmErrors( true );
            if ( !err.empty() ) return Result( j.id, err, "" );
            const vector< string > keys = j.op == "liveVecConvertRSTtoLMN"
                ? vector< string >{ "l", "m", "n" } : vector< string >{ "r", "s", "t" };
            return Result( j.id, "", arrays_json( keys, { outFirst, outSecond, outThird } ) );
        }
        if ( j.op == "liveVecCurvature01" )
        {
            vector< double > us, ws;
            if ( !as_doubles( 1, us ) || !as_doubles( 2, ws ) )
                return Result( j.id, "Invalid numeric list", "" );
            vector< double > k1, k2, ka, kg;
            vsp::CompVecCurvature01( j.a, surf, us, ws, k1, k2, ka, kg );
            const string err = TakeParmErrors( true );
            if ( !err.empty() ) return Result( j.id, err, "" );
            return Result( j.id, "", arrays_json( { "k1", "k2", "ka", "kg" }, { k1, k2, ka, kg } ) );
        }

        vector< vec3d > points;
        size_t next = 1;
        int iaxis = 0;
        if ( j.op == "liveVecAxisProjPnt01" )
        {
            if ( !as_index( 1, iaxis ) ) return Result( j.id, "Invalid axis index", "" );
            next = 2;
        }
        if ( !as_points( next, points ) ) return Result( j.id, "Invalid point list", "" );
        next += 1;
        vector< double > a0, b0;
        const bool guess = items.size() > next;
        if ( guess )
        {
            if ( !as_doubles( next, a0 ) ) return Result( j.id, "Invalid numeric list", "" );
            next += 1;
            if ( j.op == "liveVecProjPnt01" || j.op == "liveVecAxisProjPnt01" || j.op == "liveVecFindRST" )
            {
                if ( next >= items.size() || !as_doubles( next, b0 ) )
                    return Result( j.id, "Invalid numeric list", "" );
                next += 1;
            }
        }
        // FindRSTVecGuess takes three starting lists; reuse a0/b0 and the rest.
        vector< double > c0;
        if ( guess && j.op == "liveVecFindRST" && items.size() > next )
        {
            if ( !as_doubles( next, c0 ) ) return Result( j.id, "Invalid numeric list", "" );
            next += 1;
        }
        if ( next != items.size() ) return Result( j.id, "Invalid vector query arguments", "" );

        vector< double > first, second, third, fourth;
        if ( j.op == "liveVecProjPnt01" )
        {
            if ( guess ) vsp::ProjVecPnt01Guess( j.a, surf, points, a0, b0, first, second, third );
            else vsp::ProjVecPnt01( j.a, surf, points, first, second, third );
        }
        else if ( j.op == "liveVecAxisProjPnt01" )
        {
            if ( guess ) vsp::AxisProjVecPnt01Guess( j.a, surf, iaxis, points, a0, b0, first, second, third );
            else vsp::AxisProjVecPnt01( j.a, surf, iaxis, points, first, second, third );
        }
        else if ( guess )
            vsp::FindRSTVecGuess( j.a, surf, points, a0, b0, c0, first, second, third, fourth );
        else
            vsp::FindRSTVec( j.a, surf, points, first, second, third, fourth );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", j.op == "liveVecFindRST"
            ? arrays_json( { "r", "s", "t", "d" }, { first, second, third, fourth } )
            : arrays_json( { "u", "w", "d" }, { first, second, third } ) );
    }
    if ( j.op == "liveBBoxSet" || j.op == "liveScaleIndependentBBoxSet" )
    {
        // GetBBoxSet / GetScaleIndependentBBoxSet return six doubles by
        // reference; the page gets them as one JSON object.
        char *end = nullptr;
        const long setIndex = std::strtol( j.a.c_str(), &end, 10 );
        if ( j.a.empty() || end != j.a.c_str() + j.a.size() ||
             setIndex < -2147483648L || setIndex > 2147483647L )
            return Result( j.id, "Invalid set index", "" );
        double xmin = 0, ymin = 0, zmin = 0, xlen = 0, ylen = 0, zlen = 0;
        const bool ok = j.op == "liveBBoxSet"
            ? vsp::GetBBoxSet( static_cast< int >( setIndex ), xmin, ymin, zmin, xlen, ylen, zlen )
            : vsp::GetScaleIndependentBBoxSet( static_cast< int >( setIndex ), xmin, ymin, zmin, xlen, ylen, zlen );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", string( "{\"ok\":" ) + ( ok ? "true" : "false" ) + ",\"box\":[" +
            Num( xmin ) + "," + Num( ymin ) + "," + Num( zmin ) + "," +
            Num( xlen ) + "," + Num( ylen ) + "," + Num( zlen ) + "]}" );
    }
    if ( j.op == "liveAtmosphere" )
    {
        // CalcAtmosphere fills four doubles by reference.
        char *e1 = nullptr, *e2 = nullptr;
        const double alt = std::strtod( j.a.c_str(), &e1 );
        const double delta = std::strtod( j.b.c_str(), &e2 );
        if ( j.a.empty() || e1 != j.a.c_str() + j.a.size() || !std::isfinite( alt ) ||
             j.b.empty() || e2 != j.b.c_str() + j.b.size() || !std::isfinite( delta ) )
            return Result( j.id, "Invalid atmosphere argument", "" );
        double temp = 0, pres = 0, presRatio = 0, rhoRatio = 0;
        vsp::CalcAtmosphere( alt, delta, static_cast< int >( j.value ), temp, pres, presRatio, rhoRatio );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "[" + Num( temp ) + "," + Num( pres ) + "," +
            Num( presRatio ) + "," + Num( rhoRatio ) + "]" );
    }
    if ( j.op == "liveFeaMesh" || j.op == "liveFeaMeshByID" )
    {
        // ComputeFeaMesh is natively overloaded, so the generic signature table
        // cannot name it; these two ops keep the overloads apart.
        char *end = nullptr;
        const long number = std::strtol( j.b.c_str(), &end, 10 );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() ||
             number < -2147483648L || number > 2147483647L )
            return Result( j.id, "Invalid FEA mesh argument", "" );
        if ( j.op == "liveFeaMesh" )
            vsp::ComputeFeaMesh( j.a, static_cast< int >( number ), static_cast< int >( j.value ) );
        else
            vsp::ComputeFeaMesh( j.a, static_cast< int >( j.value ) );
        return Result( j.id, TakeErrors(), "null" );
    }
    if ( j.op == "getVspFileName" )
    {
        return Result( j.id, "", Quote( vsp::GetVSPFileName() ) );
    }
    if ( j.op == "importFile" )
    {
        // b = IMPORT_TYPE; parent geometry is not supported by this bridge.
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid import request", "" );
        int type = 0;
        try { type = std::stoi( j.b ); } catch ( ... ) { return Result( j.id, "Invalid import type", "" ); }
        const string id = vsp::ImportFile( j.a, type, "" );
        string err = TakeErrors();
        if ( err.empty() )
        {
            vsp::Update();
            err = TakeErrors();
        }
        Watch( "Import", true );
        return Result( j.id, err, Quote( id ) );
    }
    if ( j.op == "exportFile" )
    {
        // b = EXPORT_TYPE; value = set. Optional native arguments keep their defaults.
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid export request", "" );
        int type = 0;
        try { type = std::stoi( j.b ); } catch ( ... ) { return Result( j.id, "Invalid export type", "" ); }
        const int set = static_cast< int >( j.value );
        const string out = vsp::ExportFile( j.a, set, type );
        string err = TakeErrors();
        Watch( "Export", false );
        return Result( j.id, err, Quote( out ) );
    }
    if ( j.op == "snapshot" )
    {
        // Autosave: write a copy of the model to a path. WriteVSPFile renames the model (and its
        // export file names) to the path, so put the model's own name back afterwards. The unsaved
        // state is kept, and no "saved" event is sent.
        const string name = vsp::GetVSPFileName();
        const bool dirty = g_Dirty;
        vsp::WriteVSPFile( j.a );
        string err = TakeErrors();
        vsp::SetVSP3FileName( name );
        string restore_err = TakeErrors();
        g_Dirty = dirty;
        if ( !err.empty() ) return Result( j.id, err, "" );
        if ( !restore_err.empty() ) return Result( j.id, restore_err, "" );
        return Result( j.id, "", "{\"path\":" + Quote( j.a ) + ",\"name\":" + Quote( name ) + "}" );
    }
    if ( j.op == "agentApplySnapshot" )
    {
        if ( !j.guarded ) return Result( j.id, "agentApplySnapshot requires a model guard", "" );
        const string prefix = "/tmp/webvsp-agent-design-";
        auto scratch = [&]( const string &path, const string &suffix )
        {
            if ( path.size() != prefix.size() + 36 + suffix.size() ||
                 path.compare( 0, prefix.size(), prefix ) || path.compare( path.size() - suffix.size(), suffix.size(), suffix ) ) return false;
            return std::all_of( path.begin() + prefix.size(), path.end() - suffix.size(), []( char c ) {
                return c == '-' || ( c >= '0' && c <= '9' ) || ( c >= 'a' && c <= 'f' );
            } );
        };
        if ( !scratch( j.a, "-candidate.vsp3" ) || !scratch( j.b, "-expected.vsp3" ) )
            return ParmWriteFailure( j.id, "Invalid Agent snapshot scratch path", "not_written", "null" );
        struct stat candidate_info{}, base_info{};
        if ( lstat( j.a.c_str(), &candidate_info ) || lstat( j.b.c_str(), &base_info ) ||
             !S_ISREG( candidate_info.st_mode ) || !S_ISREG( base_info.st_mode ) ||
             candidate_info.st_size <= 0 || base_info.st_size <= 0 ||
             candidate_info.st_size > 3 * 1024 * 1024 || base_info.st_size > 3 * 1024 * 1024 )
            return ParmWriteFailure( j.id, "Candidate or base snapshot is unavailable", "not_written", "null" );
        auto stale = [&]() {
            PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                ",\"ok\":false,\"error\":\"The live model no longer matches the candidate base\",\"code\":\"STALE_BASE\","
                "\"outcome\":\"not_written\",\"actual\":null}" );
        };
        if ( j.value != static_cast<double>(g_Rev) ) return stale();
        const string name = vsp::GetVSPFileName();
        const bool dirty = g_Dirty;
        const string path = "/tmp/webvsp-agent-design-base.vsp3";
        // Serialize using the same path as the original capture. This also picks up
        // native changes not yet observed by the model-event watcher (e.g. analysis settings).
        struct RemoveCopy { const string &path; ~RemoveCopy() { std::remove( path.c_str() ); } } cleanup{ path };
        vsp::WriteVSPFile( path );
        DrainedErrors captured = TakeWriteErrors();
        vsp::SetVSP3FileName( name );
        DrainedErrors restored = TakeWriteErrors();
        if ( captured.had_errors || restored.had_errors )
            return ParmWriteFailure( j.id, "Unable to serialize the current model for comparison", "not_written", "null" );
        auto identical = []( const string &a, const string &b )
        {
            FILE *left = fopen( a.c_str(), "rb" ), *right = fopen( b.c_str(), "rb" );
            bool match = left && right;
            while ( match )
            {
                char l[8192], r[8192];
                const size_t got_left = fread( l, 1, sizeof l, left ), got_right = fread( r, 1, sizeof r, right );
                match = got_left == got_right && !ferror( left ) && !ferror( right ) && !memcmp( l, r, got_left );
                if ( got_left < sizeof l ) break;
            }
            if ( left ) fclose( left );
            if ( right ) fclose( right );
            return match;
        };
        if ( j.value != static_cast<double>(g_Rev) || !identical( path, j.b ) ) return stale();
        if ( !BeginGuardedWrite() ) return;
        auto load_copy = [&]( const string &source )
        {
            vsp::ClearVSPModel();
            if ( TakeWriteErrors().had_errors ) return false;
            vsp::ReadVSPFile( source );
            if ( TakeWriteErrors().had_errors ) return false;
            vsp::SetVSP3FileName( name );
            if ( TakeWriteErrors().had_errors ) return false;
            vsp::Update();
            return !TakeWriteErrors().had_errors;
        };
        if ( !load_copy( j.a ) )
        {
            // Only restore the snapshot taken by this very engine job. No other
            // engine or GUI job can run in the gap after the comparison.
            const bool recovered = load_copy( path );
            Watch( "Candidate apply failed", true );
            g_Dirty = recovered ? dirty : true;
            return ParmWriteFailure( j.id, recovered ? "Candidate load failed; the base copy was restored" :
                "Candidate load and base restore failed; inspect the current model", "unknown", "null" );
        }
        g_Dirty = true;
        Watch( "Apply Agent candidate", true );
        return Result( j.id, "", "{\"ok\":true}" );
    }
    if ( j.op == "restoreSnapshot" )
    {
        // Autosave restore: load the snapshot as an unsaved, unlinked model.
        vsp::ClearVSPModel();
        string err = TakeErrors();
        if ( err.empty() )
        {
            vsp::ReadVSPFile( j.a );
            err = TakeErrors();
        }
        if ( err.empty() )
        {
            // Browser file handles are not restored with the autosave. Never leave the old
            // virtual path as the Save target: it would silently write only to memory.
            vsp::SetVSP3FileName( "Unnamed.vsp3" );
            err = TakeErrors();
        }
        if ( err.empty() )
        {
            vsp::Update();
            err = TakeErrors();
        }
        g_Dirty = true;
        Watch( "Restore", true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", "{\"ok\":true}" );
    }
    if ( j.op == "pick" )
    {
        vsp::MirrorPickGeom( j.a, j.b == "1" );
        return Result( j.id, TakeErrors(), "{\"ok\":true}" );
    }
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

} // namespace

//==== Engine thread ====//

int main()
{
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
    // OpenVSP discovers custom components by scanning "CustomScripts" folders.
    // The browser has none, so write the embedded examples there before the
    // first scan (the scan itself runs once, lazily, on the first type query).
    {
        static const char *dirs[] = { "/CustomScripts", "/CustomScripts/" };
        ( void ) dirs;
        mkdir( "/CustomScripts", 0755 );
        for ( int i = 0; i < kCustomScriptCount; ++i )
        {
            const string path = string( "/CustomScripts/" ) + kCustomScripts[i].name;
            if ( FILE *f = fopen( path.c_str(), "wb" ) )
            {
                fwrite( kCustomScripts[i].body, 1, strlen( kCustomScripts[i].body ), f );
                fclose( f );
            }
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
        ExpireSyncResultsFixture();
        if ( g_Gui )
        {
            vsp::MirrorPump( 0.005 );
        }
        else
        {
            std::this_thread::sleep_for( std::chrono::milliseconds( 5 ) );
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
}

void CallGuarded( int id, const string &op, const string &a, const string &b, double value,
                  const string &expected_epoch )
{
    // The guard travels in the very same queued job as the operation, not a separate request.
    std::lock_guard< std::mutex > lock( g_Mutex );
    g_Jobs.push_back( { id, op, a, b, value, true, expected_epoch } );
}

void MirrorEvent( const string &json )
{
    vsp::MirrorPostEvent( json ); // thread-safe: queued for the engine thread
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
    out += "],\"mirror\":" + vsp::MirrorTakeOutput() + ",\"proc\":" + WebProcess::TakeRequests() + "}";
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
