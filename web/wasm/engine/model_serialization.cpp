#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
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

string ModelJson( string *err  )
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
string BBoxJson( bool all , string *err  )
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


}
