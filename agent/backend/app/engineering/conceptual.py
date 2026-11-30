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


def mass_energy(a, rho: float) -> dict:
    weight=a.mtow_kg*G
    q=.5*rho*a.cruise_speed_mps**2
    cl=weight/(q*a.wing_area_m2)
    cd=a.cd0+cl*cl/(math.pi*a.oswald_efficiency*a.aspect_ratio)
    drag=q*a.wing_area_m2*cd
    hours=max(a.endurance_h or 0,(a.range_km or 0)*1000/a.cruise_speed_mps/3600)
    tw=drag/weight
    shaft=drag*a.cruise_speed_mps/a.propeller_efficiency
    electrical=shaft/a.electrical_efficiency
    reserve=1+a.reserve_fraction
    if a.method=='electric_energy':
        energy=electrical*hours*reserve
        storage=energy/(a.battery_specific_energy_wh_kg*a.battery_usable_fraction)
        basis='Constant initial weight, single steady cruise segment; battery pack usable energy, reserve included.'
    elif a.method=='propeller_bsfc':
        energy=None;storage=shaft/1000*hours*a.bsfc_kg_kwh*reserve
        basis='BSFC in kg/kWh of shaft energy; constant initial weight single cruise segment.'
    else:
        energy=None;storage=a.mtow_kg*(1-math.exp(-G*a.tsfc_kg_n_s*tw*hours*3600))*reserve
        basis='TSFC kg/(N s), constant L/D and TAS; exponential fuel decay; no climb/descent/taxi/alternate model.'
    empty=a.mtow_kg*a.empty_mass_fraction if a.empty_mass_fraction is not None else a.empty_mass_kg
    masses={'empty_excluding_energy_kg':empty,'payload_kg':a.payload_kg,'additional_systems_kg':a.additional_systems_kg,'energy_storage_kg':storage}
    total=sum(masses.values());spare=a.mtow_kg-total
    return {'method':a.method,'aircraft_class':a.aircraft_class,'evidence_level':'screening_estimate',
            'density_kg_m3':rho,'wing_loading_n_m2':weight/a.wing_area_m2,'cruise_cl':cl,'cruise_cd':cd,
            'lift_to_drag':cl/cd,'drag_n':drag,'shaft_power_w':shaft if a.method!='jet_tsfc' else None,
            'electrical_power_w':electrical if a.method=='electric_energy' else None,'energy_wh':energy,
            'mission_duration_h':hours,'mass_kg':{**masses,'total_kg':total,'spare_kg':spare,'closure_error_kg':total-a.mtow_kg},
            'mass_closure':'fits_assumed_budget' if spare>=0 else 'exceeds_assumed_budget',
            'assumptions':{'source':'explicit_user_inputs','inputs':a.model_dump(exclude_none=True),'mission_basis':basis},
            'limitations':['MTOW is the specified design point; this tool checks closure and does not infer certified empty mass or converge a universal weight model.',
            'Empty mass must already include propulsion, airframe and installed systems except the explicitly additional systems; avoid double counting.',
            'Endurance/range are requested targets used to size storage, not independent achieved-performance evidence.',
            'No climb, fuel slosh, thermal, battery rate, compressibility, structural or control validation.']}


def stability(a, samples: list[dict] | None = None, provenance: dict | None = None) -> dict:
    if samples:
        # Least-squares fit uses actual alpha coverage; no synthetic zero-lift samples.
        xs=[math.radians(r['alpha']) for r in samples]
        mean=sum(xs)/len(xs);den=sum((x-mean)**2 for x in xs)
        if den<=1e-12:raise ValueError('Need at least two distinct alpha samples')
        def fit(key):
            ys=[r[key] for r in samples];ym=sum(ys)/len(ys)
            slope=sum((x-mean)*(y-ym) for x,y in zip(xs,ys))/den
            intercept=ym-slope*mean
            ss=sum((y-ym)**2 for y in ys)
            r2=1-sum((y-intercept-slope*x)**2 for x,y in zip(xs,ys))/ss if ss>1e-16 else None
            return slope,intercept,r2
        cla,cl0,cl_r2=fit('cl');cma,cm0,cm_r2=fit('cmy')
    else:
        factor=180/math.pi if a.derivative_unit=='per_deg' else 1.
        cla=a.cl_alpha*factor;cma=a.cm_alpha*factor;cl0=a.cl0;cm0=a.cm0
        cl_r2=cm_r2=None
    if cla<=0:raise ValueError('CLalpha must be positive for this static-margin method')
    sm=-cma/cla
    # x increases aft; for x forward, the same physical SM reverses the coordinate increment.
    sign=1 if a.x_axis=='aft_positive' else -1
    neutral=a.x_cg+sign*sm*a.reference_chord
    if abs(cma)>1e-12:
        alpha=-cm0/cma;trim_cl=cl0+cla*alpha
    else:alpha=trim_cl=None
    coverage=[min(r['alpha'] for r in samples),max(r['alpha'] for r in samples)] if samples else None
    trim_deg=math.degrees(alpha) if alpha is not None else None
    within=coverage[0]<=trim_deg<=coverage[1] if coverage and trim_deg is not None else None
    cruise_alpha=(a.target_cl-cl0)/cla if a.target_cl is not None else None
    return {'method':'linear_longitudinal_static_fit_v1','evidence_level':'validated_sweep_fit' if samples else 'user_supplied_derivatives',
            'cl_alpha_per_rad':cla,'cm_alpha_per_rad':cma,'cl0':cl0,'cm0':cm0,'static_margin_fraction':sm,
            'neutral_point':neutral,'x_cg':a.x_cg,'reference_chord':a.reference_chord,'length_unit':a.length_unit,'x_axis':a.x_axis,
            'longitudinal_static':'stable' if cma<0 else 'unstable' if cma>0 else 'neutral',
            'zero_moment_alpha_deg':trim_deg,'zero_moment_cl':trim_cl,'trim_within_sampled_alpha':within,
            'target_cl_alpha_deg':math.degrees(cruise_alpha) if cruise_alpha is not None else None,
            'cm_at_target_cl':cm0+cma*cruise_alpha if cruise_alpha is not None else None,
            'fit':{'cl_r_squared':cl_r2,'cm_r_squared':cm_r2,'alpha_range_deg':coverage},'source':provenance or {'source':a.derivative_source},
            'suggestions':(['Assess a forward CG assumption or increased stabilizing tail contribution; reanalyse at a matched reference point.'] if cma>=0 else []),
            'limitations':['Linear stick-fixed longitudinal estimate only; no lateral, dynamic, propulsion, aeroelastic or control-authority validation.',
            'A zero moment root is not proof of achievable controlled trim. Derivatives must use nose-up Cm about the stated CG/reference chord.',
            'CG here is an assumed aerodynamic reference unless independent mass evidence exists. Extrapolated trim outside sampled alpha is unverified.']}
