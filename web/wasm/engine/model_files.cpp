#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"
#ifdef VSP_WASM_GUI
#include "WebMirror.h"
#endif

namespace webvsp
{
bool TryModelFiles( const Job &j )
{

    if ( j.op == "newModel" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "readFile" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "writeFile" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "setVspFileName" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid file name", "" );
        vsp::SetVSP3FileName( j.a );
        string err = TakeErrors();
        Watch( "Rename model file", false );
        return Result( j.id, err, "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecSurfXForm" || j.op == "liveSetXSecSurfXForm" )
    {
        [&]() {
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
        if ( !LivePacket( j.b, items ) || items.size() != 4 )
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
        }();
        return true;
    }
    if ( j.op == "liveVecProjPnt01" || j.op == "liveVecAxisProjPnt01" || j.op == "liveVecFindRST" ||
         j.op == "liveVecConvertRSTtoLMN" || j.op == "liveVecConvertLMNtoRST" || j.op == "liveVecCurvature01" )
    {
        [&]() {
{
        vector< string > items;
        if ( !LivePacket( j.b, items ) || items.size() < 2 )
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
        }();
        return true;
    }
    if ( j.op == "liveBBoxSet" || j.op == "liveScaleIndependentBBoxSet" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveAtmosphere" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveFeaMesh" || j.op == "liveFeaMeshByID" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "getVspFileName" )
    {
        [&]() {
{
        return Result( j.id, "", Quote( vsp::GetVSPFileName() ) );
    }
        }();
        return true;
    }
    if ( j.op == "importFile" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "exportFile" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "snapshot" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "agentApplySnapshot" )
    {
        [&]() {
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
        const size_t separator = j.b.find( '\x1f' );
        const string base_path = j.b.substr( 0, separator );
        const string desired_name = separator == string::npos ? "" : j.b.substr( separator + 1 );
        if ( !scratch( j.a, "-candidate.vsp3" ) || !scratch( base_path, "-expected.vsp3" ) || desired_name.size() > 4096 )
            return ParmWriteFailure( j.id, "Invalid Agent snapshot scratch path", "not_written", "null" );
        struct stat candidate_info{}, base_info{};
        if ( lstat( j.a.c_str(), &candidate_info ) || lstat( base_path.c_str(), &base_info ) ||
             !S_ISREG( candidate_info.st_mode ) || !S_ISREG( base_info.st_mode ) ||
             candidate_info.st_size <= 0 || base_info.st_size <= 0 ||
             candidate_info.st_size > 32 * 1024 * 1024 || base_info.st_size > 32 * 1024 * 1024 )
            return ParmWriteFailure( j.id, "Candidate or base snapshot is unavailable", "not_written", "null" );
        auto stale = [&]() {
            PublishResult( "{\"t\":\"result\",\"id\":" + std::to_string( j.id ) +
                ",\"ok\":false,\"error\":\"The live model no longer matches the candidate base\",\"code\":\"STALE_BASE\","
                "\"outcome\":\"not_written\",\"actual\":null}" );
        };
        if ( j.value != static_cast<double>(g_Rev) ) return stale();
        const string name = vsp::GetVSPFileName();
        const bool dirty = g_Dirty;
        const vector< string > selection = vsp::GetActiveGeoms();
        std::unordered_map< string, bool > browser_branches;
        if ( Vehicle *veh = VehicleMgr.GetVehicle() )
            for ( const string &id : vsp::FindGeoms() )
                if ( Geom *geom = veh->FindGeom( id ) )
                    browser_branches.emplace( id, geom->m_GuiDraw.GetDisplayChildrenFlag() );
        const string path = "/tmp/webvsp-agent-design-base.vsp3";
        // Serialize using the same path as the original capture. This also picks up
        // native changes not yet observed by the model-event watcher (e.g. analysis settings).
        struct RemoveCopy { const string &path; ~RemoveCopy() { std::remove( path.c_str() ); } } cleanup{ path };
        auto capture = [&]( const string &restore_name ) {
            vsp::WriteVSPFile( path );
            DrainedErrors captured = TakeWriteErrors();
            vsp::SetVSP3FileName( restore_name );
            DrainedErrors restored = TakeWriteErrors();
            return !captured.had_errors && !restored.had_errors;
        };
        if ( !capture( name ) )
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
        if ( j.value != static_cast<double>(g_Rev) || !identical( path, base_path ) ) return stale();
        if ( !BeginGuardedWrite() ) return;
        auto load_copy = [&]( const string &source, const string &file_name )
        {
            vsp::ClearVSPModel();
            if ( TakeWriteErrors().had_errors ) return false;
            vsp::ReadVSPFile( source );
            if ( TakeWriteErrors().had_errors ) return false;
            vsp::SetVSP3FileName( file_name );
            if ( TakeWriteErrors().had_errors ) return false;
            vsp::Update();
            return !TakeWriteErrors().had_errors;
        };
        auto restore_browser = [&]() {
            if ( Vehicle *veh = VehicleMgr.GetVehicle() )
            {
                for ( const auto &[id, open] : browser_branches )
                    if ( Geom *geom = veh->FindGeom( id ) ) geom->m_GuiDraw.SetDisplayChildrenFlag( open );
                vector< string > retained;
                for ( const string &id : selection )
                    if ( veh->FindGeom( id ) ) retained.push_back( id );
                veh->SetActiveGeomVec( retained );
            }
        };
        const string &applied_name = desired_name.empty() ? name : desired_name;
        if ( !load_copy( j.a, applied_name ) )
        {
            // Only restore the snapshot taken by this very engine job. No other
            // engine or GUI job can run in the gap after the comparison.
            const bool recovered = load_copy( path, name );
            if ( recovered ) restore_browser();
            Watch( "Candidate apply failed", true );
            g_Dirty = recovered ? dirty : true;
            return ParmWriteFailure( j.id, recovered ? "Candidate load failed; the base copy was restored" :
                "Candidate load and base restore failed; inspect the current model", "unknown", "null" );
        }
        g_Dirty = true;
        restore_browser();
        // Capture before Watch publishes this replacement's revision and final guard result.
        const bool captured = capture( applied_name ) && std::rename( path.c_str(), j.a.c_str() ) == 0;
        Watch( "Apply Agent candidate", true );
        Vehicle *veh = VehicleMgr.GetVehicle();
        // Return the exact post-apply token and canonical bytes from this engine turn.
        // A later page read could already include another manual edit.
        if ( !veh || !veh->IsModelEpochValid() || !captured )
            return ParmWriteFailure( j.id, "The candidate was loaded but the undo snapshot could not be confirmed", "unknown", "null" );
        return Result( j.id, "", "{\"ok\":true,\"previousName\":" + Quote( name ) + ",\"epoch\":" + Quote( std::to_string( veh->GetModelEpoch() ) ) +
            ",\"revision\":" + std::to_string( g_Rev ) + ",\"geometryCount\":" +
            std::to_string( vsp::FindGeoms().size() ) + "}" );
    }
        }();
        return true;
    }
    if ( j.op == "restoreCheckpoint" )
    {
        [&]() {
{
        const vector< string > prev_active = vsp::GetActiveGeoms();
        std::unordered_map< string, bool > browser_branches;
        if ( Vehicle *veh = VehicleMgr.GetVehicle() )
        {
            for ( const string &id : vsp::FindGeoms() )
                if ( Geom *geom = veh->FindGeom( id ) )
                    browser_branches.emplace( id, geom->m_GuiDraw.GetDisplayChildrenFlag() );
        }
        string keep_name = j.b.empty() ? vsp::GetVSPFileName() : j.b;
        vsp::ClearVSPModel();
        string err = TakeErrors();
        if ( err.empty() )
        {
            vsp::ReadVSPFile( j.a );
            err = TakeErrors();
        }
        if ( err.empty() )
        {
            vsp::SetVSP3FileName( keep_name.empty() ? "Unnamed.vsp3" : keep_name );
            err = TakeErrors();
        }
        if ( err.empty() )
        {
            if ( Vehicle *v2 = VehicleMgr.GetVehicle() )
            {
                for ( const auto &[id, open] : browser_branches )
                    if ( Geom *geom = v2->FindGeom( id ) )
                        geom->m_GuiDraw.SetDisplayChildrenFlag( open );
                vector< string > valid_active;
                for ( const string &gid : prev_active )
                {
                    if ( v2->FindGeom( gid ) ) valid_active.push_back( gid );
                }
                v2->SetActiveGeomVec( valid_active );
            }
            vsp::Update();
            err = TakeErrors();
        }
        g_Dirty = true;
        Watch( "Restore checkpoint", true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        Vehicle *v3 = VehicleMgr.GetVehicle();
        return Result( j.id, "",
            "{\"ok\":true,\"epoch\":" + Quote( v3 ? std::to_string( v3->GetModelEpoch() ) : "" ) +
            ",\"rev\":" + std::to_string( g_Rev ) +
            ",\"undo\":" + UndoStateJson() + "}" );
    }
        }();
        return true;
    }
    if ( j.op == "restoreSnapshot" )
    {
        [&]() {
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
        }();
        return true;
    }
#ifdef VSP_WASM_GUI
    if ( j.op == "focusGeomEditor" )
    {
        string err;
        if ( !CurrentModelGeom( j.a, err ) )
            Result( j.id, err, "" );
        else if ( !WebMirror::FocusGeomEditor( j.a ) )
            Result( j.id, "No native editor is available for this geometry", "" );
        else
            Result( j.id, "", "{\"ok\":true}" );
        return true;
    }
    if ( j.op == "pickPoint" )
    {
        double x = 0, y = 0, z = 0;
        int surf = 1;
        sscanf( j.b.c_str(), "%lf,%lf,%lf,%d", &x, &y, &z, &surf );
        string mode = WebMirror::PickPoint( j.a, x, y, z, surf != 0 );
        string err = TakeErrors();
        Watch( "PickPoint", true );
        Result( j.id, err, "{\"ok\":true,\"mode\":\"" + mode + "\"}" );
        return true;
    }
    if ( j.op == "pickMany" )
    {
        vector< string > ids = SplitCsv( j.a );
        WebMirror::PickMany( ids, j.b == "1" );
        string err = TakeErrors();
        Watch( "PickMany", true );
        Result( j.id, err, "{\"ok\":true}" );
        return true;
    }
#endif
    if ( j.op == "pick" )
    {
        [&]() {
{
        vsp::MirrorPickGeom( j.a, j.b == "1" );
        return Result( j.id, TakeErrors(), "{\"ok\":true}" );
    }
        }();
        return true;
    }
    return false;
}
}
