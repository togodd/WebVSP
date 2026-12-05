"""Explicit operating-point envelope; momentum theory is a screening model."""
from __future__ import annotations

import math
from app.engineering.atmosphere import standard_atmosphere
from .rotor import ideal_hover_power

G = 9.80665


def envelope(a, single_point):
    conditions = a.operating_points or []
    if not conditions:
        conditions = [dict(name='design', altitude_m=a.altitude_m, weight_fraction=1.)]
    reports = []
    # A common *initial-weight* W/S grid makes envelope comparisons meaningful.
    limits = []
    for point in conditions:
        point = point.model_dump(exclude_none=True) if hasattr(point, 'model_dump') else point
        rho = standard_atmosphere(point['altitude_m'])['density_kg_m3']
        limits.append(.5*rho*a.stall_speed_mps**2*a.cl_max/point['weight_fraction'])
    grid = a.wing_loadings_n_m2 or [min(limits)*f for f in (.25,.4,.55,.7,.85,1)]
    for point in conditions:
        point = point.model_dump(exclude_none=True) if hasattr(point, 'model_dump') else point
        fraction = point['weight_fraction']
        overrides = {key:value for key,value in point.items() if key in type(a).model_fields and key not in {'mass_kg'}}
        overrides.update(operating_points=None, rotor=None, wing_loadings_n_m2=[ws*fraction for ws in grid],
                         mass_kg=a.mass_kg*fraction if a.mass_kg else None)
        local = a.model_copy(update=overrides)
        rho = standard_atmosphere(point['altitude_m'])['density_kg_m3']
        report = single_point(local, rho)
        reports.append({'name':point['name'], 'weight_fraction':fraction,'altitude_m':point['altitude_m'],**report})
    rotor = None
    if a.rotor is not None:
        if a.mass_kg is None:
            raise ValueError('Rotor/OEI screening requires explicit initial mass_kg')
        r = a.rotor
        rho = standard_atmosphere(r.altitude_m)['density_kg_m3']
        weight = a.mass_kg * G * r.weight_fraction
        area = r.disk_area_m2
        nominal = ideal_hover_power(weight, rho, area) / r.figure_of_merit
        active_area = area * (r.rotor_count-1)/r.rotor_count
        oei = ideal_hover_power(weight, rho, active_area) / r.figure_of_merit
        available_oei = r.available_shaft_power_w * (r.rotor_count-1)/r.rotor_count * r.oei_power_factor
        transitions = []
        for point in r.transition_points:
            q = .5*rho*point.speed_mps**2
            wing_lift = weight*point.wing_lift_fraction
            cl = wing_lift/(q*r.wing_area_m2)
            drag = q*r.wing_area_m2*(a.cd0+cl**2/(math.pi*a.oswald_efficiency*a.aspect_ratio))
            rotor_power = ideal_hover_power(weight - wing_lift, rho, area) / r.figure_of_merit
            power = rotor_power+drag*point.speed_mps/a.propeller_efficiency
            transitions.append({'speed_mps':point.speed_mps,'wing_cl':cl,'shaft_power_w':power,
                                'screening_feasible':cl<=a.cl_max and power<=r.available_shaft_power_w})
        rotor = {'density_kg_m3':rho,'disk_loading_n_m2':weight/area,'hover_shaft_power_w':nominal,
                 'hover_power_margin_w':r.available_shaft_power_w-nominal,
                 'oei_shaft_power_w':oei,'oei_available_shaft_power_w':available_oei,
                 'oei_power_margin_w':available_oei-oei,'transition_points':transitions,
                 'screening_feasible':r.available_shaft_power_w>=nominal and available_oei>=oei and all(p['screening_feasible'] for p in transitions),
                 'source':r.source,'limitations':['Uniform independent disks; no interference, rotor inflow dynamics, controllability, failure allocation or certification validation. OEI assumes identical rotors and independent equal power shares. Transition lift split is supplied, not predicted.']}
    rows = []
    for i, ws in enumerate(grid):
        demands = {report['name']:report['points'][i]['required_thrust_weight']*report['weight_fraction'] for report in reports}
        power = {report['name']:report['points'][i]['required_shaft_power_weight_w_n']*report['weight_fraction'] for report in reports if report['points'][i]['required_shaft_power_weight_w_n'] is not None}
        rows.append({'initial_wing_loading_n_m2':ws,'thrust_weight_by_condition':demands,
                     'shaft_power_weight_w_n_by_condition':power,'required_thrust_weight':max(demands.values()),
                     'screening_feasible':all(report['points'][i]['screening_feasible'] for report in reports) and (rotor is None or rotor['screening_feasible'])})
    return {'method':'explicit_multi_condition_envelope_v1','operating_points':reports,'points':rows,'rotor':rotor,
            'stall_initial_wing_loading_max_n_m2':min(limits),
            'limitations':['SI point-mass screening only. Propulsion capability must be provided at each operating condition. No implicit altitude lapse or empirical aircraft-class factors.'],
            'inputs':a.model_dump(exclude_none=True)}
