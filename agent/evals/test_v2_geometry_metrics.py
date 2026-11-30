import copy
import unittest

from v2_geometry_metrics import geometry_checks


def geom(kind, instances=1, **parameters):
    return {'type': kind, 'instance_count': instances,
            'parameters': [{'name': key, 'value': value} for key, value in parameters.items()]}


class GeometryOracleTests(unittest.TestCase):
    def test_evtol_counts_native_symmetry_copies_and_checks_diameters(self):
        case = {'id': 'C11', 'output_paths': ['/work/e.vsp3']}
        geoms = [geom('Wing', TotalArea=5, TotalSpan=6), geom('Prop', 2, Diameter=1.8),
                 geom('Prop', 2, Diameter=1.8), geom('Prop', Diameter=1.2)]
        native = {'/work/e.vsp3': {'geometries': geoms}}
        self.assertEqual(geometry_checks(case, native), [])
        geoms[-1]['parameters'][0]['value'] = 1.8
        self.assertEqual(len(geometry_checks(case, native)), 2)

    def test_evtol_accepts_the_saved_native_propeller_type_name(self):
        case = {'id': 'C11', 'output_paths': ['/work/e.vsp3']}
        geoms = [geom('Wing', TotalArea=5, TotalSpan=6),
                 geom('Propeller', Diameter=1.8), geom('Propeller', Diameter=1.8),
                 geom('Propeller', Diameter=1.8), geom('Propeller', Diameter=1.8),
                 geom('Propeller', Diameter=1.2)]
        native = {'/work/e.vsp3': {'geometries': geoms}}
        self.assertEqual(geometry_checks(case, native), [])

    def test_canard_forward_location_fin_area_and_two_physical_booms(self):
        case = {'id': 'C9', 'output_paths': ['/work/c.vsp3']}
        geoms = [geom('Wing', TotalArea=2, TotalSpan=4, X_Rel_Location=2),
                 geom('Wing', TotalArea=.35, X_Rel_Location=0), geom('Wing', TotalArea=.2),
                 geom('Fuselage', 2, Length=1.8)]
        native = {'/work/c.vsp3': {'geometries': geoms}}
        self.assertEqual(geometry_checks(case, native), [])
        bad = copy.deepcopy(native)
        bad['/work/c.vsp3']['geometries'][-1]['instance_count'] = 1
        self.assertIn('independent_boom_count_or_length_mismatch', geometry_checks(case, bad))

    def test_supersonic_native_thickness_and_diameter_are_required(self):
        case = {'id': 'C10', 'output_paths': ['/work/s.vsp3']}
        wing = geom('Wing', TotalArea=3, TotalSpan=3); wing['airfoils'] = [{'ThickChord': .04}]
        fuselage = geom('Fuselage', Length=8); fuselage['xsecs'] = [{'Width': 0, 'Height': 0}, {'Width': .6, 'Height': .6}]
        native = {'/work/s.vsp3': {'geometries': [wing, fuselage]}}
        self.assertEqual(geometry_checks(case, native), [])
        fuselage.pop('xsecs')
        self.assertIn('independent_supersonic_diameter_mismatch', geometry_checks(case, native))


if __name__ == '__main__': unittest.main()
