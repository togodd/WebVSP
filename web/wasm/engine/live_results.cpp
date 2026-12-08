#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
// Result-tree reads are bounded independently of the transport so one dense
// analysis cannot grow the WASM heap by hundreds of MB before a reply is sent.
constexpr size_t LIVE_TREE_MAX_BYTES = 256 * 1024;
constexpr size_t LIVE_TREE_MAX_NODES = 64;
constexpr size_t LIVE_TREE_MAX_VALUES = 4096;
constexpr int LIVE_TREE_MAX_DEPTH = 8;

string IntArrayJson( const vector< int > &values )
{
    string out = "[";
    if ( values.size() > LIVE_TREE_MAX_VALUES ) return string();
    for ( size_t i = 0; i < values.size(); ++i )
    {
        out += ( i ? "," : "" ) + std::to_string( values[i] );
        if ( out.size() > LIVE_TREE_MAX_BYTES ) return string();
    }
    return out + "]";
}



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

string LiveTreeValue( const NameValData *data, bool &truncated )
{
    truncated = false;
    if ( !data ) return "null";
    auto hit_limit = [&]() -> string {
        truncated = true;
        return "null";
    };
    switch ( data->GetType() )
    {
    case vsp::INT_DATA:
    {
        if ( data->GetIntData().size() > LIVE_TREE_MAX_VALUES ) return hit_limit();
        const string out = IntArrayJson( data->GetIntData() );
        return out.empty() ? hit_limit() : out;
    }
    case vsp::DOUBLE_DATA:
    {
        const auto &values = data->GetDoubleData();
        if ( values.size() > LIVE_TREE_MAX_VALUES ) return hit_limit();
        string out = "[";
        for ( size_t i = 0; i < values.size(); ++i )
        {
            out += ( i ? "," : "" ) + LiveTreeNumber( values[i] );
            if ( out.size() > LIVE_TREE_MAX_BYTES ) return hit_limit();
        }
        return out + "]";
    }
    case vsp::STRING_DATA:
    {
        const auto &values = data->GetStringData();
        if ( values.size() > LIVE_TREE_MAX_VALUES ) return hit_limit();
        string out = StrArray( values );
        return out.size() > LIVE_TREE_MAX_BYTES ? hit_limit() : out;
    }
    case vsp::VEC3D_DATA:
    {
        const auto &values = data->GetVec3dData();
        if ( values.size() > LIVE_TREE_MAX_VALUES ) return hit_limit();
        string out = "[";
        for ( size_t i = 0; i < values.size(); ++i )
        {
            out += ( i ? "," : "" ) + string( "[" ) + LiveTreeNumber( values[i].x() ) + "," +
                   LiveTreeNumber( values[i].y() ) + "," + LiveTreeNumber( values[i].z() ) + "]";
            if ( out.size() > LIVE_TREE_MAX_BYTES ) return hit_limit();
        }
        return out + "]";
    }
    case vsp::INT_MATRIX_DATA:
    {
        const auto &rows = data->GetIntMatData();
        if ( rows.size() > LIVE_TREE_MAX_VALUES ) return hit_limit();
        string out = "[";
        for ( size_t r = 0; r < rows.size(); ++r )
        {
            const string row = IntArrayJson( rows[r] );
            if ( row.empty() ) return hit_limit();
            out += ( r ? "," : "" ) + row;
            if ( out.size() > LIVE_TREE_MAX_BYTES ) return hit_limit();
        }
        return out + "]";
    }
    case vsp::DOUBLE_MATRIX_DATA:
    {
        const auto &rows = data->GetDoubleMatData();
        if ( rows.size() > LIVE_TREE_MAX_VALUES ) return hit_limit();
        string out = "[";
        for ( size_t r = 0; r < rows.size(); ++r )
        {
            if ( rows[r].size() > LIVE_TREE_MAX_VALUES ) return hit_limit();
            out += ( r ? "," : "" ) + string( "[" );
            for ( size_t c = 0; c < rows[r].size(); ++c )
            {
                out += ( c ? "," : "" ) + LiveTreeNumber( rows[r][c] );
                if ( out.size() > LIVE_TREE_MAX_BYTES ) return hit_limit();
            }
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
        case vsp::INT_MATRIX_DATA:
        {
            const auto &v = d->GetIntMatData();
            if ( !count( v.size() ) || !put32( v.size() ) ) return {};
            for ( const auto &row : v ) if ( !numeric( row ) ) return {};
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

void LiveTreeAppend( const string &id, std::set< string > &seen, string &out, int depth, bool *truncated )
{
    if ( id.empty() || seen.count( id ) ) return;
    if ( depth > LIVE_TREE_MAX_DEPTH || seen.size() >= LIVE_TREE_MAX_NODES || out.size() >= LIVE_TREE_MAX_BYTES )
    {
        if ( truncated ) *truncated = true;
        return;
    }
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
            if ( out.size() >= LIVE_TREE_MAX_BYTES )
            {
                if ( truncated ) *truncated = true;
                break;
            }
            NameValData *data = result->FindPtr( name, index );
            if ( !data ) continue;
            if ( !first ) out += ",";
            first = false;
            bool field_truncated = false;
            const string val_json = LiveTreeValue( data, field_truncated );
            if ( field_truncated && truncated ) *truncated = true;
            out += "{\"name\":" + Quote( name ) + ",\"type\":" + std::to_string( data->GetType() ) +
                   ",\"index\":" + std::to_string( index ) + ",\"value\":" + val_json +
                   ( field_truncated ? ",\"truncated\":true}" : "}" );
            if ( data->GetType() == vsp::STRING_DATA )
            {
                for ( const string &child : data->GetStringData() )
                {
                    if ( !ResultsMgrSingleton::getInstance().FindResultsPtr( child ) ) continue;
                    if ( children.size() >= LIVE_TREE_MAX_NODES )
                    {
                        if ( truncated ) *truncated = true;
                        break;
                    }
                    children.push_back( child );
                }
            }
        }
    }
    out += "]}";
    for ( const string &child : children )
    {
        if ( out.size() >= LIVE_TREE_MAX_BYTES || seen.size() >= LIVE_TREE_MAX_NODES )
        {
            if ( truncated ) *truncated = true;
            break;
        }
        LiveTreeAppend( child, seen, out, depth + 1, truncated );
    }
}


}
