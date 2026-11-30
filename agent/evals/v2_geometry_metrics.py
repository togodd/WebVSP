"""Independent saved-model checks for the cross-configuration benchmark cases."""
from __future__ import annotations

import math


def parameter(geometry, name):
    return next((p.get('value') for p in geometry.get('parameters', []) if p.get('name') == name), None)


def near(value, target, tolerance=.02):
    return type(value) in (int, float) and math.isfinite(value) and abs(value-target) <= tolerance*max(abs(target), 1e-9)


def geometry_checks(case, native):
    cid = case['id']
    if cid not in {'C9', 'C10', 'C11', 'C12'}:
        return []
    saved = native.get(case['output_paths'][0], {})
    geoms = saved.get('geometries', [])
    wings = [g for g in geoms if str(g.get('type')).lower() == 'wing']
    main = max(wings, key=lambda g: parameter(g, 'TotalArea') or 0) if wings else {}
    issues = []
    def expect(condition, reason):
        if not condition: issues.append(reason)
    area, span = {'C9': (2, 4), 'C10': (3, 3), 'C11': (5, 6), 'C12': (2.2, 4)}[cid]
    expect(near(parameter(main, 'TotalArea'), area) and near(parameter(main, 'TotalSpan'), span), 'independent_main_planform_mismatch')
    if cid == 'C9':
        canards = [g for g in wings if g is not main and near(parameter(g, 'TotalArea'), .35)]
        expect(len(canards) == 1, 'independent_canard_area_mismatch')
        fins = [g for g in wings if g is not main and g not in canards]
        expect(near(sum(parameter(g, 'TotalArea') or 0 for g in fins), .2), 'independent_total_fin_area_mismatch')
        booms = [g for g in geoms if str(g.get('type')).lower() in {'fuselage', 'pod'} and near(parameter(g, 'Length'), 1.8)]
        expect(sum(g.get('instance_count') or 1 for g in booms) == 2, 'independent_boom_count_or_length_mismatch')
        if canards:
            x, xmain = parameter(canards[0], 'X_Rel_Location'), parameter(main, 'X_Rel_Location')
            # Compare direct coordinates only under the same parent frame.
            if canards[0].get('parent') == main.get('parent'):
                expect(x is not None and xmain is not None and x < xmain, 'independent_canard_not_forward')
    elif cid == 'C10':
        fuselages = [g for g in geoms if str(g.get('type')).lower() == 'fuselage']
        expect(len(fuselages) == 1 and near(parameter(fuselages[0], 'Length'), 8), 'independent_supersonic_fuselage_length_mismatch')
        if fuselages:
            sections = fuselages[0].get('xsecs', [])
            expect(near(max((s.get('Width', 0) for s in sections), default=0), .6)
                   and near(max((s.get('Height', 0) for s in sections), default=0), .6), 'independent_supersonic_diameter_mismatch')
        expect(bool(main.get('airfoils')) and all(near(p.get('ThickChord'), .04) for p in main['airfoils']), 'independent_supersonic_thickness_mismatch')
    elif cid == 'C11':
        props = [g for g in geoms if str(g.get('type')).lower() in {'prop', 'propeller'}]
        expect(sum(g.get('instance_count') or 1 for g in props if near(parameter(g, 'Diameter'), 1.8)) == 4, 'independent_lift_rotor_count_or_diameter_mismatch')
        expect(sum(g.get('instance_count') or 1 for g in props if near(parameter(g, 'Diameter'), 1.2)) == 1, 'independent_cruise_prop_count_or_diameter_mismatch')
    return issues
