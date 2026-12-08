#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"
#include "ModeMgr.h"

namespace webvsp
{
bool TryAnalysisOps( const Job &j )
{

    if ( j.op == "liveListAnalysis" )
    {
        [&]() {
return Result( j.id, "", LiveStringArray( vsp::ListAnalysis() ) );
        }();
        return true;
    }
    if ( j.op == "liveAnalysisInputNames" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid analysis name", "" );
        return Result( j.id, "", LiveStringArray( vsp::GetAnalysisInputNames( j.a ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveAnalysisInputType" )
    {
        [&]() {
{
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid analysis input", "" );
        const int type = vsp::GetAnalysisInputType( j.a, j.b );
        TakeParmErrors( true ); // INVALID_TYPE is the discovery API's unknown-name sentinel.
        return Result( j.id, "", std::to_string( type ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveAnalysisGetInt" || j.op == "liveAnalysisGetDouble" || j.op == "liveAnalysisGetString" ||
         j.op == "liveAnalysisSetInt" || j.op == "liveAnalysisSetDouble" || j.op == "liveAnalysisSetString" )
    {
        [&]() {
{
        const bool set = j.op.find( "liveAnalysisSet" ) == 0;
        const int expected = j.op.find( "Int" ) != string::npos ? vsp::INT_DATA :
                             j.op.find( "Double" ) != string::npos ? vsp::DOUBLE_DATA : vsp::STRING_DATA;
        vector< string > items;
        string name = j.b;
        if ( set && ( !LivePacket( j.b, items ) || items.empty() || items[0].empty() ) )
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
        }();
        return true;
    }
    if ( j.op == "liveAnalysisDefaults" || j.op == "liveAnalysisRun" )
    {
        [&]() {
{
        const bool degen = j.a == "DegenGeom", patches = j.a == "SurfacePatches", mass = j.a == "MassProp", comp = j.a == "CompGeom",
                   aeroGeom = j.a == "VSPAEROComputeGeometry", aero = j.a == "VSPAEROSweep",
                   parasite = j.a == "ParasiteDrag", wave = j.a == "WaveDrag", planar = j.a == "PlanarSlice",
                   projection = j.a == "Projection", bem = j.a == "BladeElement",
                   dgMesh = j.a == "DegenGeomMesh", intersection = j.a == "SurfaceIntersection",
                   fea = j.a == "FeaMeshAnalysis", check = j.a == "GeometryAnalysis";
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
             !parasite && !wave && !planar && !projection && !bem && !dgMesh && !intersection && !fea && !check )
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
        const vector< string > names = vsp::GetAnalysisInputNames( j.a );
        for ( const auto &binding : { std::make_pair( "UseModeFlag", "ModeID" ),
                                     std::make_pair( "CGUseModeFlag", "CGModeID" ) } )
        {
            if ( std::find( names.begin(), names.end(), binding.first ) == names.end() ) continue;
            const vector< int > flags = vsp::GetIntAnalysisInput( j.a, binding.first, 0 );
            if ( flags.size() != 1 || ( flags[0] != 0 && flags[0] != 1 ) )
                return Result( j.id, string( "Invalid " ) + binding.first + " for " + j.a, "" );
            if ( flags[0] == 0 ) continue;
            const vector< string > ids = vsp::GetStringAnalysisInput( j.a, binding.second, 0 );
            if ( ids.size() != 1 || !ModeMgr.GetMode( ids[0] ) )
                return Result( j.id, string( "Unknown native " ) + binding.second + " for " + j.a, "" );
        }
        bool aeroStopBeforeRun = false;
        if ( aeroGeom || aero )
        {
            // The browser solver executable is single threaded.
            setIntIfPresent( "NCPU", 1 );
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
        else if ( parasite )
        {
            // ExportSubCompFlag controls the native result breakdown, not a
            // permission to write outside the browser workspace. Honour it.
            setStringIfPresent( "FileName", "" );
        }
        else if ( bem )
        {
            // BladeElement only produces its result when export is requested.
            // Keep output inside /work, with a single bounded filename. The
            // browser workspace boundary rejects traversal and symlinks too.
            const vector< int > flags = vsp::GetIntAnalysisInput( j.a, "ExportBEMFlag", 0 );
            if ( !flags.empty() && flags[0] )
            {
                const vector< string > paths = vsp::GetStringAnalysisInput( j.a, "BEMFileName", 0 );
                if ( paths.size() != 1 || paths[0].compare( 0, 6, "/work/" ) != 0 )
                    return Result( j.id, "BladeElement export requires /work/<filename>", "" );
                const string filename = paths[0].substr( 6 );
                if ( filename.empty() || filename.size() > 128 || filename == "." || filename == ".." ||
                     filename.find_first_not_of( "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-" ) != string::npos )
                    return Result( j.id, "Invalid BladeElement workspace filename", "" );
                struct stat info;
                if ( lstat( paths[0].c_str(), &info ) == 0 && !S_ISREG( info.st_mode ) )
                    return Result( j.id, "BladeElement output must be a regular workspace file", "" );
            }
        }
        else if ( comp )
        {
            // Preserve native selectors and suppress browser TXT/CSV output.
            setIntIfPresent( "WriteTXTFlag", 0 );
            setIntIfPresent( "WriteCSVFlag", 0 );
        }
        else
        {
            // Preserve the native set selection for bounded in-process helpers.
#ifdef VSP_WASM_GUI
            if ( degen ) setIntIfPresent( "WriteCSVFlag", 0 );
            if ( degen ) setIntIfPresent( "WriteMFileFlag", 0 );
#endif
        }
        if ( errors.GetNumTotalErrors() ) return Result( j.id, errors.PopLastError().GetErrorString(), "" );
        const string root = vsp::ExecAnalysis( j.a );
        if ( errors.GetNumTotalErrors() ) return Result( j.id, errors.PopLastError().GetErrorString(), "" );
        // A stop-before-run sweep only writes files, so it has no root result.
        if ( root.empty() && aeroStopBeforeRun ) return Result( j.id, "", Quote( string() ) );
        if ( root.empty() ) return Result( j.id, "Analysis returned no root result", "" );
        return Result( j.id, "", Quote( root ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveResultObjectsCapabilities" )
    {
        [&]() {
return Result( j.id, "", "{\"version\":1,\"max_ids\":32,\"max_id_bytes\":128,\"max_bytes\":524288}" );
        }();
        return true;
    }
    if ( j.op == "liveResultObjects" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveResultObject" )
    {
        [&]() {
{
        Results *result = ResultsMgrSingleton::getInstance().FindResultsPtr( j.a );
        if ( !result ) return Result( j.id, "Unknown result ID", "" );
        vector< uint8_t > bytes = LiveBinaryObject( result );
        if ( bytes.empty() ) return Result( j.id, "", "null" );
        { std::lock_guard< std::mutex > lock( g_Mutex ); g_Binary[j.id] = std::move( bytes ); }
        return Result( j.id, "", "", true );
    }
        }();
        return true;
    }
    if ( j.op == "liveResultTree" )
    {
        [&]() {
{
        if ( j.a.empty() || !ResultsMgrSingleton::getInstance().FindResultsPtr( j.a ) )
            return Result( j.id, "Unknown result ID", "" );
        std::set< string > seen;
        string objects;
        bool truncated = false;
        LiveTreeAppend( j.a, seen, objects, 0, &truncated );
        return Result( j.id, "", "{\"root\":" + Quote( j.a ) + ",\"truncated\":" +
                                 string( truncated ? "true" : "false" ) + ",\"objects\":[" + objects + "]}" );
    }
        }();
        return true;
    }
    if ( j.op == "liveResultsIds" )
    {
        [&]() {
return Result( j.id, "", LiveStringArray( vsp::GetAllResultsIDs() ) );
        }();
        return true;
    }
    if ( j.op == "liveResultsNames" )
    {
        [&]() {
return Result( j.id, "", LiveStringArray( vsp::GetAllResultsNames() ) );
        }();
        return true;
    }
    if ( j.op == "liveFindResultsId" )
    {
        [&]() {
{
        // a = result name, value = index into results of that name.
        if ( j.a.empty() ) return Result( j.id, "Invalid result name", "" );
        if ( !std::isfinite( j.value ) || j.value < 0 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid result index", "" );
        const string id = vsp::FindResultsID( j.a, static_cast< int >( j.value ) );
        TakeErrors(); // A missing name/index queues a native error; return "" instead.
        return Result( j.id, "", Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveFindLatestResultsId" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid result name", "" );
        const string id = vsp::FindLatestResultsID( j.a );
        TakeErrors(); // No result of that name is reported as "" by this bridge.
        return Result( j.id, "", Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveNumResults" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid result name", "" );
        const int count = vsp::GetNumResults( j.a );
        string err = TakeErrors();
        return Result( j.id, err, std::to_string( count ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveDeleteResult" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid result ID", "" );
        if ( !ResultsMgrSingleton::getInstance().FindResultsPtr( j.a ) )
            return Result( j.id, "", "null" ); // Unknown IDs are a no-op.
        vsp::DeleteResult( j.a );
        string err = TakeErrors();
        Watch( "Delete result", false );
        return Result( j.id, err, "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveDeleteAllResults" )
    {
        [&]() {
{
        vsp::DeleteAllResults();
        string err = TakeErrors();
        Watch( "Delete all results", false );
        return Result( j.id, err, "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveResultName" || j.op == "liveResultNames" )
    {
        [&]() {
{
        if ( j.a.empty() || !ResultsMgrSingleton::getInstance().FindResultsPtr( j.a ) )
            return Result( j.id, "Unknown result ID", "" );
        if ( j.op == "liveResultName" ) return Result( j.id, "", Quote( vsp::GetResultsName( j.a ) ) );
        return Result( j.id, "", LiveStringArray( vsp::GetAllDataNames( j.a ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveResultNumData" || j.op == "liveResultType" )
    {
        [&]() {
{
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid result field", "" );
        if ( j.op == "liveResultNumData" ) return Result( j.id, "", std::to_string( vsp::GetNumData( j.a, j.b ) ) );
        const int type = vsp::GetResultsType( j.a, j.b );
        if ( TakeParmErrors( true ) != "" ) return Result( j.id, "Unknown result field", "" );
        return Result( j.id, "", std::to_string( type ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveResultShape" )
    {
        [&]() {
{
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid result field", "" );
        if ( !std::isfinite( j.value ) || j.value < 0 || j.value > 2147483647 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid result index", "" );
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
        else if ( type == vsp::INT_MATRIX_DATA )
        {
            const auto m = ResultsMgrSingleton::getInstance().GetIntMatResults( j.a, j.b, index );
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
        }();
        return true;
    }
    if ( j.op == "liveResultBinaryField" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveResultValues" )
    {
        [&]() {
{
        if ( j.a.empty() || j.b.empty() ) return Result( j.id, "Invalid result field", "" );
        // "name" or "name<US>offset<US>limit": big fields are read in chunks.
        string field = j.b;
        size_t offset = 0, limit = 0;
        const size_t sep1 = field.find( '\x1f' );
        if ( sep1 != string::npos )
        {
            const size_t sep2 = field.find( '\x1f', sep1 + 1 );
            if ( sep2 == string::npos || field.find( '\x1f', sep2 + 1 ) != string::npos )
                return Result( j.id, "Invalid result chunk", "" );
            auto parse_uint = []( const string &s, size_t &n ) {
                if ( s.empty() ) return false;
                n = 0;
                for ( char c : s )
                {
                    if ( c < '0' || c > '9' || n > ( UINT32_MAX - static_cast< size_t >( c - '0' ) ) / 10 ) return false;
                    n = n * 10 + static_cast< size_t >( c - '0' );
                }
                return true;
            };
            if ( !parse_uint( field.substr( sep1 + 1, sep2 - sep1 - 1 ), offset ) ||
                 !parse_uint( field.substr( sep2 + 1 ), limit ) )
                return Result( j.id, "Invalid result chunk", "" );
            field = field.substr( 0, sep1 );
        }
        if ( !std::isfinite( j.value ) || j.value < 0 || j.value > 2147483647 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid result index", "" );
        const int index = static_cast< int >( j.value );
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
            if ( value.empty() && !v.empty() ) return Result( j.id, "Result field exceeds the transport", "" );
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
            const auto rows = ResultsMgrSingleton::getInstance().GetIntMatResults( j.a, field, index );
            for ( size_t i = 0; i < rows.size(); ++i )
            {
                const string row = IntArrayJson( rows[i] );
                if ( row.empty() || out.size() + row.size() > LIVE_MAX_CHARS )
                    return Result( j.id, "Invalid or oversized int matrix result", "" );
                out += ( i ? "," : "" ) + row;
            }
            value = out + "]";
        }
        else return Result( j.id, "Unsupported result type", "" );
        if ( TakeParmErrors( true ) != "" ) return Result( j.id, "Invalid result field or index", "" );
        return Result( j.id, "", "{\"type\":" + std::to_string( type ) + ",\"value\":" + value + "}" );
    }
        }();
        return true;
    }
    return false;
}
}
