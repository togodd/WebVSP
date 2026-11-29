#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
bool TrySurfaceOps( const Job &j )
{

    if ( j.op == "liveCompPnt01" || j.op == "liveCompNorm01" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveEditXSecCtrl" )
    {
        [&]() {
{
        const vector< vec3d > points = vsp::GetEditXSecCtrlVec( j.a, j.b != "0" );
        const string err = TakeErrors();
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", LiveVec3dArray( points ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveEditXSecSetPnts" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveEditXSecSplit" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) ) return Result( j.id, "Invalid split coordinate", "" );
        if ( !BeginGuardedWrite() ) return;
        const int index = vsp::EditXSecSplit01( j.a, j.value );
        DrainedErrors errors = TakeWriteErrors();
        Watch( "Edit curve split", true );
        if ( errors.had_errors ) return ParmWriteFailure( j.id, errors.message, "unknown", "null" );
        return Result( j.id, "", std::to_string( index ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveEditXSecMovePnt" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveEditXSecFixedU" )
    {
        [&]() {
{
        const vector< bool > fixed = vsp::GetEditXSecFixedUVec( j.a );
        string out = "[";
        for ( size_t i = 0; i < fixed.size(); ++i ) out += ( i ? "," : "" ) + string( fixed[i] ? "true" : "false" );
        return Result( j.id, TakeErrors(), out + "]" );
    }
        }();
        return true;
    }
    if ( j.op == "liveEditXSecSetFixedU" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "livePtCloud" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveAddProbe" || j.op == "liveAddRSTProbe" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveAddRuler" || j.op == "liveAddProtractor" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveAttributeFind" || j.op == "liveAttributeGetID" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveAttributeIDsByName" )
    {
        [&]() {
{
        const vector< string > ids = vsp::FindAttributesInCollectionByName( j.a, j.b );
        TakeErrors();
        return Result( j.id, "", LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveAttributeMatrix" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveAttributeSetMatrix" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveAttributeAdd" )
    {
        [&]() {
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
        }();
        return true;
    }
    return false;
}
}
