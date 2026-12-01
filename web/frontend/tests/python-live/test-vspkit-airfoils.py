"""Host tests for the deterministic airfoil-file parser in vspkit."""

import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/python/python'))
sys.modules.setdefault('openvsp', types.ModuleType('openvsp'))
import vspkit  # noqa: E402


SELIG = """1.0 0.0
0.75 0.03
0.5 0.06
0.25 0.04
0.0 0.0
0.25 -0.02
0.5 -0.06
0.75 -0.03
1.0 0.0
"""


class AirfoilFileTest(unittest.TestCase):
    def parse(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'profile.dat'
            path.write_text(text, encoding='utf-8')
            return vspkit._airfoil_sides_from_file(path)

    def assert_contour(self, upper, lower, count=5):
        self.assertEqual(upper[0], [0.0, 0.0, 0.0])
        self.assertEqual(upper[-1], [1.0, 0.0, 0.0])
        self.assertEqual(lower[0], [0.0, 0.0, 0.0])
        self.assertEqual(lower[-1], [1.0, 0.0, 0.0])
        self.assertEqual(len(upper), count)
        self.assertEqual(len(lower), count)

    def test_zero_header_selig_preserves_first_trailing_edge_point(self):
        self.assert_contour(*self.parse(SELIG))

    def test_one_header_selig(self):
        self.assert_contour(*self.parse('NACA 0012\n' + SELIG))

    def test_multiline_comment_header_and_separators(self):
        text = (
            'Analytic concept profile\n'
            'not external test data\n'
            'TE upper is the first coordinate\n'
            + '\n'.join(line.replace(' ', '\t', 1).replace(' ', ',', 1) for line in SELIG.splitlines())
            + '\n'
        )
        self.assert_contour(*self.parse(text))

    def test_declared_point_count_with_symmetry_flag(self):
        self.assert_contour(*self.parse(f'{len(SELIG.splitlines())} 1.0\n' + SELIG))

    def test_lednicer_counts_after_text_headers(self):
        text = """Generated concept section
Coordinates are normalized
3 3
1.0 0.0
0.5 0.06
0.0 0.0

0.0 0.0
0.5 -0.06
1.0 0.0
"""
        self.assert_contour(*self.parse(text), count=3)

    def test_rejects_non_monotone_or_open_contours(self):
        invalid = """profile
1.0 0.0
0.7 0.03
0.8 0.04
0.6 0.06
0.0 0.0
0.5 -0.06
0.8 -0.03
1.0 0.0
"""
        with self.assertRaisesRegex(ValueError, 'x coordinates must increase'):
            self.parse(invalid)
        opened = SELIG.replace('1.0 0.0\n', '1.0 0.01\n', 1)
        with self.assertRaisesRegex(ValueError, 'trailing edges'):
            self.parse(opened)


if __name__ == '__main__':
    unittest.main()
