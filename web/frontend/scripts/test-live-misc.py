"""Host tests for the scalar, vector and table bridge shapes."""
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/dualWasmProbe/python'))
sys.modules['sync_bridge'] = types.SimpleNamespace(request=lambda *args: None)
import openvsp_live as vsp  # noqa: E402


class AirfoilWriterTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps({'ok': True, 'value': None})
        vsp.request = request

    def test_writers_pack_three_arguments_and_guard_the_file(self):
        with patch('os.getcwd', return_value='/work'):
            vsp.WriteSeligAirfoil('foil/wing.dat', 'g', 0.5)
            self.assertEqual(self.calls[-1][1], {'fn': 'WriteSeligAirfoil', 'shape': 'ssd',
                                                 'args': ['/work/foil/wing.dat', 'g', 0.5]})
            vsp.WriteBezierAirfoil('/work/foil/wing.bz', 'g', 0.25)
            self.assertEqual(self.calls[-1][1]['args'], ['/work/foil/wing.bz', 'g', 0.25])
            with self.assertRaisesRegex(ValueError, 'inside /work'):
                vsp.WriteSeligAirfoil('../wing.dat', 'g', 0.5)
        self.assertEqual(len(self.calls), 2)


class ScalarShapeTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': 0}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_string_pair_returns_int(self):
        self.reply = {'ok': True, 'value': 3}
        self.assertEqual(vsp.GetNumAnalysisInputData('VSPAEROSweep', 'AlphaStart'), 3)
        self.assertEqual(self.calls[-1][1], {'fn': 'GetNumAnalysisInputData', 'shape': 'ssI',
                                             'args': ['VSPAEROSweep', 'AlphaStart']})

    def test_string_double_double_returns_string(self):
        self.reply = {'ok': True, 'value': 'src'}
        self.assertEqual(vsp.AddGeometryAnalysisAzEl('g', 1.0, 2.0), 'src')
        self.assertEqual(self.calls[-1][1]['shape'], 'sddS')
        self.assertEqual(self.calls[-1][0], 'live_api_write')

    def test_int_double_writers(self):
        self.reply = {'ok': True, 'value': 'slice'}
        self.assertEqual(vsp.AddCpSlice(0, 0.5), 'slice')
        self.assertEqual(self.calls[-1][1]['shape'], 'idS')
        vsp.AddSkinSpine('g', 0.25)
        self.assertEqual(self.calls[-1][1]['shape'], 'sdI')
        vsp.PCurveSplit('p', 1, 0.5)
        self.assertEqual(self.calls[-1][1]['shape'], 'sidI')

    def test_int_string_string_returns_string(self):
        self.reply = {'ok': True, 'value': 'parm'}
        self.assertEqual(vsp.AddUserParm(0, 'P', 'kg'), 'parm')
        self.assertEqual(self.calls[-1][1], {'fn': 'AddUserParm', 'shape': 'issS',
                                             'args': [0, 'P', 'kg']})

    def test_index_lists(self):
        self.reply = {'ok': True, 'value': [1, 5, 6]}
        self.assertEqual(vsp.GetDriverGroup('g', 0), [1, 5, 6])
        self.assertEqual(self.calls[-1][1]['shape'], 'siVint')
        self.assertEqual(vsp.GetUnsteadyGroupSurfIndexes(0), [1, 5, 6])
        self.assertEqual(self.calls[-1][1]['shape'], 'iVint')

    def test_booleans(self):
        self.reply = {'ok': True, 'value': True}
        self.assertIs(vsp.LinkAllComp('a', 'b'), True)
        self.assertEqual(self.calls[-1][1]['shape'], 'ssB')
        self.assertIs(vsp.ValidateAdvLinkParms(0), True)
        self.assertEqual(self.calls[-1][1]['shape'], 'iB')

    def test_reorder_and_clearance(self):
        vsp.ReorderAdvLinkInput(0, 'comp', 1)
        self.assertEqual(self.calls[-1][1], {'fn': 'ReorderAdvLinkInput', 'shape': 'isi',
                                             'args': [0, 'comp', 1]})
        self.reply = {'ok': True, 'value': 0.5}
        self.assertEqual(vsp.ComputeMinClearanceDistance('g', 0, False, ''), 0.5)
        self.assertEqual(self.calls[-1][1]['shape'], 'sibsD')
        self.assertEqual(vsp.SnapParm('p', 1.0, False, 0, False, ''), 0.5)
        self.assertEqual(self.calls[-1][1]['shape'], 'sdbibsD')
        self.assertEqual(self.calls[-1][1]['args'], ['p', 1.0, False, 0, False, ''])

    def test_var_presets(self):
        vsp.SetVarPresetParmVal('Set_A', 'parm', 'group', 1.5)
        self.assertEqual(self.calls[-1][1], {'fn': 'SetVarPresetParmVal', 'shape': 'sssd',
                                             'args': ['Set_A', 'parm', 'group', 1.5]})
        self.reply = {'ok': True, 'value': 1.5}
        self.assertEqual(vsp.GetVarPresetParmVal('Set_A', 'parm', 'group'), 1.5)
        self.assertEqual(self.calls[-1][1]['shape'], 'sssD')
        vsp.SetVarPresetParmVals('Set_A', [1.0, 2.0])
        self.assertEqual(self.calls[-1][1], {'fn': 'SetVarPresetParmVals', 'shape': 'svL',
                                             'args': ['Set_A', '1.0\n2.0']})

    def test_material_packs_four_vectors(self):
        vsp.AddMaterial('m', (0.1, 0.1, 0.1), (0.8, 0.8, 0.8), (0.5, 0.5, 0.5), (0.0, 0.0, 0.0), 1.0, 10.0)
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'sEEEEdd')
        self.assertEqual(payload['args'], ['m', '0.1,0.1,0.1', '0.8,0.8,0.8', '0.5,0.5,0.5',
                                           '0.0,0.0,0.0', 1.0, 10.0])

    def test_screen_grab_guards_its_file_name(self):
        with patch('os.getcwd', return_value='/work'):
            vsp.ScreenGrab('fea/grab.png', 320, 240, False)
            # autocrop defaults to false in the native declaration.
            self.assertEqual(self.calls[-1][1]['args'], ['/work/fea/grab.png', 320, 240, False, False])
            with self.assertRaisesRegex(ValueError, 'inside /work'):
                vsp.ScreenGrab('../grab.png', 64, 64, False)
        self.assertEqual(len(self.calls), 1)

    def test_point_cloud_projection_packs_two_indices(self):
        vsp.ProjectPtCloudPts('a', 'b', 0, 1)
        self.assertEqual(self.calls[-1][1], {'fn': 'ProjectPtCloudPts', 'shape': 'ssii',
                                             'args': ['a', 'b', 0, 1]})


if __name__ == '__main__':
    unittest.main()
