"""Preflight safety and analytic edge audit checks, complementary to real WASM E2E."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/python/python'))
sys.modules.setdefault('openvsp', types.ModuleType('openvsp'))
import vspkit as vk
import vspkit_components as components


class Components(unittest.TestCase):
    def test_exports_and_invalid_lofts_reject_before_writes(self):
        for name in ('add_loft_body','add_multi_wing','add_flow_duct','add_ducted_rotor','add_joint','add_conformal_bay','audit_geometry'):
            self.assertIs(getattr(vk,name),getattr(components,name))
            self.assertIn(name,vk.help()['helpers'])
            self.assertIn('vk.'+name,vk.find_api(name))
            self.assertIn('vk.'+name,vk.help(name)['signature'])
        with patch.object(components.vsp,'AddGeom',create=True) as add:
            for kwargs in [dict(kind='COBRA',length=3,sections=[]),dict(length=3,sections=[]),
                           dict(length=float('inf'),sections=[{},{}])]:
                with self.assertRaises(ValueError): vk.add_loft_body('Invalid',**kwargs)
            add.assert_not_called()

    def test_zero_length_feature_edges_and_unknown_poses_are_rejected(self):
        with patch.object(components.vsp,'FindGeoms',return_value=[],create=True):
            with self.assertRaises(ValueError): vk.audit_geometry(edge_pairs=[([[0,0,0],[0,0,0]],[[0,0,0],[1,0,0]])])
            with self.assertRaises(ValueError): vk.audit_geometry(joints=[{'poses_deg':{'cruise':0}}],sample_poses=['hover'])
            result=vk.audit_geometry(edge_pairs=[([[0,0,0],[1,0,0]],[[0,0,0],[-1,0,0]])])
            self.assertEqual(result['edge_parallelism_deg'],[0.])
            self.assertIn('no continuous',result['scope'])


if __name__=='__main__': unittest.main()
