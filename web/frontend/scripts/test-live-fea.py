"""Host tests for the FEStruct mesh bridge and the overloaded ComputeFeaMesh."""
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/dualWasmProbe/python'))
sys.modules['sync_bridge'] = types.SimpleNamespace(request=lambda *args: None)
import openvsp_live as vsp  # noqa: E402


class FeaBridgeTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = {'ok': True, 'value': None}

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps(self.reply)

        vsp.request = request

    def test_mesh_settings_pack_scalars(self):
        vsp.SetFeaMeshVal('g', 0, 3, 0.75)
        self.assertEqual(self.calls[-1], ('live_api_write', {
            'fn': 'SetFeaMeshVal', 'shape': 'siid', 'args': ['g', 0, 3, 0.75]}))
        vsp.SetFeaMeshValByID('s', 3, 0.5)
        self.assertEqual(self.calls[-1][1], {'fn': 'SetFeaMeshValByID', 'shape': 'sid',
                                             'args': ['s', 3, 0.5]})

    def test_mesh_settings_read_back_as_doubles(self):
        self.reply = {'ok': True, 'value': 0.75}
        self.assertEqual(vsp.GetFeaMeshVal('g', 0, 3), 0.75)
        self.assertEqual(self.calls[-1][0], 'live_api')
        self.assertEqual(self.calls[-1][1]['shape'], 'siiD')
        self.assertEqual(vsp.GetFeaMeshValByID('s', 3), 0.75)
        self.assertEqual(self.calls[-1][1]['shape'], 'siD')

    def test_export_file_name_resolves_inside_the_workspace(self):
        with patch('os.getcwd', return_value='/work'):
            vsp.SetFeaMeshFileName('g', 0, 1, 'fea/mesh.nas')
            self.assertEqual(self.calls[-1][1]['args'], ['g', 0, 1, '/work/fea/mesh.nas'])
            with self.assertRaisesRegex(ValueError, 'inside /work'):
                vsp.SetFeaMeshFileName('g', 0, 1, '../escape.nas')

    def test_assembly_connection_packs_strings_and_indices(self):
        self.reply = {'ok': True, 'value': 'conn'}
        self.assertEqual(vsp.AddFeaAssemblyConnection('a', 'f1', 's1', 0, 'f2', 's2', 1), 'conn')
        payload = self.calls[-1][1]
        self.assertEqual(payload['shape'], 'sssissiS')
        self.assertEqual(payload['args'], ['a', 'f1', 's1', 0, 'f2', 's2', 1])

    def test_part_ordering_and_spar_names_pack(self):
        vsp.ReorderFeaPart('g', 0, 'part', 1)
        self.assertEqual(self.calls[-1][1]['shape'], 'sisi')
        self.assertEqual(self.calls[-1][1]['args'], ['g', 0, 'part', 1])
        vsp.SetFeaPolySparPtNameByID('a', 'b', 'c')
        self.assertEqual(self.calls[-1][1], {'fn': 'SetFeaPolySparPtNameByID', 'shape': 'sss',
                                             'args': ['a', 'b', 'c']})


class ComputeFeaMeshOverloadTest(unittest.TestCase):
    """The two native overloads share one name, so the facade picks by arity."""

    def setUp(self):
        self.calls = []

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps({'ok': True, 'value': None})

        vsp.request = request

    def test_geometry_form_sends_the_structure_index(self):
        vsp.ComputeFeaMesh('geom', 1, 2)
        self.assertEqual(self.calls[-1], ('live_fea_mesh', {'id': 'geom', 'index': 1, 'file_type': 2}))

    def test_id_form_sends_only_the_file_type(self):
        vsp.ComputeFeaMesh('struct', 2)
        self.assertEqual(self.calls[-1], ('live_fea_mesh_by_id', {'id': 'struct', 'file_type': 2}))

    def test_both_forms_are_writes(self):
        vsp.ComputeFeaMesh('geom', 0, 1)
        vsp.ComputeFeaMesh('struct', 1)
        self.assertEqual([op for op, _ in self.calls], ['live_fea_mesh', 'live_fea_mesh_by_id'])

    def test_bad_arguments_are_rejected_before_dispatch(self):
        for args in ((), ('geom',), ('geom', 0.5, 1), ('geom', 0, 1.5), (7, 1)):
            with self.subTest(args=args), self.assertRaises(TypeError):
                vsp.ComputeFeaMesh(*args)
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
