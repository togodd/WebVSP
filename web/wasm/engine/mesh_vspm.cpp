#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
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


}
