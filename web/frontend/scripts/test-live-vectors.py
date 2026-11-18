"""Host tests for the vector surface queries and their named result arrays."""
import json
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/dualWasmProbe/python'))
sys.modules['sync_bridge'] = types.SimpleNamespace(request=lambda *args: None)
import openvsp_live as vsp  # noqa: E402


class VectorQueryTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': {'u': [0.5], 'w': [0.25], 'd': [0.0]}}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_projection_returns_three_lists(self):
        self.assertEqual(vsp.ProjVecPnt01('g', 0, [(1.0, 2.0, 3.0)]), ([0.5], [0.25], [0.0]))
        op, payload = self.calls[-1]
        self.assertEqual(op, 'live_vec_proj_pnt01')
        self.assertEqual(payload['geom_id'], 'g')
        self.assertEqual(payload['surf_index'], 0)
        self.assertEqual(payload['points'], [[1.0, 2.0, 3.0]])
        self.assertNotIn('u0s', payload)

    def test_guessed_projection_adds_starting_values(self):
        vsp.ProjVecPnt01Guess('g', 1, [(1.0, 2.0, 3.0)], [0.4], [0.6])
        payload = self.calls[-1][1]
        self.assertEqual(payload['u0s'], [0.4])
        self.assertEqual(payload['w0s'], [0.6])
        self.assertEqual(payload['surf_index'], 1)

    def test_axis_projection_carries_the_axis(self):
        vsp.AxisProjVecPnt01('g', 0, 2, [(1.0, 2.0, 3.0)])
        self.assertEqual(self.calls[-1][0], 'live_vec_axis_proj_pnt01')
        self.assertEqual(self.calls[-1][1]['iaxis'], 2)
        vsp.AxisProjVecPnt01Guess('g', 0, 1, [(1.0, 2.0, 3.0)], [0.1], [0.2])
        self.assertEqual(self.calls[-1][1]['u0s'], [0.1])

    def test_rst_inversion_returns_four_lists(self):
        self.reply = {'ok': True, 'value': {'r': [0.5], 's': [0.5], 't': [0.0], 'd': [0.01]}}
        self.assertEqual(vsp.FindRSTVec('g', 0, [(1.0, 2.0, 3.0)]),
                         ([0.5], [0.5], [0.0], [0.01]))
        self.assertEqual(self.calls[-1][0], 'live_vec_find_rst')
        vsp.FindRSTVecGuess('g', 0, [(1.0, 2.0, 3.0)], [0.5], [0.5], [0.0])
        payload = self.calls[-1][1]
        self.assertEqual((payload['r0s'], payload['s0s'], payload['t0s']), ([0.5], [0.5], [0.0]))

    def test_coordinate_conversions_use_their_own_keys(self):
        self.reply = {'ok': True, 'value': {'l': [0.5], 'm': [0.25], 'n': [0.0]}}
        self.assertEqual(vsp.ConvertRSTtoLMNVec('g', 0, [0.5], [0.5], [0.0]),
                         ([0.5], [0.25], [0.0]))
        payload = self.calls[-1][1]
        self.assertEqual(payload['to'], 'lmn')
        self.assertEqual((payload['r'], payload['s'], payload['t']), ([0.5], [0.5], [0.0]))
        self.reply = {'ok': True, 'value': {'r': [0.5], 's': [0.25], 't': [0.0]}}
        self.assertEqual(vsp.ConvertLMNtoRSTVec('g', 0, [0.5], [0.5], [0.0]),
                         ([0.5], [0.25], [0.0]))
        payload = self.calls[-1][1]
        self.assertEqual(payload['to'], 'rst')
        self.assertEqual((payload['l'], payload['m'], payload['n']), ([0.5], [0.5], [0.0]))

    def test_curvature_returns_four_lists(self):
        self.reply = {'ok': True, 'value': {'k1': [1.0], 'k2': [0.5], 'ka': [0.75], 'kg': [0.5]}}
        self.assertEqual(vsp.CompVecCurvature01('g', 0, [0.5], [0.5]), ([1.0], [0.5], [0.75], [0.5]))
        self.assertEqual(self.calls[-1][0], 'live_vec_curvature')

    def test_argument_validation(self):
        for bad in ([], [(1.0, 2.0)], [(1.0, 2.0, 3.0, 4.0)], 'point'):
            with self.subTest(points=bad), self.assertRaises(ValueError):
                vsp.ProjVecPnt01('g', 0, bad)
        with self.assertRaises(ValueError):
            vsp.ProjVecPnt01Guess('g', 0, [(1.0, 2.0, 3.0)], 'u', [0.5])
        self.assertEqual(self.calls, [])


class EllipsoidVktTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': []}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_surface_points_pack_two_vectors_and_counts(self):
        vsp.GetEllipsoidSurfPnts((0.0, 0.0, 0.0), (2.0, 1.0, 0.5))
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'EEii')
        # The native defaults fill the two point counts in.
        self.assertEqual(payload['args'], ['0.0,0.0,0.0', '2.0,1.0,0.5', 20, 20])

    def test_cp_distribution_packs_a_point_list(self):
        self.reply = {'ok': True, 'value': [-0.25]}
        self.assertEqual(vsp.GetEllipsoidCpDist([(1.0, 0.0, 0.0)], (2.0, 1.0, 0.5), (10.0, 0.0, 0.0)),
                         [-0.25])
        self.assertEqual(self.calls[-1][1]['args'],
                         ['1.0,0.0,0.0', '2.0,1.0,0.5', '10.0,0.0,0.0'])
        self.assertEqual(self.calls[-1][1]['shape'], 'vEE')

    def test_flow_integral_packs_a_vector_and_axis(self):
        self.reply = {'ok': True, 'value': 0.5}
        self.assertEqual(vsp.IntegrateEllipsoidFlow((2.0, 1.0, 0.5), 1), 0.5)
        self.assertEqual(self.calls[-1][1], {'fn': 'IntegrateEllipsoidFlow', 'shape': 'EiD',
                                             'args': ['2.0,1.0,0.5', 1]})

    def test_vkt_packs_four_scalars_and_points(self):
        self.reply = {'ok': True, 'value': [1.0]}
        vsp.GetVKTAirfoilCpDist(4.0, 0.1, 0.05, 0.1, [(0.0, 0.0, 0.0)])
        self.assertEqual(self.calls[-1][1]['shape'], 'ddddv')
        self.assertEqual(self.calls[-1][1]['args'], [4.0, 0.1, 0.05, 0.1, '0.0,0.0,0.0'])


class MatrixTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0],
                                            [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_get_returns_four_rows(self):
        self.assertEqual(vsp.GetXSecSurfGlobalXForm('surf')[0], [1.0, 0.0, 0.0, 0.0])
        self.assertEqual(self.calls[-1], ('live_xsec_surf_xform', {'xsec_surf_id': 'surf'}))

    def test_set_accepts_rows_or_a_flat_list(self):
        vsp.SetXSecSurfGlobalXForm('surf', [[1, 0, 0, 2], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        self.assertEqual(self.calls[-1], ('live_set_xsec_surf_xform',
                                          {'xsec_surf_id': 'surf',
                                           'rows': [[1.0, 0.0, 0.0, 2.0], [0.0, 1.0, 0.0, 0.0],
                                                    [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]}))
        vsp.SetXSecSurfGlobalXForm('surf', [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
        self.assertEqual(self.calls[-1][1]['rows'][0], [1.0, 0.0, 0.0, 0.0])

    def test_set_rejects_a_bad_shape(self):
        for bad in ([[1, 0], [0, 1]], [1, 2, 3], 'matrix', [[1, 0, 0, 0]] * 3):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                vsp.SetXSecSurfGlobalXForm('surf', bad)
        self.assertEqual(self.calls, [])


class Vec3dSequenceTest(unittest.TestCase):
    def test_points_are_sequences(self):
        point = vsp._Vec3d((1.0, 2.0, 3.0))
        self.assertEqual(len(point), 3)
        self.assertEqual(point[2], 3.0)
        self.assertEqual(list(point), [1.0, 2.0, 3.0])
        self.assertEqual('%r,%r,%r' % (point[0], point[1], point[2]), '1.0,2.0,3.0')


class VectorTableTest(unittest.TestCase):
    """CompVecPntRST, CompVecDegenPnt01 and SetPCurve ride the generic table."""

    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': [[1.0, 2.0, 3.0]]}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_point_queries_send_three_lists(self):
        points = vsp.CompVecPntRST('g', 0, [0.5], [0.25], [0.0])
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'siLLL')
        self.assertEqual(payload['args'], ['g', 0, '0.5', '0.25', '0.0'])
        self.assertEqual((points[0].x(), points[0].y(), points[0].z()), (1.0, 2.0, 3.0))

    def test_degenerate_points_carry_the_type(self):
        vsp.CompVecDegenPnt01('g', 0, 2, [0.0, 1.0], [0.5, 0.5])
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'siiLL')
        self.assertEqual(payload['args'], ['g', 0, 2, '0.0\n1.0', '0.5\n0.5'])

    def test_pcurve_packs_two_lists_and_a_type(self):
        self.reply = {'ok': True, 'value': None}
        vsp.SetPCurve('g', 3, [0.0, 0.5, 1.0], [0.0, 0.1, 0.0], 1)
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'siLLi')
        self.assertEqual(payload['args'], ['g', 3, '0.0\n0.5\n1.0', '0.0\n0.1\n0.0', 1])


class SelectionSetTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': None}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_reflect_vector_is_an_index_list(self):
        self.reply = {'ok': True, 'value': [0, 2]}
        self.assertEqual(vsp.GetCompleteCSReflectVec(), [0, 2])
        self.assertEqual(self.calls[-1], ('live_api', {'fn': 'GetCompleteCSReflectVec',
                                                      'shape': 'Vint0', 'args': []}))

    def test_group_membership_packs_an_index_list(self):
        vsp.AddSelectedToCSGroup([0, 1], 2)
        self.assertEqual(self.calls[-1][1], {'fn': 'AddSelectedToCSGroup', 'shape': 'Vii',
                                             'args': ['0\n1', 2]})
        vsp.RemoveSelectedFromCSGroup([3], 2)
        self.assertEqual(self.calls[-1][1]['args'], ['3', 2])
        with self.assertRaises(TypeError):
            vsp.AddSelectedToCSGroup([0.5], 0)

    def test_inside_surface_returns_flags(self):
        self.reply = {'ok': True, 'value': [True, False]}
        self.assertEqual(vsp.VecInsideSurf('g', 0, [(0.0, 0.0, 0.0), (9.0, 9.0, 9.0)]), [True, False])
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'sivB')
        self.assertEqual(payload['args'], ['g', 0, '0.0,0.0,0.0\n9.0,9.0,9.0'])

    def test_cfd_source_packs_type_geom_index_and_lengths(self):
        self.reply = {'ok': True, 'value': 'source'}
        self.assertEqual(vsp.AddCFDSource(0, 'g', 1, 1.0, 2.0, 0.5, 0.5), 'source')
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'isidddd')
        # The four trailing point lengths keep their native defaults.
        self.assertEqual(payload['args'], [0, 'g', 1, 1.0, 2.0, 0.5, 0.5])


if __name__ == '__main__':
    unittest.main()
