"""Coupled fuel/electrical mass closure; native polar binding is resolved upstream."""
import math
from copy import deepcopy

import numpy as np

from app.engineering.atmosphere import standard_atmosphere
from .physics import ducted_fan, evidence
from .physics_models import NetworkMissionInput, NetworkInput, DuctedFanInput
from .propulsion_network import propulsion_network, active_paths, failed_nodes
from .mission import G
from .rotor import ideal_hover_power


def _polar_cd(model,cl):
    if model.aero_evidence is not None: raise ValueError('Resolve native aerodynamic evidence before integration')
    if model.polar is not None:
        if model.cd0 is not None or model.induced_k is not None: raise ValueError('Total polar cannot also receive CD0/induced drag')
        cl_grid=np.asarray([point.cl for point in model.polar],dtype=float)
        cd_grid=np.asarray([point.cd for point in model.polar],dtype=float)
        if np.any(np.diff(cl_grid)<=0): raise ValueError('Polar must be a unique increasing CL branch')
        if not np.isfinite(cl) or cl<cl_grid[0] or cl>cl_grid[-1]: raise ValueError('Required CL outside native/analytical polar coverage')
        return float(np.interp(cl,cl_grid,cd_grid))
    if model.cd0 is None or model.induced_k is None: raise ValueError('Wing segment requires a sourced polar or CD0/induced_k')
    return model.cd0+model.induced_k*cl*cl


def integrate_network_mission(a: NetworkMissionInput,mtow,energy_masses,*,native_verified=False):
    if a.stage=='native' and not native_verified: raise ValueError('Native aero must be verified before task integration')
    mass=mtow; burned={s.id:0. for s in a.network.sources}; consumed={s.id:0. for s in a.network.sources}; rows=[]
    steps_total=0; feasible=True
    peak_elapsed={item.id:0. for item in [*a.network.sources,*a.network.nodes]}
    power_mass_required={s.id:0. for s in a.network.sources}
    for segment in a.mission.segments:
        model=a.segment_models[segment.id]
        initial=mass
        atmosphere=standard_atmosphere(segment.altitude_start_m)
        speed=segment.speed_mps if segment.speed_mps is not None else (segment.mach or 0)*atmosphere['sound_speed_mps']
        duration=segment.duration_s or segment.distance_m/speed
        if segment.altitude_end_m is not None:
            climb=(segment.altitude_end_m-segment.altitude_start_m)/duration
        else: climb=segment.climb_rate_mps
        if not -500<=segment.altitude_start_m+climb*duration<=50000: raise ValueError('Segment leaves 50 km altitude domain')
        count=math.ceil(duration/a.step_s); dt=duration/count
        steps_total+=count
        if steps_total>200000: raise ValueError('Mission integration exceeds 200000 steps')
        case=next((c for c in a.network.failure_cases if c.id==segment.failure_case_id),None)
        expected_mode='hover' if segment.mode=='hover' else 'transition' if segment.mode=='transition' else 'climb' if climb else 'cruise'
        if case and case.required_mode!=expected_mode: raise ValueError('Failure case required_mode differs from mission mode')
        failed=failed_nodes(a.network,segment.failure_case_id)
        active=[p for p in a.network.propulsors if any(active_paths(a.network,p.id,failed).values())]
        start_energy=dict(consumed); start_fuel=dict(burned); worst_margin=1.; segment_ok=True
        for i in range(count):
            altitude=segment.altitude_start_m+climb*(i+.5)*dt
            atm=standard_atmosphere(altitude)
            speed=segment.speed_mps if segment.speed_mps is not None else (segment.mach or 0)*atm['sound_speed_mps']
            demands={}
            if segment.mode in {'hover','vertical_climb'}:
                if segment.mode=='vertical_climb': raise ValueError('Vertical climb requires a prescribed inflow/power model')
                if not active: segment_ok=False
                units=sum(p.count for p in active)
                for prop in active:
                    if prop.kind=='jet_nozzle': raise ValueError('Jet hover needs an explicit force/vector model')
                    thrust=mass*G*segment.load_factor*prop.count/units
                    if prop.disk_area_m2 is None or prop.figure_of_merit is None: raise ValueError('Hover needs explicit per-unit disk area and figure of merit')
                    area=prop.disk_area_m2*prop.count
                    if prop.kind=='ducted_fan':
                        if prop.exit_area_m2 is None or prop.tip_clearance_ratio is None: raise ValueError('Ducted fan requires exit area and clearance ratio')
                        demands[prop.id]=ducted_fan(DuctedFanInput(source=model.source,thrust_n=thrust,density_kg_m3=atm['density_kg_m3'],
                            disk_area_m2=area,sigma_duct=prop.exit_area_m2/prop.disk_area_m2,figure_of_merit=prop.figure_of_merit,
                            tip_clearance_ratio=prop.tip_clearance_ratio,clearance_loss_per_ratio=model.clearance_loss_per_ratio))['shaft_power_w']
                    else: demands[prop.id]=ideal_hover_power(thrust,atm['density_kg_m3'],area)/prop.figure_of_merit
            elif segment.mode in {'prescribed','transition','takeoff','landing'}:
                if model.prescribed_shaft_power_w is None: raise ValueError('Prescribed/transition/takeoff/landing needs sourced shaft power')
                units=sum(p.count for p in active)
                if not active: segment_ok=False
                for prop in active:
                    if prop.kind=='jet_nozzle': raise ValueError('Prescribed shaft power cannot feed a jet thrust terminal')
                    demands[prop.id]=model.prescribed_shaft_power_w*prop.count/units
            else:
                if not speed or model.wing_area_m2 is None: raise ValueError('Wing flight needs positive speed and area')
                if abs(climb/speed)>.2: raise ValueError('Small-angle wing climb requires |ROC/TAS| <= .2')
                q=.5*atm['density_kg_m3']*speed*speed
                cl=mass*G*segment.load_factor/(q*model.wing_area_m2)
                thrust=max(0.,q*model.wing_area_m2*_polar_cd(model,cl)+mass*G*climb/speed)
                units=sum(p.count for p in active)
                if not active: segment_ok=False
                for prop in active:
                    share=thrust*prop.count/units
                    demands[prop.id]=share if prop.kind=='jet_nozzle' else share*speed/model.propeller_efficiency
            network=deepcopy(a.network)
            for source in network.sources:
                source.mass_kg=energy_masses.get(source.id,source.mass_kg)
                if source.kind not in {'battery','solar_array'} and source.mass_kg is not None:
                    source.mass_kg-=burned[source.id]
                    if source.mass_kg<0: segment_ok=False; source.mass_kg=0.
            report=propulsion_network(NetworkInput(source=a.source,network=network,demands=demands,power_split=segment.power_split,
                altitude_m=altitude,mach=speed/atm['sound_speed_mps'],duration_s=dt,failure_case_id=segment.failure_case_id,
                afterburner=segment.afterburner,use_peak_power=segment.use_peak_power))
            # Carry peak exposure across segment boundaries; splitting a segment cannot reset a rating.
            for source in network.sources:
                continuous=source.mass_kg*source.specific_energy_wh_kg*source.max_c_rate if source.kind=='battery' and source.mass_kg is not None and source.specific_energy_wh_kg and source.max_c_rate else None
                if continuous is not None:
                    peak_elapsed[source.id]=peak_elapsed[source.id]+dt if report['source_input_power_w'][source.id]>continuous+1e-8 else 0.
                    if peak_elapsed[source.id]>(source.max_peak_duration_s or 0)+1e-8: segment_ok=False
            for node in network.nodes:
                if node.continuous_power_w is not None:
                    peak_elapsed[node.id]=peak_elapsed[node.id]+dt if report['node_output_demand'][node.id]>node.continuous_power_w+1e-8 else 0.
                    if peak_elapsed[node.id]>(node.max_peak_duration_s or 0)+1e-8: segment_ok=False
            # A segment longer than the peak rating is also conservatively checked in its entirety.
            for source in network.sources:
                if segment.use_peak_power and source.kind=='battery' and source.max_c_rate and source.mass_kg and source.specific_energy_wh_kg:
                    if report['source_input_power_w'][source.id]>source.mass_kg*source.specific_energy_wh_kg*source.max_c_rate and (source.max_peak_duration_s is None or duration>source.max_peak_duration_s): segment_ok=False
            for node in network.nodes:
                if segment.use_peak_power and node.continuous_power_w and report['node_output_demand'][node.id]>node.continuous_power_w and (node.max_peak_duration_s is None or duration>node.max_peak_duration_s): segment_ok=False
                rating=report['node_effective_ratings'].get(node.id,0)
                if rating>0: worst_margin=min(worst_margin,1-report['node_output_demand'][node.id]/rating)
            for source in network.sources:
                consumed[source.id]+=report['source_energy_wh'][source.id]
                burned[source.id]+=report['source_fuel_kg'][source.id]
                mass-=report['source_fuel_kg'][source.id]
                if source.kind=='battery' and source.mass_kg is not None:
                    capacity=source.mass_kg*source.specific_energy_wh_kg*source.usable_fraction*(1-source.reserve_fraction)
                    if consumed[source.id]>capacity+1e-8: segment_ok=False
                    rate=source.peak_c_rate if segment.use_peak_power and source.peak_c_rate and duration<=source.max_peak_duration_s else source.max_c_rate
                    if report['source_input_power_w'][source.id] > 0:
                        if rate is None:
                            raise ValueError('A discharging battery requires max_c_rate')
                        power_mass_required[source.id]=max(power_mass_required[source.id],report['source_input_power_w'][source.id]/(source.specific_energy_wh_kg*rate))
                elif source.kind!='solar_array':
                    initial_energy=energy_masses.get(source.id,source.mass_kg)
                    if burned[source.id]>initial_energy*(1-source.reserve_fraction)+1e-8: segment_ok=False
            if mass<=0: raise ValueError('Consumed mass exceeds initial mass')
            segment_ok &= report['feasible']
        # This is a propulsion reserve margin only; it is never represented as a control proof.
        mass-=segment.payload_drop_kg
        if mass<=0: raise ValueError('Dropped payload exceeds remaining mass')
        feasible &= segment_ok
        rows.append({'id':segment.id,'initial_mass_kg':initial,'final_mass_kg':mass,'payload_drop_kg':segment.payload_drop_kg,
            'source_energy_wh':{k:consumed[k]-start_energy[k] for k in consumed},'source_fuel_kg':{k:burned[k]-start_fuel[k] for k in burned},
            'propulsion_feasible':bool(segment_ok),'propulsion_reserve_margin':worst_margin,'failed_node_ids':sorted(failed),
            'missing_control_evidence':bool(case),'steps':count})
    required={}
    for source in a.network.sources:
        if source.kind=='battery':
            if not source.specific_energy_wh_kg: raise ValueError('Battery sizing requires specific energy')
            required[source.id]=max(power_mass_required[source.id],consumed[source.id]/(source.specific_energy_wh_kg*source.usable_fraction*(1-source.reserve_fraction)))
        elif source.kind!='solar_array': required[source.id]=burned[source.id]/(1-source.reserve_fraction)
    total=a.empty_mass_kg+a.mission.payload_kg+sum(max(energy_masses.get(k,0),0) if next(s for s in a.network.sources if s.id==k).mass_kg is not None else v for k,v in required.items())
    return {'segments':rows,'source_energy_wh':consumed,'source_fuel_burn_kg':burned,'required_energy_masses_kg':required,
        'required_mtow_kg':total,'closure_error_kg':total-mtow,'propulsion_feasible':bool(feasible),'final_mass_kg':mass}


def close_network_mission(a: NetworkMissionInput,*,native_verified=False):
    if a.prior_bindings:
        raise ValueError('Resolve prior bindings through the project-scoped physics mission tool before integration')
    if a.stage=='native' and not native_verified: raise ValueError('Verify native aero before integration')
    # Coupled damped fixed point: MTOW and every unsized energy mass are updated
    # together, preserving the iteration audit trail and the maximum_mtow guard.
    masses={s.id:s.mass_kg if s.mass_kg is not None else a.initial_energy_masses_kg.get(s.id) for s in a.network.sources if s.kind!='solar_array'}
    if any(v is None for v in masses.values()): raise ValueError('Unsized energy sources require explicit initial_energy_masses_kg')
    mtow=a.initial_mtow_kg; history=[]
    for iteration in range(a.maximum_iterations):
        result=integrate_network_mission(a,mtow,masses,native_verified=native_verified)
        energy_error=max([abs(result['required_energy_masses_kg'][s.id]-masses[s.id]) for s in a.network.sources if s.mass_kg is None and s.kind!='solar_array'] or [0.])
        history.append({'iteration':iteration,'mtow_kg':mtow,'residual_kg':result['closure_error_kg'],'energy_mass_residual_kg':energy_error})
        if abs(result['closure_error_kg'])<=a.closure_tolerance_kg and energy_error<=a.closure_tolerance_kg: break
        proposal=mtow+.5*result['closure_error_kg']
        if not 0<proposal<=a.maximum_mtow_kg: break
        for source in a.network.sources:
            if source.mass_kg is None and source.kind!='solar_array': masses[source.id]=.5*(masses[source.id]+result['required_energy_masses_kg'][source.id])
        mtow=proposal
    converged=abs(result['closure_error_kg'])<=a.closure_tolerance_kg and energy_error<=a.closure_tolerance_kg
    checks=[]
    for constraint in a.mission.constraints:
        # MTOW is computed here. Other design constraints require their own capability evidence.
        actual=mtow if constraint.metric=='mtow_kg' and constraint.condition_ref is None else None
        limit=constraint.value
        passed=None if actual is None else (actual<=limit if constraint.op=='<=' else actual>=limit if constraint.op=='>=' else abs(actual-limit)<=a.closure_tolerance_kg if constraint.op=='==' else limit[0]<=actual<=limit[1])
        checks.append({'metric':constraint.metric,'condition_ref':constraint.condition_ref,'actual':actual,'passed':passed})
    constraints_met=all(c['passed'] is True for c in checks)
    metrics={'mtow_kg':mtow,'converged':converged,'propulsion_feasible':result['propulsion_feasible']}
    item=evidence(a,'mission_closure','mission','hybrid_network_closed',metrics,
        ['thermal_transients','high_fidelity_rotor_inflow','control_allocation_for_failure_cases'],
        {'aero_basis':'verified native wing polar' if native_verified else 'sourced analytical screening',
         'integration':'SI quasi-steady; fuel decays, batteries retain mass, discrete payload after each segment; no regeneration'})
    item['validity']['convergence_status']='standard_converged' if converged else 'unconverged'
    if not constraints_met: item['validity']['out_of_domain_warnings'].append('Hard constraints failed or require separate capability evidence')
    if not result['propulsion_feasible']: item['validity']['out_of_domain_warnings'].append('propulsion energy/power/failure constraints not met')
    return {**result,**metrics,'energy_masses_kg':masses,'iterations':history,
        'constraint_checks':checks,
        'status':'closed' if converged and result['propulsion_feasible'] and constraints_met else 'infeasible_or_unclosed',
        'evidence_item':item}
