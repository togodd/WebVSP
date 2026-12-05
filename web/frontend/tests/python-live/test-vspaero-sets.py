"""Pure checks for mixed wing/body VSPAERO set selection helpers."""
from __future__ import annotations

import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/python/python"))
sys.modules.setdefault("openvsp", types.ModuleType("openvsp"))
import vspkit
import vspkit_aero


class FakeVsp:
    SET_FIRST_USER = 3
    SET_NONE = -1

    def __init__(self):
        self.names = ["All", "Shown", "Not_Shown"] + [f"Set_{index}" for index in range(4)]
        self.sets = [set() for _ in self.names]
        self.geoms = ["wing", "body"]
        self.flags = {geom: [False] * len(self.names) for geom in self.geoms}

    def GetNumSets(self):
        return len(self.names)

    def GetSetName(self, index):
        return self.names[index]

    def SetSetName(self, index, name):
        self.names[index] = name

    def GetGeomSetAtIndex(self, index):
        return [geom for geom in self.geoms if self.flags[geom][index]]

    def FindGeoms(self):
        return self.geoms

    def SetSetFlag(self, geom, index, enabled):
        self.flags[geom][index] = bool(enabled)

    def Update(self):
        pass

    def GetActuatorDiskIDVec(self):
        return []


class VspaeroSetSelection(unittest.TestCase):
    def test_classifier_separates_wings_from_thick_bodies(self):
        thin, thick = vspkit._classify_vspaero_geometry_types(
            {"wing": "WING", "body": "FUSELAGE", "prop": "PROP"})
        self.assertEqual(thin, ["wing"])
        self.assertEqual(thick, ["body", "prop"])

    def configure(self, mode, types, **values):
        fake = FakeVsp()
        fake.geoms = list(types)
        settings = {}
        fake.GetGeomTypeName = types.__getitem__
        def write(parm, value):
            settings[parm] = value
            return value
        with patch.object(vspkit, 'vsp', fake), \
             patch.object(vspkit_aero, '_vspaero_settings_id', return_value='container'), \
             patch.object(vspkit_aero, '_parm', side_effect=lambda c, n, g: n), \
             patch.object(vspkit_aero, '_write_parm', side_effect=write), \
             patch.object(vspkit_aero, '_write_parms_many', side_effect=lambda pairs, **kw: [write(p, v) for p, v in pairs]), \
             patch.object(vspkit_aero, '_api', side_effect=lambda name: {
                 'FindParm': lambda c, n, g: n,
                 'GetParmLowerLimit': lambda p: -1,
                 'GetParmUpperLimit': lambda p: 999,
                 'GetParmVal': settings.__getitem__, 'Update': fake.Update,
             }[name]):
            return vspkit.configure_vspaero(mode=mode, **values)

    def test_pure_wing_uses_all_thin_set(self):
        result = self.configure('vlm', {'wing': 'WING'})
        self.assertEqual((result['GeomSet'], result['ThinGeomSet']), (-1, 0))

    def test_mixed_vlm_excludes_thick_bodies(self):
        for mode in ('vlm', 'thin'):
            result = self.configure(mode, {'wing': 'WING', 'body': 'FUSELAGE'})
            self.assertEqual(result['GeomSet'], -1)
            self.assertGreaterEqual(result['ThinGeomSet'], 3)
            self.assertEqual(result['geometry_sets']['thin']['geometries'], ['wing'])
            self.assertEqual(result['geometry_sets']['excluded_thick_bodies'], ['body'])

    def test_hybrid_explicitly_includes_both_sets(self):
        result = self.configure('hybrid', {'wing': 'WING', 'body': 'FUSELAGE'})
        self.assertGreaterEqual(result['GeomSet'], 3)
        self.assertNotEqual(result['GeomSet'], result['ThinGeomSet'])
        self.assertEqual(result['geometry_sets']['thick']['geometries'], ['body'])

    def test_explicit_sets_are_preserved(self):
        result = self.configure('vlm', {'wing': 'WING', 'body': 'FUSELAGE'},
                                GeomSet=-1, ThinGeomSet=6)
        self.assertEqual(result['ThinGeomSet'], 6)
        self.assertNotIn('geometry_sets', result)

    def test_thick_only_vlm_requires_explicit_selection(self):
        with self.assertRaisesRegex(ValueError, 'at least one WING'):
            self.configure('vlm', {'body': 'FUSELAGE'})

    def test_reserved_set_uses_an_empty_user_set_and_reads_back(self):
        fake = FakeVsp()
        original = vspkit.vsp
        try:
            vspkit.vsp = fake
            index = vspkit._reserve_vspaero_set("WebVSP_VLM_Thin", ["wing"])
            self.assertGreaterEqual(index, 3)
            self.assertEqual(fake.GetSetName(index), "WebVSP_VLM_Thin")
            self.assertEqual(fake.GetGeomSetAtIndex(index), ["wing"])
        finally:
            vspkit.vsp = original


if __name__ == "__main__":
    unittest.main()
