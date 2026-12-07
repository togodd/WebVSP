#if defined(WEBVSP_PRODUCTION_BUILD) && (defined(WEBVSP_SCRIPT_GUARD_TEST) || defined(WEBVSP_PARM_REENTRY_TEST) || defined(WEBVSP_DELETE_GEOM_PROXY_TEST) || defined(WEBVSP_LIVE_BINARY_TEST))
#error WebVSP test hooks are forbidden in production
#endif

#include "engine_state.h"

namespace webvsp
{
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

static string FormatUndoStepsJson( const std::vector< ParmUndoStep > &steps )
{
    string out = "[";
    for ( size_t i = 0; i < steps.size(); ++i )
    {
        if ( i > 0 ) out += ",";
        out += "{\"id\":" + Quote( steps[i].id ) +
               ",\"label\":" + Quote( steps[i].label ) +
               ",\"fromVal\":" + Num( steps[i].from_val ) +
               ",\"toVal\":" + Num( steps[i].to_val ) +
               ",\"count\":" + std::to_string( steps[i].count ) + "}";
    }
    out += "]";
    return out;
}

string UndoStateJson()
{
    const bool can_undo = ParmMgr.CanUndo();
    const bool can_redo = ParmMgr.CanRedo();
    const string undo_label = can_undo ? ParmMgr.GetUndoLabel() : string();
    const string redo_label = can_redo ? ParmMgr.GetRedoLabel() : string();
    return string( "{\"canUndo\":" ) + ( can_undo ? "true" : "false" ) +
           ",\"canRedo\":" + ( can_redo ? "true" : "false" ) +
           ",\"undoLabel\":" + ( undo_label.empty() ? string( "null" ) : Quote( undo_label ) ) +
           ",\"redoLabel\":" + ( redo_label.empty() ? string( "null" ) : Quote( redo_label ) ) +
           ",\"undoDepth\":" + std::to_string( ParmMgr.GetUndoDepth() ) +
           ",\"redoDepth\":" + std::to_string( ParmMgr.GetRedoDepth() ) + "}";
}

string UndoHistoryJson( int max_steps )
{
    return "{\"undo\":" + FormatUndoStepsJson( ParmMgr.GetUndoSteps( max_steps ) ) +
           ",\"redo\":" + FormatUndoStepsJson( ParmMgr.GetRedoSteps( max_steps ) ) +
           ",\"state\":" + UndoStateJson() + "}";
}

void EmitModelChanged( bool tree, const vector< string > &changed, const vector< string > &removed, const string &label )
{
    g_Rev++;
    Emit( "{\"type\":\"model_changed\",\"rev\":" + std::to_string( g_Rev ) +
          ",\"tree\":" + ( tree || !removed.empty() ? "true" : "false" ) +
          ",\"changed\":" + StrArray( changed ) + ",\"removed\":" + StrArray( removed ) +
          ",\"label\":" + ( label.empty() ? string( "null" ) : Quote( label ) ) +
          ",\"undo\":" + UndoStateJson() + "}" );
}

#ifdef WEBVSP_SCRIPT_GUARD_TEST
void InjectGuardedWriteScript( const char *phase );
void TestWriteBarrier( int phase );
#endif

// Every ~150 ms, and right after each edit: report what the GUI or a request changed.
void Watch( const string &label , bool force  )
{
    if ( g_BatchCapture ) return;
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


}
