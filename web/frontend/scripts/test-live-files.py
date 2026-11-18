"""Host tests for the Python file API's path rules and argument validation."""
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/dualWasmProbe/python'))
sys.modules['sync_bridge'] = types.SimpleNamespace(request=lambda *args: None)
import openvsp_live as vsp  # noqa: E402
import webvsp_files  # noqa: E402


class FileApiTest(unittest.TestCase):
    def setUp(self):
        cwd = patch('os.getcwd', return_value='/work')
        self.cwd = cwd.start()
        self.addCleanup(cwd.stop)
        self.calls = []
        self.values = {}
        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps({'ok': True, 'value': self.values.get(op)})
        request_patch = patch.object(vsp, 'request', request)
        request_patch.start()
        self.addCleanup(request_patch.stop)

    def test_relative_paths_resolve_in_workspace(self):
        vsp.ReadVSPFile('models/a.vsp3')
        self.assertEqual(self.calls[-1], ('read_file', {'path': '/work/models/a.vsp3'}))
        vsp.WriteVSPFile('out.vsp3')
        self.assertEqual(self.calls[-1], ('write_file', {'path': '/work/out.vsp3'}))
        vsp.SetVSP3FileName('renamed.vsp3')
        self.assertEqual(self.calls[-1], ('set_vsp_file_name', {'path': '/work/renamed.vsp3'}))

    def test_paths_use_the_python_current_directory(self):
        self.cwd.return_value = '/work/projects/demo'
        vsp.ReadVSPFile(Path('models/a.vsp3'))
        self.assertEqual(self.calls[-1][1]['path'], '/work/projects/demo/models/a.vsp3')
        vsp.WriteVSPFile('/work/out.vsp3')
        self.assertEqual(self.calls[-1][1]['path'], '/work/out.vsp3')

    def test_relative_paths_outside_the_workspace_are_rejected(self):
        self.cwd.return_value = '/tmp'
        with self.assertRaisesRegex(ValueError, 'inside /work'):
            vsp.ReadVSPFile('a.vsp3')
        self.assertEqual(self.calls, [])

    def test_workspace_escape_is_rejected(self):
        for bad in ('../x.vsp3', 'a/../../x.vsp3', '/work/../x.vsp3', '/tmp/x.vsp3', '/work-other/x.vsp3', '/work'):
            with self.subTest(path=bad), self.assertRaisesRegex(ValueError, 'inside /work'):
                vsp.ReadVSPFile(bad)
        self.assertEqual(self.calls, [])

    def test_write_set_and_export_options(self):
        with self.assertRaisesRegex(ValueError, 'SET_ALL'):
            vsp.WriteVSPFile('x.vsp3', set=1)
        vsp.ExportFile('x.stl', vsp.SET_ALL, vsp.EXPORT_STL)
        self.assertEqual(self.calls[-1], ('export_file', {'path': '/work/x.stl', 'file_type': 2, 'set': 0}))
        with self.assertRaisesRegex(ValueError, 'default ExportFile'):
            vsp.ExportFile('x.stl', vsp.SET_ALL, vsp.EXPORT_STL, subs_flag=0)

    def test_import_and_clear(self):
        vsp.ImportFile('x.stl', vsp.IMPORT_STL)
        self.assertEqual(self.calls[-1], ('import_file', {'path': '/work/x.stl', 'file_type': 0}))
        with self.assertRaisesRegex(ValueError, 'parent'):
            vsp.ImportFile('x.stl', vsp.IMPORT_STL, parent='g')
        vsp.ClearVSPModel()
        self.assertEqual(self.calls[-1][0], 'clear_model')

    def test_constants_match_native_order(self):
        self.assertEqual((vsp.EXPORT_STL, vsp.EXPORT_STEP, vsp.EXPORT_OBJ), (2, 12, 20))
        self.assertEqual((vsp.IMPORT_STL, vsp.IMPORT_PTS, vsp.IMPORT_P3D_WIRE), (0, 4, 8))
        self.assertEqual(vsp.SET_NONE, -1)


class BridgedFileApiTest(unittest.TestCase):
    """The signature-driven bridge resolves every file argument inside /work."""

    def setUp(self):
        cwd = patch('os.getcwd', return_value='/work')
        self.cwd = cwd.start()
        self.addCleanup(cwd.stop)
        self.calls = []

        def request(op, raw):
            self.calls.append((op, json.loads(raw)))
            return json.dumps({'ok': True, 'value': None})

        request_patch = patch.object(vsp, 'request', request)
        request_patch.start()
        self.addCleanup(request_patch.stop)

    def test_bridged_writer_resolves_a_relative_path(self):
        vsp.WriteResultsCSVFile('rid', 'reports/out.csv')
        op, payload = self.calls[-1]
        self.assertEqual(op, 'live_api_write')
        self.assertEqual(payload['fn'], 'WriteResultsCSVFile')
        self.assertEqual(payload['args'], ['rid', '/work/reports/out.csv'])

    def test_bridged_reader_accepts_an_absolute_workspace_path(self):
        vsp.LoadFitModelFile('/work/fit/targets.fit')
        self.assertEqual(self.calls[-1][1]['args'], ['/work/fit/targets.fit'])

    def test_bridged_file_arguments_use_the_python_current_directory(self):
        self.cwd.return_value = '/work/project'
        vsp.WriteDESFile('out.xddm')
        self.assertEqual(self.calls[-1][1]['args'], ['/work/project/out.xddm'])

    def test_bridged_calls_reject_paths_outside_the_workspace(self):
        cases = [
            ('WriteDESFile', ('../x.xddm',)),
            ('WriteXDDMFile', ('/tmp/x.xddm',)),
            ('ReadApplyDESFile', ('/home/web_user/x.des',)),
            ('InsertVSPFile', ('../../etc/x.vsp3', 'parent')),
            ('SetFeaAssemblyFileName', ('assembly', 0, '/work-other/x.dat')),
            ('WriteAtmosphereCSVFile', ('/tmp/x.csv', 0)),
        ]
        for name, args in cases:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'inside /work'):
                getattr(vsp, name)(*args)
        self.assertEqual(self.calls, [])

    def test_model_relative_paths_are_stored_as_given(self):
        # Stored on the model and resolved against the .vsp3 later, not opened now.
        vsp.SetBackground3DRelativePath('bg', 'images/sky.png')
        self.assertEqual(self.calls[-1][1]['args'], ['bg', 'images/sky.png'])

    def test_every_bridged_file_argument_is_declared(self):
        from live_api_table import FILE_ARGUMENTS, FUNCTIONS, SHAPES
        for name, positions in FILE_ARGUMENTS.items():
            self.assertIn(name, FUNCTIONS)
            types, _ = SHAPES[FUNCTIONS[name]]
            for index in positions:
                self.assertLess(index, len(types))
                self.assertEqual(types[index], 'string', f'{name} argument {index}')
        # Writers and readers audited when the guard landed stay guarded.
        for name in ('WriteDESFile', 'WriteXDDMFile', 'ReadApplyDESFile', 'WriteResultsCSVFile',
                     'WriteWingFFCSVFile', 'WriteBodyFFCSVFile', 'ReadFileAirfoil', 'ReadBORFileAirfoil',
                     'LoadFitModelFile', 'SaveFitModelFile', 'InsertVSPFile'):
            self.assertIn(name, FILE_ARGUMENTS)


class FacadeAuditTest(unittest.TestCase):
    """Hand-written file APIs must resolve their paths too, not just the bridged ones."""

    def test_hand_written_file_apis_resolve_their_paths(self):
        import ast
        from live_api_table import FILE_ARGUMENTS
        source = Path(__file__).resolve().parents[1] / 'src/dualWasmProbe/python/openvsp_live.py'
        src = source.read_text()
        unguarded = []
        for node in ast.parse(src).body:
            if not isinstance(node, ast.FunctionDef):
                continue
            names = [a.arg for a in node.args.args]
            if not [n for n in names if n in ('file_name', 'fname', 'filename')]:
                continue
            if node.name == '_resolve_path':
                continue
            body = ast.get_source_segment(src, node) or ''
            if '_resolve_path(' not in body:
                unguarded.append(node.name)
        self.assertEqual(unguarded, [], 'file APIs without a /work path guard')
        self.assertTrue(FILE_ARGUMENTS, 'the generated bridge declares no file arguments')


class RetiredPickerTest(unittest.IsolatedAsyncioTestCase):
    async def test_open_directs_users_to_workspace_import(self):
        with self.assertRaisesRegex(RuntimeError, 'Use Import in the Workspace panel'):
            await webvsp_files.open_into_engine()

    async def test_save_directs_users_to_workspace_download(self):
        with self.assertRaisesRegex(RuntimeError, 'use Download in the Workspace panel'):
            await webvsp_files.save_from_engine('/work/model.vsp3')


if __name__ == '__main__':
    unittest.main()
