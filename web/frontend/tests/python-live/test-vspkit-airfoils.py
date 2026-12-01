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
        for point, x in ((upper[0], 0.0), (upper[-1], 1.0),
                         (lower[0], 0.0), (lower[-1], 1.0)):
            self.assertAlmostEqual(point[0], x)
            self.assertAlmostEqual(point[1], 0.0, delta=1e-3)
        self.assertEqual(len(upper), count)
        self.assertEqual(len(lower), count)

    def test_zero_header_selig_preserves_first_trailing_edge_point(self):
        self.assert_contour(*self.parse(SELIG))

    def test_generated_naca4_contour_is_closed_and_native_ready(self):
        generated = vspkit.naca4_coordinates('2412', 41)
        self.assertEqual(generated['contour'][0], (1.0, 0.0))
        self.assertEqual(generated['contour'][-1], (1.0, 0.0))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'generated.dat'
            receipt = vspkit.write_naca4_dat(path, '2412', 41)
            self.assertTrue(receipt['closed'])
            self.assertEqual(receipt['upper_count'], 41)
            self.assertEqual(receipt['lower_count'], 41)
            upper, lower = vspkit._airfoil_sides_from_file(path)
            self.assertEqual(len(upper), 41)
            self.assertEqual(len(lower), 41)

    def test_two_station_readback_keeps_both_physical_sections(self):
        self.assertEqual(vspkit._airfoil_station_indices(0, 2), [0, 1])
        self.assertEqual(vspkit._airfoil_station_indices(1, 2), [0, 1])
        self.assertEqual(vspkit._airfoil_station_indices(1, 3), [1])
        self.assertEqual(vspkit._airfoil_station_indices('root', 3), [0])
        self.assertEqual(vspkit._airfoil_station_indices('tip', 3), [2])
        self.assertEqual(vspkit._selected_airfoil_stations([1, 2, 3], 2), [0, 1])
        self.assertEqual(vspkit._selected_airfoil_stations([2], 2), [1])

    def test_coordinate_container_supports_sequence_and_named_sides(self):
        coordinates = vspkit.AirfoilCoordinates(
            [[0, 0, 0], [1, 0, 0]],
            [[0, 0, 0], [1, 0, 0]],
        )
        self.assertEqual(coordinates[0], [0, 0, 0])
        self.assertEqual(coordinates['upper'][-1], [1, 0, 0])
        self.assertEqual(list(coordinates.keys()), ['upper', 'lower'])

    def test_exact_closure_check_allows_only_roundoff_scale_gaps(self):
        near_closed = 'NACA0012 near-closed\n' + SELIG.replace(
            '\n1.0 0.0\n', '\n0.9995 0.0002\n'
        )
        upper, lower = self.parse(near_closed)
        self.assertEqual(upper[-1][0], 1.0)
        self.assertEqual(lower[-1][0], 1.0)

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

    def test_three_column_surface_coordinates(self):
        text = 'NACA0012 xyz text\n' + ''.join(
            f'{line} 0.0\n' for line in SELIG.splitlines()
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

    def test_standard_uiuc_lednicer_le_to_te_blocks(self):
        text = """NACA 0012 Lednicer
3. 3.

0.0 0.0
0.5 0.06
1.0 0.0

0.0 0.0
0.5 -0.06
1.0 0.0
"""
        upper, lower = self.parse(text)
        self.assert_contour(upper, lower, count=3)
        self.assertGreater(upper[1][1], 0.0)
        self.assertLess(lower[1][1], 0.0)

    def test_selig_with_consecutive_duplicate_endpoints(self):
        # Reproduces the common TE-prepend mistake: [(1,0), (1,0), ..., (0,0), (0,0), ..., (1,0)]
        duplicated = 'NACA0012\n1.0 0.0\n' + SELIG.replace('0.0 0.0\n', '0.0 0.0\n0.0 0.0\n', 1) + '1.0 0.0\n'
        self.assert_contour(*self.parse(duplicated))

    def test_le_first_closed_loop_with_and_without_closing_le(self):
        le_loop_open_end = """NACA0012 LE-first closed loop
0.0 0.0
0.25 0.04
0.5 0.06
0.75 0.03
1.0 0.0
0.75 -0.03
0.5 -0.06
0.25 -0.02
"""
        upper, lower = self.parse(le_loop_open_end)
        self.assert_contour(upper, lower, count=5)
        self.assertGreater(upper[2][1], 0.0)
        self.assertLess(lower[2][1], 0.0)
        # Also when the closing (0.0, 0.0) point is explicitly repeated at the end
        upper2, lower2 = self.parse(le_loop_open_end + '0.0 0.0\n')
        self.assert_contour(upper2, lower2, count=5)

    def test_headerless_two_block_le_to_te(self):
        two_block = """NACA0012 two blocks
0.0 0.0
0.5 0.06
1.0 0.0
0.0 0.0
0.5 -0.06
1.0 0.0
"""
        upper, lower = self.parse(two_block)
        self.assert_contour(upper, lower, count=3)
        self.assertGreater(upper[1][1], 0.0)
        self.assertLess(lower[1][1], 0.0)

    def test_headerless_two_block_te_to_le(self):
        two_block = """NACA0012 two TE-to-LE blocks
1.0 0.0
0.5 0.06
0.0 0.0
1.0 0.0
0.5 -0.06
0.0 0.0
"""
        upper, lower = self.parse(two_block)
        self.assert_contour(upper, lower, count=3)
        self.assertGreater(upper[1][1], 0.0)
        self.assertLess(lower[1][1], 0.0)

    def test_unordered_paired_surfaces_are_reconstructed_by_chord_station(self):
        malformed = """NACA0012 paired coordinates in inconsistent block order
1.0 0.0
0.5 0.06
0.0 0.0
0.9995 -0.0002
0.5 -0.06
0.0005 -0.0002
"""
        upper, lower = self.parse(malformed)
        self.assert_contour(upper, lower, count=3)
        self.assertGreater(upper[1][1], 0.0)
        self.assertLess(lower[1][1], 0.0)

    def test_symmetric_formatted_trailing_edge_residual_is_closed(self):
        malformed = """NACA0012 formatted trailing edge
1.000000 0.001260
0.500000 0.060000
0.000000 0.000000
0.500000 -0.060000
0.999315 -0.001356
1.000000 0.001260
"""
        upper, lower = self.parse(malformed)
        self.assert_contour(upper, lower, count=3)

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
        with self.assertRaisesRegex(ValueError, r'x coordinates must increase.*index'):
            self.parse(invalid)
        opened = SELIG.replace('1.0 0.0\n', '1.0 0.01\n', 1)
        with self.assertRaisesRegex(ValueError, r'trailing edges.*gap='):
            self.parse(opened)


if __name__ == '__main__':
    unittest.main()
