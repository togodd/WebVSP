"""Host tests for the Fit Model target-point bridge."""
import json
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/dualWasmProbe/python'))
sys.modules['sync_bridge'] = types.SimpleNamespace(request=lambda *args: None)
import openvsp_live as vsp  # noqa: E402


class FitModelBridgeTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': 0}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_single_point_packs_every_field_in_order(self):
        vsp.AddFitModelTargetPt('g', 1, (1.5, 2.5, 3.5), 0, 2, 0.25, 0.75)
        payload = self.calls[-1][1]
        self.assertEqual(self.calls[-1][0], 'live_api_write')
        self.assertEqual(payload['shape'], 'siEiidd')
        self.assertEqual(payload['args'], ['g', 1, '1.5,2.5,3.5', 0, 2, 0.25, 0.75])

    def test_fixed_points_pack_a_vec3d_and_scalars(self):
        vsp.AddFitModelTargetPtFixedU('g', 0, (1.0, 2.0, 0.5), 0.4)
        self.assertEqual(self.calls[-1][1]['shape'], 'siEdI')
        self.assertEqual(self.calls[-1][1]['args'], ['g', 0, '1.0,2.0,0.5', 0.4])
        vsp.AddFitModelTargetPtFixedW('g', 0, (1.0, 2.0, 0.5), 0.6)
        self.assertEqual(self.calls[-1][1]['args'], ['g', 0, '1.0,2.0,0.5', 0.6])
        vsp.AddFitModelTargetPtFixedUW('g', 0, (1.0, 2.0, 0.5), 0.4, 0.6)
        self.assertEqual(self.calls[-1][1]['shape'], 'siEddI')
        self.assertEqual(self.calls[-1][1]['args'], ['g', 0, '1.0,2.0,0.5', 0.4, 0.6])

    def test_point_batches_pack_lists(self):
        vsp.AddFitModelTargetPtsFixedU('g', 0, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)], 0.5)
        self.assertEqual(self.calls[-1][1]['shape'], 'sivd')
        self.assertEqual(self.calls[-1][1]['args'][2], '0.0,0.0,0.0\n1.0,0.0,0.0')
        self.assertEqual(self.calls[-1][1]['args'][3], 0.5)
        vsp.AddFitModelTargetPtsFixedUs('g', 0, [(0.0, 0.0, 0.0)], [0.2, 0.4])
        self.assertEqual(self.calls[-1][1]['shape'], 'sivL')
        self.assertEqual(self.calls[-1][1]['args'][3], '0.2\n0.4')
        vsp.AddFitModelTargetPtsFixedUW('g', 0, [(0.0, 0.0, 0.0)], 0.2, 0.4)
        self.assertEqual(self.calls[-1][1]['shape'], 'sivdd')
        self.assertEqual(self.calls[-1][1]['args'][3:], [0.2, 0.4])
        vsp.AddFitModelTargetPtsFixedUWs('g', 0, [(0.0, 0.0, 0.0)], [0.2], [0.4])
        self.assertEqual(self.calls[-1][1]['shape'], 'sivLL')
        self.assertEqual(self.calls[-1][1]['args'][3:], ['0.2', '0.4'])

    def test_target_points_read_back_as_vec3d(self):
        self.reply = {'ok': True, 'value': [1.0, 2.0, 3.0]}
        point = vsp.GetFitModelTargetPt(0)
        self.assertEqual((point.x(), point.y(), point.z()), (1.0, 2.0, 3.0))
        self.assertEqual(self.calls[-1][1], {'fn': 'GetFitModelTargetPt', 'shape': 'iEv', 'args': [0]})
        vsp.GetFitModelTargetPtSurfPt(0)
        self.assertEqual(self.calls[-1][1]['shape'], 'iEv')

    def test_target_point_edits(self):
        vsp.SetFitModelTargetPt(0, (1.0, 2.0, 3.0))
        self.assertEqual(self.calls[-1][1]['shape'], 'iE')
        vsp.SetFitModelTargetPtUW(0, 0.25, 0.75)
        self.assertEqual(self.calls[-1][1], {'fn': 'SetFitModelTargetPtUW', 'shape': 'idd',
                                             'args': [0, 0.25, 0.75]})
        self.reply = {'ok': True, 'value': 2}
        self.assertEqual(vsp.MoveFitModelTargetPt(0, 1), 2)
        self.assertEqual(self.calls[-1][1]['shape'], 'nnI')


if __name__ == '__main__':
    unittest.main()
