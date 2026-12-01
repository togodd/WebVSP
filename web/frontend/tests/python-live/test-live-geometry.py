"""Host tests for geometry hierarchy and rename forwarding."""
import json
import re
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/python/python'))
sys.modules['sync_bridge'] = types.SimpleNamespace(request=lambda *args: None)
import openvsp_live as vsp  # noqa: E402


class GeometryApiTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': None}
        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)
        vsp.request = request

    def test_native_xsec_and_subsurface_enums(self):
        header = (Path(__file__).resolve().parents[4] / 'src/geom_api/APIDefines.h').read_text()
        for enum in ('XSEC_CRV_TYPE', 'SUBSURF_TYPE'):
            body = re.search(r'\benum\s+' + enum + r'\s*\{(.*?)\}', header, re.S).group(1)
            body = re.sub(r'/\*.*?\*/|//[^\n]*', '', body, flags=re.S)
            value = -1
            for item in body.split(','):
                item = item.strip()
                if not item:
                    continue
                parts = item.split('=', 1)
                name = parts[0].strip()
                value = int(parts[1].strip(), 0) if len(parts) == 2 else value + 1
                self.assertEqual(getattr(vsp, name), value, name)

    def test_queries(self):
        vsp.FindGeoms()
        self.assertEqual(self.calls[-1][0], 'find_geoms')
        vsp.FindGeom('Wing', 2)
        self.assertEqual(self.calls[-1], ('find_geom', {'name': 'Wing', 'index': 2}))
        vsp.GetGeomName('g')
        self.assertEqual(self.calls[-1], ('geom_name', {'geom_id': 'g'}))
        vsp.GetGeomTypeName('g')
        self.assertEqual(self.calls[-1], ('geom_type', {'geom_id': 'g'}))
        vsp.GetGeomParent('g')
        self.assertEqual(self.calls[-1], ('geom_parent', {'geom_id': 'g'}))
        vsp.GetGeomChildren('g')
        self.assertEqual(self.calls[-1], ('geom_children', {'geom_id': 'g'}))

    def test_surface_queries(self):
        u, w = 0.12345678901234566, 0.9876543210987654
        self.reply['value'] = [u, w, -u]
        for func, op in ((vsp.CompPnt01, 'live_comp_pnt01'), (vsp.CompNorm01, 'live_comp_norm01')):
            result = func(geom_id='g', surf_indx=2, u=u, w=w)
            self.assertEqual((result.x(), result.y(), result.z()), (u, w, -u))
            self.assertEqual(self.calls[-1], (op, {'geom_id': 'g', 'surf_indx': 2, 'u': u, 'w': w}))
        self.reply = {'ok': False, 'error': {'message': 'invalid surface'}}
        with self.assertRaisesRegex(vsp.OpenVSPError, 'invalid surface'):
            vsp.CompPnt01('g', -1, u, w)
        with self.assertRaises(vsp.OpenVSPError):
            vsp.CompNorm01('g', 0, float('nan'), w)

    def test_surface_vector_forwarding(self):
        self.reply['value'] = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
        points = vsp.CompVecPnt01('g', 0, [0.1, 0.2], [0.3, 0.4])
        self.assertEqual(self.calls[-1], ('live_comp_vec_pnt01', {'geom_id': 'g', 'surf_indx': 0, 'us': [0.1, 0.2], 'ws': [0.3, 0.4]}))
        self.assertEqual([(p.x(), p.y(), p.z()) for p in points], [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)])
        vsp.CompVecNorm01('g', 1, [0.5], [0.5])
        self.assertEqual(self.calls[-1][0], 'live_comp_vec_norm01')
        self.reply['value'] = [1.0, 0.25, 0.75]
        self.assertEqual(vsp.ProjPnt01('g', 0, (1.0, 2.0, 3.0)), (1.0, 0.25, 0.75))
        self.assertEqual(self.calls[-1], ('live_proj_pnt01', {'geom_id': 'g', 'surf_indx': 0, 'point': [1.0, 2.0, 3.0]}))
        self.reply['value'] = [1.0, 2.0, 1.5, 2.0]
        self.assertEqual(vsp.CompCurvature01('g', 0, 0.25, 0.75), (1.0, 2.0, 1.5, 2.0))
        self.assertEqual(self.calls[-1], ('live_comp_curvature01', {'geom_id': 'g', 'surf_indx': 0, 'u': 0.25, 'w': 0.75}))
        self.reply['value'] = [[0.0, 1.0], [0.0, 0.5, 1.0]]
        self.assertEqual(vsp.GetUWTess01('g', 0), ([0.0, 1.0], [0.0, 0.5, 1.0]))
        self.assertEqual(self.calls[-1], ('live_uw_tess01', {'geom_id': 'g', 'surf_indx': 0}))
        with self.assertRaisesRegex(ValueError, 'matching'):
            vsp.CompVecPnt01('g', 0, [0.1], [0.2, 0.3])

    def test_attribute_forwarding(self):
        self.reply['value'] = 'attr-1'
        self.assertEqual(vsp.AddAttributeDouble('coll', 'mass', 12.5), 'attr-1')
        self.assertEqual(self.calls[-1], ('live_attribute_add', {'collection_id': 'coll', 'name': 'mass', 'kind': 'double', 'payload': '12.5'}))
        vsp.AddAttributeBool('coll', 'flag', True)
        self.assertEqual(self.calls[-1][1]['payload'], '1')
        vsp.AddAttributeVec3d('coll', 'anchor', [(1.0, 2.0, 3.0)])
        self.assertEqual(self.calls[-1][1]['payload'], '1.0,2.0,3.0')
        vsp.AddAttributeDoubleMatrix('coll', 'm', [[1.0, 2.0], [3.0, 4.0]])
        self.assertEqual(self.calls[-1][1]['payload'], '1.0,2.0;3.0,4.0')
        self.assertEqual(vsp.GetAttributeID('coll', 'mass'), 'attr-1')
        self.assertEqual(self.calls[-1], ('live_attribute_get_id', {'collection_id': 'coll', 'name': 'mass', 'index': 0}))
        self.reply['value'] = ['attr-1', 'attr-2']
        self.assertEqual(vsp.GetAttributeIDVec('coll', 'mass'), ['attr-1', 'attr-2'])
        self.assertEqual(self.calls[-1], ('live_attribute_ids_by_name', {'collection_id': 'coll', 'name': 'mass'}))
        self.reply['value'] = [[1, 2], [3, 4]]
        self.assertEqual(vsp.GetAttributeIntMatrixVal('attr-1'), [[1, 2], [3, 4]])
        self.assertEqual(self.calls[-1], ('live_attribute_matrix', {'attribute_id': 'attr-1', 'kind': 'int'}))
        vsp.SetAttributeDoubleMatrix('attr-1', [[0.5]])
        self.assertEqual(self.calls[-1], ('live_attribute_set_matrix', {'attribute_id': 'attr-1', 'kind': 'double', 'rows': [[0.5]]}))
        with self.assertRaisesRegex(ValueError, 'matrix'):
            vsp.AddAttributeIntMatrix('coll', 'bad', [])
        with self.assertRaisesRegex(ValueError, 'integer'):
            vsp.AddAttributeInt('coll', 'bad', 1.5)

    def test_surface_query_forwarding(self):
        self.reply['value'] = [1.0, 0.0, 0.0]
        tangent = vsp.CompTanU01('g', 0, 0.25, 0.75)
        self.assertEqual((tangent.x(), tangent.y(), tangent.z()), (1.0, 0.0, 0.0))
        self.assertEqual(self.calls[-1], ('live_xsec_tangent_u', {'geom_id': 'g', 'surf_indx': 0, 'u': 0.25, 'w': 0.75}))
        vsp.CompTanW01('g', 0, 0.25, 0.75)
        self.assertEqual(self.calls[-1][0], 'live_xsec_tangent_w')
        self.reply['value'] = 0.125
        self.assertEqual(vsp.CompareGeomSurfaces('a', 'b'), 0.125)
        self.assertEqual(self.calls[-1], ('live_compare_geom_surfaces', {'geom_a': 'a', 'geom_b': 'b'}))
        self.reply['value'] = True
        self.assertIs(vsp.InsideSurf('g', 0, (1.0, 2.0, 3.0)), True)
        self.assertEqual(self.calls[-1], ('live_inside_surf', {'geom_id': 'g', 'surf_indx': 0, 'point': [1.0, 2.0, 3.0]}))
        self.reply['value'] = [0.0, 0.0, 1.0]
        rst = vsp.CompPntRST('g', 0, 0.5, 0.5, 0.5)
        self.assertEqual((rst.x(), rst.y(), rst.z()), (0.0, 0.0, 1.0))
        self.assertEqual(self.calls[-1], ('live_comp_pnt_rst', {'geom_id': 'g', 'surf_indx': 0, 'r': 0.5, 's': 0.5, 't': 0.5}))
        self.reply['value'] = [1.0, 2.0, 3.0]
        self.assertEqual(vsp.ConvertRSTtoLMN('g', 0, 0.1, 0.2, 0.3), (1.0, 2.0, 3.0))
        self.assertEqual(self.calls[-1], ('live_convert_rst_lmn', {'geom_id': 'g', 'surf_indx': 0, 'values': [0.1, 0.2, 0.3]}))
        vsp.ConvertLMNtoRST('g', 0, 1.0, 2.0, 3.0)
        self.assertEqual(self.calls[-1][0], 'live_convert_lmn_rst')
        self.reply['value'] = [0.5, 0.25, 0.75]
        self.assertEqual(vsp.ProjPnt01Guess('g', 0, (1.0, 2.0, 3.0), 0.1, 0.2), (0.5, 0.25, 0.75))
        self.assertEqual(self.calls[-1], ('live_proj_pnt01_guess', {'geom_id': 'g', 'surf_indx': 0, 'point': [1.0, 2.0, 3.0], 'extra': [0.1, 0.2]}))
        vsp.AxisProjPnt01('g', 0, 2, (1.0, 2.0, 3.0))
        self.assertEqual(self.calls[-1][1]['extra'], [2])
        vsp.AxisProjPnt01Guess('g', 0, 2, (1.0, 2.0, 3.0), 0.1, 0.2)
        self.assertEqual(self.calls[-1][1]['extra'], [2, 0.1, 0.2])
        self.reply['value'] = [0.5, 0, 0.25, 0.75]
        self.assertEqual(vsp.ProjPnt01I('g', (1.0, 2.0, 3.0)), (0.5, 0, 0.25, 0.75))
        self.assertEqual(self.calls[-1], ('live_proj_pnt01_i', {'geom_id': 'g', 'point': [1.0, 2.0, 3.0]}))
        vsp.AxisProjPnt01I('g', (1.0, 2.0, 3.0), 2)
        self.assertEqual(self.calls[-1][1]['iaxis'], 2)
        self.reply['value'] = [0.5, 0.1, 0.2, 0.3]
        self.assertEqual(vsp.FindRST('g', 0, (1.0, 2.0, 3.0)), (0.5, 0.1, 0.2, 0.3))
        self.assertEqual(self.calls[-1], ('live_find_rst', {'geom_id': 'g', 'surf_indx': 0, 'point': [1.0, 2.0, 3.0]}))
        vsp.FindRSTGuess('g', 0, (1.0, 2.0, 3.0), 0.1, 0.2, 0.3)
        self.assertEqual(self.calls[-1][1]['guess'], [0.1, 0.2, 0.3])

    def test_parameter_metadata_forwarding(self):
        self.reply['value'] = 'Total length'
        self.assertEqual(vsp.GetParmDescript('p'), 'Total length')
        self.assertEqual(self.calls[-1], ('live_parm_descript', {'parm_id': 'p'}))
        vsp.SetParmDescript('p', 'New text')
        self.assertEqual(self.calls[-1], ('live_parm_set_descript', {'parm_id': 'p', 'description': 'New text'}))
        self.reply['value'] = 'container-1'
        self.assertEqual(vsp.GetParmContainer('p'), 'container-1')
        self.assertEqual(self.calls[-1], ('live_parm_container', {'parm_id': 'p'}))
        self.reply['value'] = 0.5
        self.assertEqual(vsp.SetParmValLimits('p', 0.5, 0.1, 0.9), 0.5)
        self.assertEqual(self.calls[-1], ('live_parm_set_limits', {'parm_id': 'p', 'values': [0.5, 0.1, 0.9]}))
        with self.assertRaisesRegex(ValueError, 'finite'):
            vsp.SetParmValLimits('p', float('nan'), 0, 1)
        with self.assertRaisesRegex(ValueError, 'description'):
            vsp.SetParmDescript('p', None)

    def test_batch_geometry_forwarding(self):
        self.reply['value'] = ['c1', 'c2']
        self.assertEqual(vsp.CloneGeomVec(['a', 'b']), ['c1', 'c2'])
        self.assertEqual(self.calls[-1], ('live_clone_geom_vec', {'geom_ids': ['a', 'b'], 'name_suffix': '_Clone'}))
        vsp.CloneGeomVec(['a'], '_Copy')
        self.assertEqual(self.calls[-1][1]['name_suffix'], '_Copy')
        vsp.DeleteGeomVec(['a', 'b'], 1)
        self.assertEqual(self.calls[-1], ('live_delete_geom_vec', {'geom_ids': ['a', 'b'], 'clone_delete': 1}))
        vsp.CopyPasteSet(3, 4)
        self.assertEqual(self.calls[-1], ('live_copy_paste_set', {'copy_index': 3, 'paste_index': 4}))
        self.reply['value'] = 'attr-1'
        self.assertEqual(vsp.GetGeomSetCollection(0), 'attr-1')
        self.assertEqual(self.calls[-1], ('live_geom_set_collection', {'index': 0}))
        for bad in ([], [''], 'a'):
            with self.assertRaisesRegex(ValueError, '[Gg]eometry IDs'):
                vsp.CloneGeomVec(bad)
        with self.assertRaisesRegex(ValueError, 'Set indices'):
            vsp.CopyPasteSet(-1, 0)

    def test_geometry_display_forwarding(self):
        self.reply['value'] = 1
        self.assertEqual(vsp.GetGeomDrawType('g'), 1)
        self.assertEqual(self.calls[-1], ('live_geom_draw_type', {'geom_id': 'g'}))
        self.assertEqual(vsp.GetGeomDisplayType('g'), 1)
        self.assertEqual(self.calls[-1], ('live_geom_display_type', {'geom_id': 'g'}))
        vsp.SetGeomDrawType('g', 2)
        self.assertEqual(self.calls[-1], ('live_geom_set_draw_type', {'geom_id': 'g', 'type': 2}))
        vsp.SetGeomDisplayType('g', 3)
        self.assertEqual(self.calls[-1], ('live_geom_set_display_type', {'geom_id': 'g', 'type': 3}))
        self.reply['value'] = [10.0, 20.0, 30.0]
        colour = vsp.GetGeomWireColor('g')
        self.assertEqual((colour.x(), colour.y(), colour.z()), (10.0, 20.0, 30.0))
        self.assertEqual(self.calls[-1], ('live_geom_wire_color', {'geom_id': 'g'}))
        vsp.SetGeomWireColor('g', (1, 2, 3))
        self.assertEqual(self.calls[-1], ('live_geom_set_wire_color', {'geom_id': 'g', 'rgb': [1, 2, 3]}))
        self.reply['value'] = 'Default'
        self.assertEqual(vsp.GetGeomMaterialName('g'), 'Default')
        self.assertEqual(self.calls[-1], ('live_geom_material', {'geom_id': 'g'}))
        vsp.SetGeomMaterialName('g', 'Aluminum')
        self.assertEqual(self.calls[-1], ('live_geom_set_material', {'geom_id': 'g', 'name': 'Aluminum'}))
        self.reply['value'] = [-1.0, -2.0, -3.0]
        low = vsp.GetGeomBBoxMin('g')
        self.assertEqual((low.x(), low.y(), low.z()), (-1.0, -2.0, -3.0))
        self.assertEqual(self.calls[-1], ('live_geom_bbox_min', {'geom_id': 'g', 'surf': 0, 'absolute': True}))
        vsp.GetGeomBBoxMax('g', 1, False)
        self.assertEqual(self.calls[-1], ('live_geom_bbox_max', {'geom_id': 'g', 'surf': 1, 'absolute': False}))
        with self.assertRaisesRegex(ValueError, 'draw type'):
            vsp.SetGeomDrawType('g', 'shade')
        with self.assertRaisesRegex(ValueError, 'Wire colour'):
            vsp.SetGeomWireColor('g', (0, 0, 256))
        with self.assertRaisesRegex(ValueError, 'Wire colour'):
            vsp.SetGeomWireColor('g', (0, 0))
        with self.assertRaisesRegex(ValueError, 'material name'):
            vsp.SetGeomMaterialName('g', None)

    def test_xsec_curve_forwarding(self):
        self.reply['value'] = 'alias'
        self.assertEqual(vsp.GetXSecAlias('x'), 'alias')
        self.assertEqual(self.calls[-1], ('live_xsec_alias', {'xsec_id': 'x'}))
        self.assertEqual(vsp.GetXSecCurveAlias('x'), 'alias')
        self.assertEqual(self.calls[-1], ('live_xsec_curve_alias', {'xsec_id': 'x'}))
        vsp.SetXSecAlias('x', 'a1')
        self.assertEqual(self.calls[-1], ('live_xsec_set_alias', {'xsec_id': 'x', 'alias': 'a1'}))
        vsp.SetXSecCurveAlias('x', 'c1')
        self.assertEqual(self.calls[-1], ('live_xsec_set_curve_alias', {'xsec_id': 'x', 'alias': 'c1'}))
        self.reply['value'] = 2
        self.assertEqual(vsp.GetXSecContinuity('x'), 2)
        self.assertEqual(self.calls[-1], ('live_xsec_continuity', {'xsec_id': 'x'}))
        vsp.SetXSecContinuity('x', 1)
        self.assertEqual(self.calls[-1], ('live_xsec_set_continuity', {'xsec_id': 'x', 'continuity': 1}))
        self.reply['value'] = [0.0, 1.0, 2.0, 3.0]
        self.assertEqual(vsp.GetXSecTanAngles('x', 0), [0.0, 1.0, 2.0, 3.0])
        self.assertEqual(self.calls[-1], ('live_xsec_tan_angles', {'xsec_id': 'x', 'side': 0}))
        vsp.SetXSecTanSlews('x', 1, 0.5, 0.6, 0.7, 0.8)
        self.assertEqual(self.calls[-1], ('live_xsec_set_tan_slews', {'xsec_id': 'x', 'side': 1, 'fields': [0.5, 0.6, 0.7, 0.8]}))
        with self.assertRaisesRegex(ValueError, 'continuity'):
            vsp.SetXSecContinuity('x', 1.5)
        with self.assertRaisesRegex(ValueError, 'side'):
            vsp.GetXSecTanStrengths('x', '0')
        with self.assertRaisesRegex(ValueError, 'finite'):
            vsp.SetXSecCurvatures('x', 0, 1.0, 2.0, 3.0, float('nan'))

    def test_section_and_subsurface_indices(self):
        self.reply['value'] = ['first', 'last']
        for get in (vsp.GetXSecSurf, vsp.GetXSec, vsp.GetSubSurf):
            self.assertEqual(get('id', 0), 'first')
            self.assertEqual(get('id', 1), 'last')
            for index in (-1, -2, 2):
                with self.assertRaises(IndexError):
                    get('id', index)
            with self.assertRaises(TypeError):
                get('id', 0.5)
        with self.assertRaises(IndexError):
            vsp.ChangeXSecShape('id', -1, 1)
        self.assertNotEqual(self.calls[-1][0], 'live_change_xsec_shape')

    def test_xsec_by_id_forwarding(self):
        self.reply['value'] = ['s1', 's2']
        self.assertEqual(vsp.GetXSecIDVec('surf'), ['s1', 's2'])
        self.assertEqual(self.calls[-1], ('live_xsec_ids', {'xsec_surf_id': 'surf'}))
        self.reply['value'] = 'new'
        self.assertEqual(vsp.InsertXSecByID('s1', vsp.XS_ELLIPSE), 'new')
        self.assertEqual(self.calls[-1], ('live_insert_xsec_by_id', {'xsec_id': 's1', 'shape': vsp.XS_ELLIPSE}))
        vsp.CutXSecByID('new')
        self.assertEqual(self.calls[-1], ('live_delete_xsec_by_id', {'xsec_id': 'new'}))

    def test_xsec_dimensions_and_native_parm_forwarding(self):
        for func, args, op, payload in (
            (vsp.GetXSecSurfIDVec, ('g',), 'live_xsec_surf_ids', {'geom_id': 'g'}),
            (vsp.GetXSecWidth, ('x',), 'live_xsec_width', {'xsec_id': 'x'}),
            (vsp.GetXSecHeight, ('x',), 'live_xsec_height', {'xsec_id': 'x'}),
            (vsp.GetXSecParm, ('x', 'Width'), 'live_xsec_parm', {'xsec_id': 'x', 'name': 'Width'}),
            (vsp.SetXSecWidth, ('x', 2), 'live_xsec_set_width', {'xsec_id': 'x', 'width': 2.0}),
            (vsp.SetXSecHeight, ('x', 3), 'live_xsec_set_height', {'xsec_id': 'x', 'height': 3.0}),
            (vsp.SetXSecWidthHeight, ('x', 2, 3), 'live_xsec_set_width_height', {'xsec_id': 'x', 'width': 2.0, 'height': 3.0}),
            (vsp.SetParmVal, ('p', 2), 'live_parm_set_by_id', {'parm_id': 'p', 'value': 2.0}),
            (vsp.SetParmVal, ('g', 'n', 'grp', 3), 'live_parm_set', {'geom_id': 'g', 'key': 'grp\x1fn', 'value': 3.0}),
        ):
            func(*args)
            self.assertEqual(self.calls[-1], (op, payload))
        with self.assertRaises(TypeError):
            vsp.SetParmVal('p')
        for func, args in ((vsp.SetXSecWidth, ('x', float('nan'))), (vsp.SetXSecWidthHeight, ('x', 1, float('inf')))):
            with self.assertRaises(vsp.OpenVSPError) as ctx:
                func(*args)
            self.assertEqual(ctx.exception.outcome, 'not_written')

    def test_xsec_clipboard_forwarding(self):
        for func, args, op, payload in (
            (vsp.CopyXSec, ('g', 2), 'live_copy_xsec', {'geom_id': 'g', 'index': 2}),
            (vsp.CopyXSecByID, ('x',), 'live_copy_xsec_by_id', {'xsec_id': 'x'}),
            (vsp.PasteXSec, ('g', 3), 'live_paste_xsec', {'geom_id': 'g', 'index': 3}),
            (vsp.PasteXSecByID, ('x',), 'live_paste_xsec_by_id', {'xsec_id': 'x'}),
        ):
            self.assertIsNone(func(*args))
            self.assertEqual(self.calls[-1], (op, payload))

    def test_rename(self):
        self.assertIsNone(vsp.SetGeomName('g', 'MainWing'))
        self.assertEqual(self.calls[-1], ('live_set_geom_name', {'geom_id': 'g', 'name': 'MainWing'}))
        with self.assertRaisesRegex(ValueError, 'geometry ID'):
            vsp.SetGeomName('', 'x')
        with self.assertRaisesRegex(ValueError, 'geometry name'):
            vsp.SetGeomName('g', '')
        with self.assertRaisesRegex(ValueError, '256'):
            vsp.SetGeomName('g', 'é' * 129)
        self.assertEqual(len(self.calls), 1)

    def test_query_validation(self):
        with self.assertRaisesRegex(ValueError, 'geometry name'):
            vsp.FindGeom('')
        with self.assertRaisesRegex(ValueError, 'index'):
            vsp.FindGeom('Wing', -1)
        with self.assertRaisesRegex(ValueError, 'index'):
            vsp.FindGeom('Wing', True)
        self.assertEqual(self.calls, [])


class PointSetBridgeTest(unittest.TestCase):
    """Airfoil point-set APIs: two vec3d lists in, a vec3d list out."""

    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]}
        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)
        vsp.request = request

    def test_set_airfoil_pnts_packs_both_lists(self):
        vsp.SetAirfoilPnts('x', [(0.0, 0.0, 0.0), (0.5, 0.05, 0.0)], [(0.0, -0.1, 0.0), (0.5, -0.05, 0.0)])
        payload = self.calls[-1][1]
        self.assertEqual(self.calls[-1][0], 'live_api_write')
        self.assertEqual(payload['fn'], 'SetAirfoilPnts')
        self.assertEqual(payload['shape'], 'svv')
        self.assertEqual(payload['args'][0], 'x')
        self.assertEqual(payload['args'][1], '0.0,0.0,0.0\n0.5,0.05,0.0')
        self.assertEqual(payload['args'][2], '0.0,-0.1,0.0\n0.5,-0.05,0.0')

    def test_airfoil_coordinates_pack_a_double_and_return_points(self):
        points = vsp.GetAirfoilCoordinates('g', 0.5)
        self.assertEqual(self.calls[-1][1]['shape'], 'Evd')
        self.assertEqual(self.calls[-1][1]['args'], ['g', 0.5])
        self.assertEqual(len(points), 2)
        self.assertEqual(vsp._Vec3d((1, 2, 3)).to_list(), [1, 2, 3])

    def test_hershey_bar_series_pack_scalars(self):
        vsp.GetHersheyBarLiftDist(11, 4.0, 100.0, 30.0, True)
        self.assertEqual(self.calls[-1][1]['shape'], 'idddb')
        self.assertEqual(self.calls[-1][1]['args'], [11, 4.0, 100.0, 30.0, True])

    def test_vkt_airfoil_points_pack_four_doubles(self):
        vsp.GetVKTAirfoilPnts(21, 4.0, 0.1, 0.05, 0.1)
        self.assertEqual(self.calls[-1][1]['shape'], 'idddd')
        self.assertEqual(self.calls[-1][1]['args'], [21, 4.0, 0.1, 0.05, 0.1])

    def test_xsec_readers_guard_the_file_argument(self):
        from unittest.mock import patch
        with patch('os.getcwd', return_value='/work'):
            vsp.ReadFileXSec('x', 'foil.dat')
            self.assertEqual(self.calls[-1][1]['args'], ['x', '/work/foil.dat'])
            with self.assertRaisesRegex(ValueError, 'inside /work'):
                vsp.ReadBORFileXSec('b', '../../etc/foil.dat')
        self.assertEqual(len(self.calls), 1)


class SetTransformBridgeTest(unittest.TestCase):
    """Whole-set transforms and routing points ride the generic bridge."""

    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': 1}
        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)
        vsp.request = request

    def test_translate_set_packs_a_vec3d(self):
        vsp.TranslateSet(0, (1.0, 2.0, 3.0))
        self.assertEqual(self.calls[-1][1], {'fn': 'TranslateSet', 'shape': 'iE',
                                             'args': [0, '1.0,2.0,3.0']})
        self.assertEqual(self.calls[-1][0], 'live_api_write')

    def test_rotate_and_scale_set_pack_scalars(self):
        vsp.RotateSet(0, 1.0, 2.0, 3.0)
        self.assertEqual(self.calls[-1][1]['shape'], 'iddd')
        self.assertEqual(self.calls[-1][1]['args'], [0, 1.0, 2.0, 3.0])
        vsp.ScaleSet(0, 2.0)
        self.assertEqual(self.calls[-1][1], {'fn': 'ScaleSet', 'shape': 'id', 'args': [0, 2.0]})

    def test_transform_set_packs_vec3d_four_scalars_and_a_flag(self):
        vsp.TransformSet(0, (0.0, 0.0, 0.5), 0.0, 0.0, 90.0, 1.5, True)
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'iEddddb')
        self.assertEqual(payload['args'], [0, '0.0,0.0,0.5', 0.0, 0.0, 90.0, 1.5, True])

    def test_routing_points_round_trip_ids_and_coordinates(self):
        self.reply = {'ok': True, 'value': 'pt1'}
        self.assertEqual(vsp.AddRoutingPt('r', 'g', 0), 'pt1')
        self.assertEqual(self.calls[-1][1]['shape'], 'ssiS')
        self.reply = {'ok': True, 'value': [1.0, 2.0, 3.0]}
        coord = vsp.GetRoutingPtCoord('r', 1, 0)
        self.assertEqual(self.calls[-1][1]['shape'], 'siiE')
        self.assertEqual((coord.x(), coord.y(), coord.z()), (1.0, 2.0, 3.0))
        self.reply = {'ok': True, 'value': -1}
        self.assertEqual(vsp.MoveRoutingPtByID('r', 'nope', 0), -1)
        self.assertEqual(self.calls[-1][1]['shape'], 'ssiI')


if __name__ == '__main__':
    unittest.main()
