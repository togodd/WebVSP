"""Native airfoil helpers preserve file case and expose the full shape set."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/python/python'))
sys.modules.setdefault('openvsp', types.ModuleType('openvsp'))
import vspkit

NAMES = (
    'XS_POINT', 'XS_CIRCLE', 'XS_ELLIPSE', 'XS_SUPER_ELLIPSE', 'XS_ROUNDED_RECTANGLE',
    'XS_FILE_AIRFOIL', 'XS_FOUR_SERIES', 'XS_SIX_SERIES', 'XS_BICONVEX', 'XS_WEDGE',
    'XS_CST_AIRFOIL', 'XS_FIVE_DIGIT', 'XS_FIVE_DIGIT_MOD', 'XS_ONE_SIX_SERIES',
    'XS_VKT_AIRFOIL', 'XS_FOUR_DIGIT_MOD', 'XS_AC25_773',
)
for _value, _name in enumerate(NAMES):
    setattr(vspkit.vsp, _name, _value)


class FakeAirfoil:
    def __init__(self):
        self.shape = {}
        self.values = {}
        self.read_paths = []

    def GetXSecSurf(self, geom, index):
        return 'surf'

    def GetNumXSec(self, surf):
        return 1

    def ChangeXSecShape(self, surf, index, shape):
        self.shape[(surf, index)] = shape

    def GetXSec(self, surf, index):
        return 'section'

    def GetXSecParm(self, section, name):
        return name

    def SetParmValUpdate(self, parm, value):
        self.values[parm] = value

    def GetParmVal(self, parm):
        return self.values[parm]

    def GetXSecShape(self, section):
        return self.shape[('surf', 0)]

    def ReadFileAirfoil(self, section, path):
        self.read_paths.append(path)

    def GetAirfoilUpperPnts(self, section):
        return [(0, 0, 0), (0.5, 0.06, 0), (1, 0, 0)]

    def GetAirfoilLowerPnts(self, section):
        return [(0, 0, 0), (0.5, -0.03, 0), (1, 0, 0)]

    def Update(self):
        pass


class AirfoilFamilies(unittest.TestCase):
    def setUp(self):
        self.native = FakeAirfoil()
        for name in NAMES:
            setattr(self.native, name, getattr(vspkit.vsp, name))
        patcher = patch.object(vspkit, 'vsp', self.native)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_file_path_keeps_workspace_case(self):
        result = vspkit.set_airfoil('wing', 'file:/work/WingSection.DAT')
        self.assertEqual(self.native.read_paths, ['/work/WingSection.DAT'])
        self.assertEqual(result['shape'], vspkit.vsp.XS_FILE_AIRFOIL)

    def test_vkt_and_modified_families_write_their_native_parameters(self):
        vkt = vspkit.set_airfoil('wing', {
            'type': 'vkt', 'epsilon': 0.1, 'kappa': 0.2, 'tau_deg': 3.0,
        })
        self.assertEqual(vkt['shape'], vspkit.vsp.XS_VKT_AIRFOIL)
        self.assertEqual(self.native.values['Epsilon'], 0.1)
        self.assertEqual(self.native.values['Kappa'], 0.2)
        self.assertEqual(self.native.values['Tau'], 3.0)

        modified = vspkit.set_airfoil('wing', {
            'type': 'naca5_modified', 'thickness_ratio': 0.12, 'ideal_cl': 0.3,
            'camber_location': 0.4, 'thickness_location': 0.35,
            'leading_edge_radius_index': 6,
        })
        self.assertEqual(modified['shape'], vspkit.vsp.XS_FIVE_DIGIT_MOD)
        self.assertEqual(self.native.values['ThickChord'], 0.12)
        self.assertEqual(self.native.values['IdealCl'], 0.3)
        self.assertEqual(self.native.values['ThickLoc'], 0.35)


if __name__ == '__main__':
    unittest.main()
