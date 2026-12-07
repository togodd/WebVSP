//
// This file is released under the terms of the NASA Open Source Agreement (NOSA)
// version 1.3 as detailed in the LICENSE file which accompanies this software.
//

// ParmMgr.h: interface for the Parm Mgr Singleton.
// J.R Gloudemans
//
//////////////////////////////////////////////////////////////////////

#if !defined(PARMMGR__INCLUDED_)
#define PARMMGR__INCLUDED_

#include "Parm.h"
#include "ParmUndo.h"
#include "MessageMgr.h"

#include <map>
#include <unordered_map>
#include <vector>

using std::string;
using std::unordered_map;
using std::unordered_multimap;

struct ParmUndoStep
{
    string id;
    string label;
    double from_val = 0.0;
    double to_val = 0.0;
    int count = 1;
};

//==== Parm Manager ====//
class ParmMgrSingleton
{
private:
    ParmMgrSingleton();
    ParmMgrSingleton( ParmMgrSingleton const& copy ) = delete;          // Not Implemented
    ParmMgrSingleton& operator=( ParmMgrSingleton const& copy ) = delete; // Not Implemented

    bool m_LastUndoFlag;
    ParmUndo m_LastUndo;
    std::vector< ParmUndo > m_ParmUndoVec;
    std::vector< ParmUndo > m_ParmRedoVec;
    int m_UndoGroup = 0;        // The group changes go in now (0: each its own step)
    int m_LastUndoGroup = 0;

    static constexpr size_t MAX_UNDO_ENTRIES = 512;

    std::vector< ParmUndoStep > CollectSteps( const std::vector< ParmUndo > &vec, bool include_last, int max_steps ) const;
    string FormatParmLabel( const string &parm_id ) const;

    string m_ActiveParmID;

    unordered_map< string, Parm* > m_ParmMap;                       // ID->Parm Map
    unordered_map< string, ParmContainer* > m_ParmContainerMap;     // ID->Parm Container Map

    unordered_map< string, string > m_IDRemap;                      // oldID->newID Map
    string m_LastReset;

    int m_NumParmChanges;
    int m_ChangeCnt;

    bool m_DirtyFlag;

public:
    static ParmMgrSingleton& getInstance()
    {
        static ParmMgrSingleton instance;
        return instance;
    }

    bool AddParm( Parm* parm_ptr );
    void RemoveParm( Parm* parm_ptr );
    void AddParmContainer( ParmContainer* parm_container_ptr );
    void RemoveParmContainer( ParmContainer* parm_container_ptr );

    Parm* FindParm( const string & id );
    ParmContainer* FindParmContainer( const string & id );

    bool ValidateParmMap();
    bool ValidateParmContainerMap();

    void AddToUndoStack( Parm* parm_ptr, bool drag_flag );
    void UnDo();
    bool UnDoStep();
    bool ReDo();
    void ClearUndo();
    bool CanUndo() const;
    bool CanRedo() const;
    int GetUndoDepth() const;
    int GetRedoDepth() const;
    string GetUndoLabel() const;
    string GetRedoLabel() const;
    std::vector< ParmUndoStep > GetUndoSteps( int max_steps = 32 ) const;
    std::vector< ParmUndoStep > GetRedoSteps( int max_steps = 32 ) const;
    // Parm changes between these are one step of UnDo (a move of several Geoms, say).
    void BeginUndoGroup()                          { m_UndoGroup = ++m_LastUndoGroup; }
    void EndUndoGroup()                            { m_UndoGroup = 0; }

    void SwapIDs( const string &aID, const string &bID );

    void SetActiveParm( const string &id )         { m_ActiveParmID = id; }
    Parm* GetActiveParm()                   { return FindParm( m_ActiveParmID ); }
    int GetNumParmChanges()                 { return m_NumParmChanges; }
    void IncNumParmChanges()                { m_NumParmChanges++; }
    int GetChangeCnt()                      { m_ChangeCnt++; return m_ChangeCnt; }

    static Parm* CreateParm( int type );

    //=== Get Container, Group and Parm Name Given Parm ID ====//
    void GetNames( const string& parm_id, string& container_name, string& group_name, string& parm_name );
    void GetNames( const string& parm_id, string& container_name, string& group_name, string& group_alias, string& parm_name );

    bool GetDirtyFlag()                     { return m_DirtyFlag; }
    void SetDirtyFlag( bool flag )          { m_DirtyFlag = flag; }

};

#define ParmMgr ParmMgrSingleton::getInstance()

#endif // !defined(PARMMGR__INCLUDED_)
