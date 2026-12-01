"""Pure checks for mixed wing/body VSPAERO set selection helpers."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/python/python"))
sys.modules.setdefault("openvsp", types.ModuleType("openvsp"))
import vspkit


class FakeVsp:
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


class VspaeroSetSelection(unittest.TestCase):
    def test_classifier_separates_wings_from_thick_bodies(self):
        thin, thick = vspkit._classify_vspaero_geometry_types(
            {"wing": "WING", "body": "FUSELAGE", "prop": "PROP"})
        self.assertEqual(thin, ["wing"])
        self.assertEqual(thick, ["body", "prop"])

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
