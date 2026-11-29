#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{

void NativeControlOutlines( const Job &j )
{
    Vehicle *vehicle = VehicleMgr.GetVehicle();
    const vector<string> ids = vsp::FindGeoms();
    if ( !vehicle || ids.size() > 64 ) return Result( j.id, "Control outlines require at most 64 geometries", "" );
    string json = "[";
    size_t total = 0, count = 0;
    for ( const auto &id : ids )
    {
        Geom *geom = vehicle->FindGeom( id );
        if ( !geom ) continue;
        for ( SubSurface *surface : geom->GetSubSurfVec() )
        {
            if ( !surface || surface->GetType() != vsp::SS_CONTROL ) continue;
            // Draw the native control boundary, hinge and arrows, including all
            // symmetric copies, rather than approximating a chord-fraction box.
            surface->UpdateDrawObjs();
            vector<DrawObj*> objects;
            surface->LoadDrawObjs( objects );
            string points = "[";
            size_t n = 0;
            for ( DrawObj *object : objects )
            {
                if ( !object || object->m_Type != DrawObj::VSP_LINES ) continue;
                if ( object->m_PntVec.size() % 2 ) return Result( j.id, "Invalid native line segments", "" );
                for ( const auto &point : object->m_PntVec )
                {
                    if ( ++total > 100000 || !std::isfinite( point.x() ) || !std::isfinite( point.y() ) || !std::isfinite( point.z() ) )
                        return Result( j.id, "Invalid or oversized control outline", "" );
                    points += ( n++ ? "," : "" ) + string( "[" ) + Num( point.x() ) + "," + Num( point.y() ) + "," + Num( point.z() ) + "]";
                }
            }
            json += ( count++ ? "," : "" ) + string( "{\"geometry_id\":" ) + Quote( id ) + ",\"subsurface_id\":" + Quote( surface->GetID() ) +
                ",\"name\":" + Quote( surface->GetName() ) + ",\"segments\":" + points + "]}";
        }
    }
    Result( j.id, TakeParmErrors( false ), json + "]" );
}

  // both surfaces and stations per surface in the response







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


}
