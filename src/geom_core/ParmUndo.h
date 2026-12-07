//
// This file is released under the terms of the NASA Open Source Agreement (NOSA)
// version 1.3 as detailed in the LICENSE file which accompanies this software.
//

// ParmUndo.h: Parm data needed for undo
// J.R Gloudemans
//
//////////////////////////////////////////////////////////////////////

#if !defined(PARMUNDO__INCLUDED_)
#define PARMUNDO__INCLUDED_

#include "Parm.h"
#include "Geom.h"

#include <string>

//==== Undo Data ====//
class ParmUndo
{
public:

    ParmUndo();
    ParmUndo( Parm* parm_ptr );

    string GetID() const              { return m_ParmID; }
    void SetID( const string &id )    { m_ParmID = id; }
    double GetVal() const             { return m_Val; }
    void SetVal( double v )           { m_Val = v; }
    double GetLastVal() const         { return m_LastVal; }
    void SetLastVal( double v )       { m_LastVal = v; }
    // Changes made in one group (non-zero) are undone together.
    int GetGroup() const              { return m_Group; }
    void SetGroup( int g )            { m_Group = g; }

protected:

    string m_ParmID;
    double m_Val;
    double m_LastVal;
    int m_Group = 0;

};


#endif // !defined(PARMUNDO__INCLUDED_)
