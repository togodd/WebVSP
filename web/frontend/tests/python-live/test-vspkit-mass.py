"""Mass helper must preserve named tensor components regardless of dict order."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src/python/python'))
sys.modules.setdefault('openvsp',types.ModuleType('openvsp'))
import vspkit
import vspkit_bodies


class NativeMass(unittest.TestCase):
    def test_named_inertia_order_and_complete_preflight(self):
        values={}
        def write(parm,value):
            values[parm]=value
            return value
        with patch.object(vspkit_bodies,'_geometry_copies',return_value=1), \
             patch.object(vspkit_bodies,'_parm',side_effect=lambda geom,name,group:name), \
             patch.object(vspkit_bodies,'_write_parm',side_effect=write), \
             patch.object(vspkit_bodies,'_write_parms_many',side_effect=lambda pairs,**kw:[write(p,v) for p,v in pairs]), \
             patch.object(vspkit.vsp,'Update',create=True), \
             patch.object(vspkit.vsp,'GetParmVal',create=True,side_effect=values.__getitem__):
            vspkit.set_mass_props('wing',mass_kg=5,inertia={'Iyz':.3,'Ixz':.2,'Ixy':.1,'Izz':3.,'Iyy':2.,'Ixx':1.})
            self.assertEqual({k:values[k] for k in ('Ixx','Iyy','Izz','Ixy','Ixz','Iyz')},
                {'Ixx':1.,'Iyy':2.,'Izz':3.,'Ixy':.1,'Ixz':.2,'Iyz':.3})
            values.clear()
            with self.assertRaisesRegex(ValueError,'inertia needs'):
                vspkit.set_mass_props('wing',mass_kg=5,inertia={'Ixx':1.,'Iyy':2.,'Izz':3.})
            self.assertEqual(values,{})


if __name__=='__main__':unittest.main()
