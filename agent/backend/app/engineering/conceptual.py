"""First-order fixed-wing screening math in SI, with no aircraft-class mass priors."""
from __future__ import annotations

import math

G = 9.80665


def constraints(a, rho: float) -> dict:
    if a.operating_points or a.rotor:
        from app.engineering.constraint_envelope import envelope
        return envelope(a, constraints)
    k = 1 / (math.pi * a.oswald_efficiency * a.aspect_ratio)
    stall_ws = .5 * rho * a.stall_speed_mps ** 2 * a.cl_max
    grid = a.wing_loadings_n_m2 or [stall_ws * f for f in (.25,.4,.55,.7,.85,1)]
    conditions = [('cruise',a.cruise_speed_mps,1.,0.)]
    if a.climb_rate_mps is not None:
        conditions.append(('climb',a.climb_speed_mps or a.cruise_speed_mps,1.,a.climb_rate_mps))
    if a.turn_load_factor is not None:
        conditions.append(('level_turn',a.turn_speed_mps or a.cruise_speed_mps,a.turn_load_factor,0.))
    rows=[]
    for ws in grid:
        needs={}; cls={}; flight_ok=True
        for name,v,n,roc in conditions:
            q=.5*rho*v*v
            cl=n*ws/q; cls[name]=cl
            if cl>a.cl_max:flight_ok=False
            needs[name]=q*a.cd0/ws+k*n*n*ws/q+roc/v
        speeds={name:v for name,v,_,_ in conditions}
        if a.takeoff_distance_m is not None:
            # Constant average acceleration, level runway, no wind or obstacle clearance.
            vlof2=2*ws*a.liftoff_speed_factor**2/(rho*a.cl_max)
            qavg=.5*rho*vlof2*a.takeoff_average_speed_fraction**2
            cl_to=a.takeoff_cl if a.takeoff_cl is not None else a.cl_max
            lift_ratio=min(qavg*cl_to/ws,1.)
            needs['takeoff_roll']=vlof2/(2*G*a.takeoff_distance_m)+qavg*(a.cd0+k*cl_to**2)/ws+a.rolling_friction*(1-lift_ratio)
            speeds['takeoff_roll']=math.sqrt(vlof2)
        required_tw=max(needs.values())
        powers={name:tw*speeds[name]/a.propeller_efficiency for name,tw in needs.items()} if a.propulsion=='propeller' else {}
        feasible=ws<=stall_ws*(1+1e-10) and flight_ok
        if a.available_thrust_weight is not None:feasible=feasible and required_tw<=a.available_thrust_weight
        if a.available_power_weight_w_n is not None:feasible=feasible and max(powers.values())<=a.available_power_weight_w_n
        row={'wing_loading_n_m2':ws,'thrust_weight_by_constraint':needs,'shaft_power_weight_w_n_by_constraint':powers,
             'required_thrust_weight':required_tw,'required_shaft_power_weight_w_n':max(powers.values()) if powers else None,
             'binding_thrust_constraint':max(needs,key=needs.get),'binding_power_constraint':max(powers,key=powers.get) if powers else None,
             'lift_coefficients':cls,'screening_feasible':feasible}
        if a.mass_kg is not None:
            row.update(wing_area_m2=a.mass_kg*G/ws,shaft_power_w=row['required_shaft_power_weight_w_n']*a.mass_kg*G if powers else None)
        rows.append(row)
    candidates=[r for r in rows if r['screening_feasible']]
    best=min(candidates,key=lambda r:r['required_shaft_power_weight_w_n'] if a.propulsion=='propeller' else r['required_thrust_weight']) if candidates else None
    return {'method':'parabolic_drag_polar_point_mass_v1','density_kg_m3':rho,'stall_wing_loading_max_n_m2':stall_ws,
            'minimum_area_m2':a.mass_kg*G/stall_ws if a.mass_kg else None,'points':rows,'recommended_sample':best,
            'feasibility':'sampled_screening_only' if candidates else 'no_feasible_sample_under_inputs',
            'inputs':a.model_dump(exclude_none=True),'assumptions':['Steady flight, CD=CD0+CL²/(pi*e*AR), same density for listed constraints.',
            'Available thrust/power, if supplied, must be available at each constraint speed and altitude; no sea-level lapse is inferred.',
            'Takeoff is an approximate ground roll only: constant average acceleration, no wind, no obstacle or certification margins.'],
            'limitations':['No weight/energy closure, compressibility/wave drag, viscous stall, control or structural validation. CLmax and polar are user assumptions.']}
