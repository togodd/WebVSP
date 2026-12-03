import shutil
import tempfile
import unittest
from pathlib import Path

from evaluation_source import freeze_source, source_digest


class SourceFreezeTests(unittest.TestCase):
    def test_whole_matrix_keeps_identical_sources_after_working_tree_changes(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            for name in ('agent/backend/app', 'agent/skills', 'agent/packs'):
                (root / name).mkdir(parents=True)
                (root / name / 'fixture.txt').write_text('before')
            (root / '.eval-revision').write_text('test-revision')
            frozen = freeze_source(root)
            try:
                before = source_digest(frozen)
                self.assertEqual(source_digest(root), before)
                (root / 'agent/backend/app/fixture.txt').write_text('after')
                self.assertEqual(source_digest(frozen), before)
                self.assertNotEqual(source_digest(root), before)
                (frozen / 'agent/backend/app/__pycache__').mkdir()
                (frozen / 'agent/backend/app/__pycache__/ignored.pyc').write_bytes(b'bytecode')
                self.assertEqual(source_digest(frozen), before)
            finally:
                shutil.rmtree(frozen)


if __name__ == '__main__': unittest.main()
