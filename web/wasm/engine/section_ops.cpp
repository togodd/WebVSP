#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
bool TrySectionOps( const Job &j )
{

    if ( j.op == "liveXSecSurfIDs" )
    {
        [&]() {
{
        const auto ids = vsp::GetXSecSurfIDVec( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecWidth" || j.op == "liveXSecHeight" )
    {
        [&]() {
{
        const double value = j.op == "liveXSecWidth" ? vsp::GetXSecWidth( j.a ) : vsp::GetXSecHeight( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, Num( value ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecParm" )
    {
        [&]() {
{
        const string id = vsp::GetXSecParm( j.a, j.b );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecSetWidth" || j.op == "liveXSecSetHeight" || j.op == "liveXSecSetWidthHeight" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveXSecSurfs" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveXSecs" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveXSecIDs" )
    {
        [&]() {
{
        const auto ids = vsp::GetXSecIDVec( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecShape" )
    {
        [&]() {
{
        const int shape = vsp::GetXSecShape( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, std::to_string( shape ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecParmIDs" )
    {
        [&]() {
{
        const auto ids = vsp::GetXSecParmIDs( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecAlias" || j.op == "liveXSecCurveAlias" )
    {
        [&]() {
{
        const string alias = j.op == "liveXSecAlias" ? vsp::GetXSecAlias( j.a ) : vsp::GetXSecCurveAlias( j.a );
        return Result( j.id, TakeParmErrors( true ), Quote( alias ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecSetAlias" || j.op == "liveXSecSetCurveAlias" )
    {
        [&]() {
{
        if ( j.op == "liveXSecSetAlias" ) vsp::SetXSecAlias( j.a, j.b );
        else vsp::SetXSecCurveAlias( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecContinuity" )
    {
        [&]() {
{
        const int c = vsp::GetXSecContinuity( j.a );
        return Result( j.id, TakeParmErrors( true ), std::to_string( c ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecSetContinuity" )
    {
        [&]() {
{
        char *end = nullptr;
        const double c = std::strtod( j.b.c_str(), &end );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() || !std::isfinite( c ) || std::floor( c ) != c )
            return Result( j.id, "Invalid XSec continuity", "" );
        vsp::SetXSecContinuity( j.a, static_cast< int >( c ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecTanAngles" || j.op == "liveXSecTanSlews" || j.op == "liveXSecTanStrengths" ||
         j.op == "liveXSecCurvatures" )
    {
        [&]() {
{
        const int side = static_cast< int >( j.value );
        vector< double > values;
        if ( j.op == "liveXSecTanAngles" ) values = vsp::GetXSecTanAngles( j.a, side );
        else if ( j.op == "liveXSecTanSlews" ) values = vsp::GetXSecTanSlews( j.a, side );
        else if ( j.op == "liveXSecTanStrengths" ) values = vsp::GetXSecTanStrengths( j.a, side );
        else values = vsp::GetXSecCurvatures( j.a, side );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        const string json = LiveDoubleArray( values );
        if ( json.empty() ) return Result( j.id, "Non-finite or oversized xsec values", "" );
        return Result( j.id, "", json );
    }
        }();
        return true;
    }
    if ( j.op == "liveXSecSetTanAngles" || j.op == "liveXSecSetTanSlews" || j.op == "liveXSecSetTanStrengths" ||
         j.op == "liveXSecSetCurvatures" )
    {
        [&]() {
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
        }();
        return true;
    }
    if ( j.op == "liveInsertXSec" )
    {
        [&]() {
{
        int shape;
        if ( !live_int_value( j.value ) || !live_int_text( j.b, shape ) ) return Result( j.id, "Invalid XSec index or shape", "" );
        vsp::InsertXSec( j.a, static_cast< int >( j.value ), shape );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveInsertXSecByID" )
    {
        [&]() {
{
        int shape;
        if ( !live_int_text( j.b, shape ) ) return Result( j.id, "Invalid XSec shape", "" );
        const string id = vsp::InsertXSecByID( j.a, shape );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        return Result( j.id, "", Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveDeleteXSecByID" )
    {
        [&]() {
{
        vsp::CutXSecByID( j.a );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveDeleteXSec" )
    {
        [&]() {
{
        if ( !live_int_value( j.value ) ) return Result( j.id, "Invalid XSec index", "" );
        vsp::CutXSec( j.a, static_cast< int >( j.value ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCopyXSec" || j.op == "livePasteXSec" )
    {
        [&]() {
{
        if ( !live_int_value( j.value ) ) return Result( j.id, "Invalid XSec index", "" );
        if ( j.op == "liveCopyXSec" ) vsp::CopyXSec( j.a, static_cast< int >( j.value ) );
        else vsp::PasteXSec( j.a, static_cast< int >( j.value ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveCopyXSecByID" || j.op == "livePasteXSecByID" )
    {
        [&]() {
{
        if ( j.op == "liveCopyXSecByID" ) vsp::CopyXSecByID( j.a );
        else vsp::PasteXSecByID( j.a );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveChangeXSecShape" )
    {
        [&]() {
{
        int shape;
        if ( !live_int_text( j.b, shape ) ) return Result( j.id, "Invalid XSec shape", "" );
        vsp::ChangeXSecShapeByID( j.a, shape );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveSubSurfs" )
    {
        [&]() {
{
        const auto ids = vsp::GetSubSurfIDVec( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveSubSurfsByName" )
    {
        [&]() {
{
        const auto ids = vsp::GetSubSurf( j.a, j.b );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveSubSurfType" )
    {
        [&]() {
{
        const int type = vsp::GetSubSurfType( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, std::to_string( type ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveSubSurfParmIDs" )
    {
        [&]() {
{
        const auto ids = vsp::GetSubSurfParmIDs( j.a );
        const string err = TakeParmErrors( true );
        return Result( j.id, err, LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveSubSurfName" )
    {
        [&]() {
{
        const string name = vsp::GetSubSurfName( j.a );
        return Result( j.id, TakeParmErrors( true ), Quote( name ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveSubSurfNameGeom" )
    {
        [&]() {
{
        const string name = vsp::GetSubSurfName( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), Quote( name ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveSubSurfIndex" )
    {
        [&]() {
{
        const int index = vsp::GetSubSurfIndex( j.a );
        return Result( j.id, TakeParmErrors( true ), std::to_string( index ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveAllSubSurfs" )
    {
        [&]() {
{
        const auto ids = vsp::GetAllSubSurfIDs();
        return Result( j.id, TakeParmErrors( true ), LiveStringArray( ids ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveAddSubSurf" )
    {
        [&]() {
{
        int type;
        if ( !live_int_value( j.value ) || !live_int_text( j.b, type ) ) return Result( j.id, "Invalid subsurface type or index", "" );
        const string id = vsp::AddSubSurf( j.a, type, static_cast< int >( j.value ) );
        const string err = TakeParmErrors( true );
        if ( !err.empty() ) return Result( j.id, err, "" );
        if ( id.empty() ) return Result( j.id, "Could not add subsurface", "" );
        return Result( j.id, "", Quote( id ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveDeleteSubSurf" )
    {
        [&]() {
{
        vsp::DeleteSubSurf( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveDeleteSubSurfID" )
    {
        [&]() {
{
        vsp::DeleteSubSurf( j.a );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveReorderSubSurf" )
    {
        [&]() {
{
        if ( !live_int_value( j.value ) ) return Result( j.id, "Invalid reorder type", "" );
        vsp::ReorderSubSurf( j.a, j.b, static_cast< int >( j.value ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveSetSubSurfName" )
    {
        [&]() {
{
        const size_t sep = j.b.find( '\x1f' );
        if ( sep == string::npos ) return Result( j.id, "Invalid subsurface name", "" );
        vsp::SetSubSurfName( j.a, j.b.substr( 0, sep ), j.b.substr( sep + 1 ) );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveSetSubSurfNameID" )
    {
        [&]() {
{
        vsp::SetSubSurfName( j.a, j.b );
        return Result( j.id, TakeParmErrors( true ), "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveNumSets" )
    {
        [&]() {
return Result( j.id, "", std::to_string( vsp::GetNumSets() ) );
        }();
        return true;
    }
    if ( j.op == "liveSetName" )
    {
        [&]() {
return Result( j.id, "", Quote( vsp::GetSetName( static_cast< int >( j.value ) ) ) );
        }();
        return true;
    }
    if ( j.op == "liveSetSetName" )
    {
        [&]() {
{
        vsp::SetSetName( static_cast< int >( j.value ), j.b );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    if ( j.op == "liveSetIndex" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid set name", "" );
        return Result( j.id, "", std::to_string( vsp::GetSetIndex( j.a ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomSet" )
    {
        [&]() {
{
        if ( j.a.empty() ) return Result( j.id, "Invalid set name", "" );
        return Result( j.id, "", LiveStringArray( vsp::GetGeomSet( j.a ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGeomSetAtIndex" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || j.value < 0 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid set index", "" );
        return Result( j.id, "", LiveStringArray( vsp::GetGeomSetAtIndex( static_cast< int >( j.value ) ) ) );
    }
        }();
        return true;
    }
    if ( j.op == "liveGetSetFlag" )
    {
        [&]() {
        if ( !std::isfinite( j.value ) || j.value < 0 || j.value > 2147483647 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid set index", "" );
        return Result( j.id, "", vsp::GetSetFlag( j.a, static_cast< int >( j.value ) ) ? "true" : "false" );
        }();
        return true;
    }
    if ( j.op == "liveSetSetFlag" )
    {
        [&]() {
{
        if ( !std::isfinite( j.value ) || j.value < 0 || j.value > 2147483647 || std::floor( j.value ) != j.value )
            return Result( j.id, "Invalid set index", "" );
        char *end = nullptr;
        const long flag = std::strtol( j.b.c_str(), &end, 10 );
        if ( j.b.empty() || end != j.b.c_str() + j.b.size() )
            return Result( j.id, "Invalid set flag value", "" );
        vsp::SetSetFlag( j.a, static_cast< int >( j.value ), flag != 0 );
        return Result( j.id, "", "null" );
    }
        }();
        return true;
    }
    return false;
}
}
