"""Parameter discovery preserves the station address and driver state."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/python/python'))
sys.modules.setdefault('openvsp', types.ModuleType('openvsp'))
import vspkit
import vspkit_inspect


class Discovery(unittest.TestCase):
    def test_native_bulk_reads_are_fresh_and_truncation_falls_back(self):
        native = [{'id': 'p', 'name': 'Span', 'group': 'XSec',
                   'display_group': 'XSec_1', 'active': True, 'value': 3.}]
        with patch.object(vspkit.vsp, '_find_geom_parms', create=True,
                          side_effect=[native, [{**native[0], 'value': 4.}], None]) as bulk:
            self.assertEqual(vspkit.find_parms('wing', 'SPAN'), native)
            self.assertEqual(vspkit.find_parms('wing', 'span')[0]['value'], 4.)
            with patch.object(vspkit_inspect, '_api', return_value=lambda geom: []):
                self.assertEqual(vspkit.find_parms('wing'), [])
        self.assertEqual(bulk.call_args_list[0].args, ('wing', 'span'))

    def test_same_family_parameters_remain_distinguishable_by_station(self):
        api = {
            'GetGeomParmIDs': lambda geom: ['root', 'panel'],
            'GetParmName': lambda p: 'Span',
            'GetParmGroupName': lambda p: 'XSec',
            'GetParmDisplayGroupName': lambda p: 'XSec_0' if p == 'root' else 'XSec_1',
            'GetParmActiveFlag': lambda p: p == 'panel',
            'GetParmVal': lambda p: 1.,
        }
        with patch.object(vspkit_inspect, '_api', side_effect=api.__getitem__):
            rows = vspkit.find_parms('wing', 'span')
        self.assertEqual([r['display_group'] for r in rows], ['XSec_0', 'XSec_1'])
        self.assertEqual([r['active'] for r in rows], [False, True])
        self.assertEqual([r['group'] for r in rows], ['XSec', 'XSec'])


if __name__ == '__main__':
    unittest.main()
