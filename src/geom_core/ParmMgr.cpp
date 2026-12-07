//
// This file is released under the terms of the NASA Open Source Agreement (NOSA)
//// version 1.3 as detailed in the LICENSE file which accompanies this software.
//

// ParmMgr.h: interface for the Parm Mgr Singleton.
//
//////////////////////////////////////////////////////////////////////

#include "ParmMgr.h"
#include "VspUtil.h"
#include "IDMgr.h"
#include "ResultsMgr.h"

using std::map;
using std::string;
using std::unordered_map;


//==== Constructor ====//
ParmMgrSingleton::ParmMgrSingleton()
{
    m_NumParmChanges = 0;
    m_ChangeCnt = 0;
    m_LastUndoFlag = false;
    m_LastReset = "";
    m_DirtyFlag = true;
}

//==== Add Parm To Map ====//
bool ParmMgrSingleton::AddParm( Parm* p  )
{
    if ( !p )
    {
        return false;
    }

    string id = p->GetID();

    if ( id.size() == 0 )
    {
        return false;
    }

    //==== Check If Already Added ====//
    if ( m_ParmMap.find( p->GetID() ) != m_ParmMap.end() )
    {
        return false;
    }

    m_NumParmChanges++;
    m_ParmMap[id] = p;
    AttributeMgr.RegisterCollID( m_ParmMap[id]->GetAttrCollection()->GetID(), m_ParmMap[id]->GetAttrCollection() );

    m_DirtyFlag = true;

    return true;
}

//==== Remove Parm From Map ====//
void ParmMgrSingleton::RemoveParm( Parm* p  )
{
    unordered_map< string, Parm* >::iterator iter;
    iter = m_ParmMap.find( p->GetID() );

    AttributeMgr.DeregisterCollID( p->GetAttrCollection()->GetID() );

    if ( iter !=  m_ParmMap.end() && iter->second == p )
    {
        m_NumParmChanges++;
        m_ParmMap.erase( iter );
    }

    m_DirtyFlag = true;
}

//==== Add Parm Container To Map ====//
void ParmMgrSingleton::AddParmContainer( ParmContainer* pc  )
{
    if ( pc )
    {
        m_NumParmChanges++;
        m_ParmContainerMap[pc->GetID()] = pc;
        AttributeMgr.RegisterCollID( pc->GetAttrCollection()->GetID(), pc->GetAttrCollection() );
    }

    m_DirtyFlag = true;
}

//==== Remove Parm Container From Map ====//
void ParmMgrSingleton::RemoveParmContainer( ParmContainer* pc  )
{
    unordered_map< string, ParmContainer* >::iterator iter;
    iter = m_ParmContainerMap.find( pc->GetID() );

    AttributeMgr.DeregisterCollID( pc->GetAttrCollection()->GetID() );

    // Only erase the map entry if it refers to this container -- matches the
    // identity check in RemoveParm so a stale container with a duplicated ID can
    // not remove the map entry of the live one.
    if ( iter !=  m_ParmContainerMap.end() && iter->second == pc )
    {
        m_NumParmChanges++;
        m_ParmContainerMap.erase( iter );
    }

    m_DirtyFlag = true;
}

//==== Find Parm GivenID ====//
Parm* ParmMgrSingleton::FindParm( const string & id )
{
    unordered_map< string, Parm* >::iterator iter;

    iter = m_ParmMap.find( id );
    if ( iter != m_ParmMap.end() )
    {
        return iter->second;
    }
    return nullptr;
}

//==== Find Parm Container GivenID ====//
ParmContainer* ParmMgrSingleton::FindParmContainer( const string & id )
{
    unordered_map< string, ParmContainer* >::iterator iter;

    iter = m_ParmContainerMap.find( id );
    if ( iter != m_ParmContainerMap.end() )
    {
        return iter->second;
    }
    return nullptr;
}

bool ParmMgrSingleton::ValidateParmMap()
{
    bool pass = true;
    unordered_map< string, Parm* >::iterator iter;
    for ( iter = m_ParmMap.begin(); iter != m_ParmMap.end(); ++iter )
    {
        if ( iter->second )
        {
            try
            {
                if ( iter->first == iter->second->GetID() )
                {
                    // All good
                }
                else
                {
                    printf( "ID compare failed %s\n", iter->first.c_str() );
                    pass = false;
                }
            }
            catch( int e )
            {
                printf( "Exception caught %s\n", iter->first.c_str() );
                pass = false;
            }
        }
        else
        {
            printf( "Pointer failed %s\n", iter->first.c_str() );
            pass = false;
        }
    }

    return pass;
}

bool ParmMgrSingleton::ValidateParmContainerMap()
{
    bool pass = true;
    unordered_map< string, ParmContainer* >::iterator iter;
    for ( iter = m_ParmContainerMap.begin(); iter != m_ParmContainerMap.end(); ++iter )
    {
        if ( iter->second )
        {
            try
            {
                if ( iter->first == iter->second->GetID() )
                {
                    // All good
                }
                else
                {
                    printf( "ID compare failed %s\n", iter->first.c_str() );
                    pass = false;
                }
            }
            catch( int e )
            {
                printf( "Exception caught %s\n", iter->first.c_str() );
                pass = false;
            }
        }
        else
        {
            printf( "Pointer failed %s\n", iter->first.c_str() );
            pass = false;
        }
    }

    return pass;
}

//==== Add Parm To Undo Stack ====//
void ParmMgrSingleton::AddToUndoStack( Parm* parm_ptr, bool drag_flag )
{
    if ( !parm_ptr || drag_flag )
    {
        return;
    }

    ParmUndo undo( parm_ptr );
    if ( undo.GetVal() == undo.GetLastVal() )
    {
        return;
    }
    undo.SetGroup( m_UndoGroup );

    // Any new edit invalidates forward redo history.
    m_ParmRedoVec.clear();

    if ( m_LastUndoFlag )
    {
        m_ParmUndoVec.push_back( m_LastUndo );
        if ( m_ParmUndoVec.size() > MAX_UNDO_ENTRIES )
        {
            m_ParmUndoVec.erase( m_ParmUndoVec.begin() );
        }
    }
    m_LastUndo = undo;
    m_LastUndoFlag = true;
}

//==== Clear Undo/Redo Stacks ====//
void ParmMgrSingleton::ClearUndo()
{
    m_ParmUndoVec.clear();
    m_ParmRedoVec.clear();
    m_LastUndoFlag = false;
    m_UndoGroup = 0;
}

string ParmMgrSingleton::FormatParmLabel( const string &parm_id ) const
{
    auto iter = m_ParmMap.find( parm_id );
    if ( iter == m_ParmMap.end() || !iter->second )
    {
        return "";
    }
    Parm* p = iter->second;
    string parm_name = p->GetName();
    string group_name = p->GetDisplayGroupName();
    string container_name;
    if ( ParmContainer* pc = p->GetLinkContainer() )
    {
        container_name = pc->GetName();
    }
    if ( !container_name.empty() && !group_name.empty() && !parm_name.empty() )
    {
        return container_name + " · " + group_name + "." + parm_name;
    }
    if ( !container_name.empty() && !parm_name.empty() )
    {
        return container_name + " · " + parm_name;
    }
    return parm_name.empty() ? parm_id : parm_name;
}

std::vector< ParmUndoStep > ParmMgrSingleton::CollectSteps( const std::vector< ParmUndo > &vec, bool include_last, int max_steps ) const
{
    std::vector< ParmUndoStep > steps;
    if ( max_steps <= 0 )
    {
        return steps;
    }

    // Build a flattened logical stack [vec..., (optional m_LastUndo)].
    size_t total = vec.size() + ( include_last ? 1 : 0 );
    auto at = [&]( size_t idx ) -> const ParmUndo& {
        return ( idx < vec.size() ) ? vec[idx] : m_LastUndo;
    };

    size_t pos = total;
    while ( pos > 0 && ( int )steps.size() < max_steps )
    {
        --pos;
        const ParmUndo &top = at( pos );
        int group = top.GetGroup();

        // Collect all valid (still-existing) entries belonging to this step.
        int valid_count = 0;
        string primary_id;
        string primary_label;
        double from_v = top.GetLastVal();
        double to_v = top.GetVal();

        auto inspect_entry = [&]( const ParmUndo &entry ) {
            if ( m_ParmMap.find( entry.GetID() ) != m_ParmMap.end() )
            {
                if ( valid_count == 0 )
                {
                    primary_id = entry.GetID();
                    primary_label = FormatParmLabel( entry.GetID() );
                    from_v = entry.GetLastVal();
                    to_v = entry.GetVal();
                }
                ++valid_count;
            }
        };

        inspect_entry( top );
        while ( group != 0 && pos > 0 && at( pos - 1 ).GetGroup() == group )
        {
            --pos;
            inspect_entry( at( pos ) );
        }

        if ( valid_count > 0 )
        {
            ParmUndoStep step;
            step.id = primary_id;
            step.from_val = from_v;
            step.to_val = to_v;
            step.count = valid_count;
            if ( valid_count > 1 )
            {
                step.label = primary_label + " (+" + std::to_string( valid_count - 1 ) + ")";
            }
            else
            {
                step.label = primary_label;
            }
            steps.push_back( step );
        }
    }
    return steps;
}

bool ParmMgrSingleton::CanUndo() const
{
    return !CollectSteps( m_ParmUndoVec, m_LastUndoFlag, 1 ).empty();
}

bool ParmMgrSingleton::CanRedo() const
{
    return !CollectSteps( m_ParmRedoVec, false, 1 ).empty();
}

int ParmMgrSingleton::GetUndoDepth() const
{
    return ( int )CollectSteps( m_ParmUndoVec, m_LastUndoFlag, ( int )MAX_UNDO_ENTRIES + 1 ).size();
}

int ParmMgrSingleton::GetRedoDepth() const
{
    return ( int )CollectSteps( m_ParmRedoVec, false, ( int )MAX_UNDO_ENTRIES + 1 ).size();
}

string ParmMgrSingleton::GetUndoLabel() const
{
    auto steps = CollectSteps( m_ParmUndoVec, m_LastUndoFlag, 1 );
    return steps.empty() ? string() : steps[0].label;
}

string ParmMgrSingleton::GetRedoLabel() const
{
    auto steps = CollectSteps( m_ParmRedoVec, false, 1 );
    return steps.empty() ? string() : steps[0].label;
}

std::vector< ParmUndoStep > ParmMgrSingleton::GetUndoSteps( int max_steps ) const
{
    return CollectSteps( m_ParmUndoVec, m_LastUndoFlag, max_steps );
}

std::vector< ParmUndoStep > ParmMgrSingleton::GetRedoSteps( int max_steps ) const
{
    return CollectSteps( m_ParmRedoVec, false, max_steps );
}

bool ParmMgrSingleton::UnDoStep()
{
    if ( m_LastUndoFlag )
    {
        m_ParmUndoVec.push_back( m_LastUndo );
        m_LastUndoFlag = false;
    }

    while ( !m_ParmUndoVec.empty() )
    {
        ParmUndo top = m_ParmUndoVec.back();
        m_ParmUndoVec.pop_back();

        int group = top.GetGroup();
        std::vector< ParmUndo > batch;
        batch.push_back( top );
        while ( group != 0 && !m_ParmUndoVec.empty() && m_ParmUndoVec.back().GetGroup() == group )
        {
            batch.push_back( m_ParmUndoVec.back() );
            m_ParmUndoVec.pop_back();
        }

        int redo_group = ( batch.size() > 1 ) ? ++m_LastUndoGroup : 0;
        bool applied = false;
        for ( const ParmUndo &item : batch )
        {
            Parm* parm_ptr = FindParm( item.GetID() );
            if ( !parm_ptr )
            {
                continue;
            }
            double cur_val = parm_ptr->Get();
            ParmUndo redo_item;
            redo_item.SetID( item.GetID() );
            redo_item.SetLastVal( item.GetLastVal() );
            redo_item.SetVal( cur_val );
            redo_item.SetGroup( redo_group );
            m_ParmRedoVec.push_back( redo_item );
            if ( m_ParmRedoVec.size() > MAX_UNDO_ENTRIES )
            {
                m_ParmRedoVec.erase( m_ParmRedoVec.begin() );
            }
            parm_ptr->SetFromDevice( item.GetLastVal(), true );    // Set Last Val - Don't Add To Stack
            applied = true;
        }
        if ( applied )
        {
            return true;
        }
    }
    return false;
}

void ParmMgrSingleton::UnDo()
{
    UnDoStep();
}

bool ParmMgrSingleton::ReDo()
{
    if ( m_LastUndoFlag )
    {
        m_ParmUndoVec.push_back( m_LastUndo );
        m_LastUndoFlag = false;
    }

    while ( !m_ParmRedoVec.empty() )
    {
        ParmUndo top = m_ParmRedoVec.back();
        m_ParmRedoVec.pop_back();

        int group = top.GetGroup();
        std::vector< ParmUndo > batch;
        batch.push_back( top );
        while ( group != 0 && !m_ParmRedoVec.empty() && m_ParmRedoVec.back().GetGroup() == group )
        {
            batch.push_back( m_ParmRedoVec.back() );
            m_ParmRedoVec.pop_back();
        }

        int undo_group = ( batch.size() > 1 ) ? ++m_LastUndoGroup : 0;
        bool applied = false;
        for ( const ParmUndo &item : batch )
        {
            Parm* parm_ptr = FindParm( item.GetID() );
            if ( !parm_ptr )
            {
                continue;
            }
            double cur_val = parm_ptr->Get();
            ParmUndo undo_item;
            undo_item.SetID( item.GetID() );
            undo_item.SetLastVal( cur_val );
            undo_item.SetVal( item.GetVal() );
            undo_item.SetGroup( undo_group );
            m_ParmUndoVec.push_back( undo_item );
            if ( m_ParmUndoVec.size() > MAX_UNDO_ENTRIES )
            {
                m_ParmUndoVec.erase( m_ParmUndoVec.begin() );
            }
            parm_ptr->SetFromDevice( item.GetVal(), true );
            applied = true;
        }
        if ( applied )
        {
            return true;
        }
    }
    return false;
}

// Whatever the user attached to a Parm belongs to the ID, not to the object holding it.  An
// attribute names its Parm by ID, so a note on "the leading edge radius" has to end up on
// whichever Parm answers to that ID once the swap is done.  Each Parm owns its collection as a
// member and ChangeID only re-points the collection's attach, so without this the attributes
// stay with the object that a caller of SwapIDs is about to destroy -- a cross section whose
// shape was changed, say -- and go with it, silently.
static void SwapParmAttributes( Parm* parm_a, Parm* parm_b )
{
    AttributeCollection* coll_a = parm_a->GetAttrCollection();
    AttributeCollection* coll_b = parm_b->GetAttrCollection();

    if ( !coll_a || !coll_b )
    {
        return;
    }

    vector< NameValData* > was_on_a = coll_a->GetAllPtrs();
    vector< NameValData* > was_on_b = coll_b->GetAllPtrs();

    // Taken out of both before either is added to, so a name held on both sides cannot collide
    // part way through.  Remove unlinks and deregisters; the attribute object itself survives.
    for ( int i = 0 ; i < ( int )was_on_a.size() ; i++ )
    {
        coll_a->Remove( was_on_a[i] );
    }
    for ( int i = 0 ; i < ( int )was_on_b.size() ; i++ )
    {
        coll_b->Remove( was_on_b[i] );
    }

    // Crossed over, because the IDs have been: Add re-attaches each attribute to the collection
    // taking it and registers it again, so it now names the Parm that holds its original ID.
    for ( int i = 0 ; i < ( int )was_on_a.size() ; i++ )
    {
        coll_b->Add( was_on_a[i] );
    }
    for ( int i = 0 ; i < ( int )was_on_b.size() ; i++ )
    {
        coll_a->Add( was_on_b[i] );
    }

    // And the collections' own IDs, so a collection ID names the same attributes afterwards.
    coll_a->SwapID( coll_b );
}

void ParmMgrSingleton::SwapIDs( const string &aID, const string &bID )
{
    if ( aID == bID )
    {
        return;
    }

    Parm* parm_a = FindParm( aID );
    Parm* parm_b = FindParm( bID );

    if ( parm_a && parm_b )
    {
        parm_b->ChangeID( "TEMP" );
        parm_a->ChangeID( bID );
        parm_b->ChangeID( aID );

        SwapParmAttributes( parm_a, parm_b );

        // Each container finds its Parms by group and name through a map of IDs.
        if ( parm_a->GetContainer() )
        {
            parm_a->GetContainer()->UpdateGroupParmMap();
        }
        if ( parm_b->GetContainer() && parm_b->GetContainer() != parm_a->GetContainer() )
        {
            parm_b->GetContainer()->UpdateGroupParmMap();
        }
        IncNumParmChanges();
    }
}

//==== Get Names For Parm Given ID ====//
void ParmMgrSingleton::GetNames( const string& parm_id, string& container_name,
                                 string& group_name, string& parm_name )
{
    Parm* p = FindParm( parm_id );
    if ( p )
    {
        parm_name = p->GetName();
        group_name = p->GetDisplayGroupName();

        ParmContainer* pc = p->GetLinkContainer();
        if ( pc )
        {
            container_name = pc->GetName();
        }
    }
}

//Overload for getting group alias
void ParmMgrSingleton::GetNames( const string& parm_id, string& container_name,
    string& group_name, string& group_alias, string& parm_name )
{
    Parm* p = FindParm( parm_id );
    if ( p )
    {
        // As this overload accesses the group alias too, we ensure it's not part of the group_name variable
        bool include_alias = false;
        parm_name = p->GetName();
        group_name = p->GetDisplayGroupName( include_alias );
        group_alias = p->GetGroupAlias();

        ParmContainer* pc = p->GetLinkContainer();
        if ( pc )
        {
            container_name = pc->GetName();
        }
    }
}

//==== Create Parm and Add To Vector Of Parms ====//
Parm* ParmMgrSingleton::CreateParm( int type )
{
    Parm* p = nullptr;
    if ( type == vsp::PARM_DOUBLE_TYPE )
    {
        p = new Parm();
    }
    else if ( type == vsp::PARM_INT_TYPE )
    {
        p = new IntParm();
    }
    else if ( type == vsp::PARM_BOOL_TYPE )
    {
        p = new BoolParm();
    }
    else if ( type == vsp::PARM_FRACTION_TYPE )
    {
        p = new FractionParm();
    }
    else if ( type == vsp::PARM_LIMITED_INT_TYPE )
    {
        p = new LimIntParm();
    }
    else if ( type == vsp::PARM_NOTEQ_TYPE )
    {
        p = new NotEqParm();
    }
    else if ( type == vsp::PARM_POWER_INT_TYPE )
    {
        p = new PowIntParm();
    }
    return p;
}
