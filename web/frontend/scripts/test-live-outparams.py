"""Host tests for the APIs that return several values through C++ references."""
import json
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/dualWasmProbe/python'))
sys.modules['sync_bridge'] = types.SimpleNamespace(request=lambda *args: None)
import openvsp_live as vsp  # noqa: E402


class OutParameterTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': {}}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_bbox_set_returns_its_flags_and_box(self):
        self.reply = {'ok': True, 'value': {'ok': True, 'box': [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]}}
        self.assertEqual(vsp.GetBBoxSet(vsp.SET_ALL),
                         (True, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0))
        self.assertEqual(self.calls[-1], ('live_bbox_set', {'set_index': 0}))
        self.reply = {'ok': True, 'value': {'ok': False, 'box': [0.0] * 6}}
        self.assertEqual(vsp.GetBBoxSet(vsp.SET_NONE)[0], False)
        self.assertEqual(self.calls[-1][1], {'set_index': -1})

    def test_scale_independent_bbox_uses_its_own_op(self):
        self.reply = {'ok': True, 'value': {'ok': True, 'box': [0.0] * 6}}
        vsp.GetScaleIndependentBBoxSet(vsp.SET_SHOWN)
        self.assertEqual(self.calls[-1], ('live_scale_independent_bbox_set', {'set_index': 1}))

    def test_set_index_is_validated(self):
        for bad in ('all', 3, -2, 1.5, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                vsp.GetBBoxSet(bad)
        self.assertEqual(self.calls, [])

    def test_atmosphere_returns_four_values(self):
        self.reply = {'ok': True, 'value': [288.15, 101.325, 1.0, 1.0]}
        self.assertEqual(vsp.CalcAtmosphere(0.0), (288.15, 101.325, 1.0, 1.0))
        op, payload = self.calls[-1]
        self.assertEqual(op, 'live_atmosphere')
        self.assertEqual(payload['alt'], 0.0)
        self.assertEqual(payload['delta_temp'], 0.0)
        self.assertEqual(payload['atmos_type'], vsp.ATMOS_TYPE_HERRINGTON_1966)

    def test_atmosphere_packs_the_arguments(self):
        self.reply = {'ok': True, 'value': [0.0, 0.0, 0.0, 0.0]}
        vsp.CalcAtmosphere(5000.0, delta_temp=10.0, atmos_type=2)
        self.assertEqual(self.calls[-1], ('live_atmosphere', {'alt': 5000.0, 'delta_temp': 10.0,
                                                             'atmos_type': 2}))
        with self.assertRaises(ValueError):
            vsp.CalcAtmosphere('high')


class SectionPointTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': None}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_section_points_are_sent_as_one_list(self):
        vsp.SetXSecPnts('x', [(0.0, 0.0, 0.0), (1.0, -0.5, 0.0)])
        payload = self.calls[-1][1]
        self.assertEqual(self.calls[-1][0], 'live_api_write')
        self.assertEqual(payload['shape'], 'sv')
        self.assertEqual(payload['args'], ['x', '0.0,0.0,0.0\n1.0,-0.5,0.0'])

    def test_point_lists_come_back_as_vec3d_objects(self):
        self.reply = {'ok': True, 'value': [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]}
        points = vsp.GetXSecPnts('x')
        self.assertEqual(len(points), 2)
        self.assertEqual((points[0].x(), points[0].y(), points[0].z()), (1.0, 2.0, 3.0))
        self.assertEqual(repr(points[1]), 'vec3d(4.0, 5.0, 6.0)')


if __name__ == '__main__':
    unittest.main()
