"""Generic, bounded conceptual physics with per-item fidelity disclosures."""
import itertools
import math
import numpy as np

from .domain.evidence import EvidenceItem, ItemValidity
from .domain.mass import MassItem, MassCgModel, CGEnvelopePoint
from .physics_models import DuctedFanInput, VortexLiftInput, MassCgInput, ControlAllocationInput


class PhysicsError(ValueError):
    def __init__(self,code,message,report=None):
        super().__init__(code+': '+message)
        self.code,self.report=code,report or {}


def evidence(args,kind,method,fidelity,metrics,missing,domain=None):
    return EvidenceItem(item_id=method,kind=kind,method=method,
        snapshot_sha256=args.snapshot_sha256 or 'unbound_analytical_fixture',
        operating_condition={'source':args.source},summary_metrics=metrics,
        validity=ItemValidity(fidelity=fidelity,validity_domain={
            'geometry_binding':'frozen_snapshot' if args.snapshot_sha256 else 'unbound analytical input',**(domain or {})},
            convergence_status='not_applicable',missing_evidence=missing)).model_dump(mode='json')


def ducted_fan(a: DuctedFanInput):
    ideal=a.thrust_n**1.5/math.sqrt(4*a.sigma_duct*a.density_kg_m3*a.disk_area_m2)
    gap_eff=1-a.clearance_loss_per_ratio*a.tip_clearance_ratio
    power=ideal/(a.figure_of_merit*gap_eff)
    metrics={'ideal_power_w':ideal,'shaft_power_w':power,'clearance_efficiency':gap_eff,'sigma_duct':a.sigma_duct}
    return {**metrics,'method':'ducted_1d_momentum',
        'evidence_item':evidence(a,'propulsion','ducted_fan','ducted_1d_momentum',metrics,
            ['internal_viscous_CFD','lip_separation','installed_interference','measured_fan_map'],
            {'model':'static uniform 1D momentum; sigma_duct=Ae/Adisk; not sigma_geom'})}


def vortex_lift(a: VortexLiftInput):
    alpha=math.radians(a.alpha_deg)
    potential=a.k_p*math.sin(alpha)*math.cos(alpha)**2
    vortex=a.k_v*math.sin(alpha)*abs(math.sin(alpha))*math.cos(alpha)
    metrics={'cl_potential':potential,'cl_vortex':vortex,'cl_total':potential+vortex}
    item=evidence(a,'aero_sweep','polhamus_vortex_lift','polhamus_vortex_lift',metrics,
        ['vortex_breakdown','high_alpha_stall_separation','viscous_interaction','validated_Kp_Kv'],
        {'mach':'0..0.7 (low-speed suction analogy)','sweep_deg':'45..90','alpha_deg':f'+/-{a.max_valid_alpha_deg}','method':'Polhamus leading-edge suction analogy; supplied Kp/Kv'})
    item['operating_condition'].update(alpha_deg=a.alpha_deg,sweep_deg=a.sweep_deg,mach=a.mach)
    if a.mach>.7: item['validity']['out_of_domain_warnings'].append('Mach outside low-speed suction analogy; no compressibility model')
    if abs(a.alpha_deg)>a.max_valid_alpha_deg: item['validity']['out_of_domain_warnings'].append('alpha outside declared coefficient validity')
    return {**metrics,'evidence_item':item}


def mass_cg(a: MassCgInput,native_item=None):
    if a.model.snapshot_sha256 and a.snapshot_sha256 and a.model.snapshot_sha256!=a.snapshot_sha256:
        raise ValueError('Mass model and physics context snapshot differ')
    items=list(a.model.items)
    if native_item is not None: items.append(native_item)
    penalty=0.
    if a.penalty:
        if a.model.structural_penalty_applied: raise ValueError('Structural penalty already applied')
        p=a.penalty
        penalty=p.kg_per_nm*p.root_bending_moment_nm*p.load_factor*(p.aspect_ratio/p.reference_ar)**p.ar_exponent
        items.append(MassItem(id='structural_penalty',category='structure',mass_kg=penalty,cg_xyz_m=p.cg_xyz_m,
            method='beam_bending_first_order',source=p.source))
    if len({i.id for i in items})!=len(items): raise ValueError('Duplicate native/structural mass IDs')
    def point(case,selection):
        mass=sum(i.mass_kg for i in selection)
        if mass<=0: raise ValueError('Mass envelope has an empty/zero-mass case')
        cg=sum((i.mass_kg*np.asarray(i.cg_xyz_m) for i in selection),np.zeros(3))/mass
        tensor=np.zeros((3,3))
        for item in selection:
            d=np.asarray(item.cg_xyz_m)-cg
            tensor+=item.mass_kg*(np.dot(d,d)*np.eye(3)-np.outer(d,d))
            if item.inertia_cg_kg_m2 is not None: tensor+=np.asarray(item.inertia_cg_kg_m2)
        return CGEnvelopePoint(case=case,mass_kg=mass,cg_xyz_m=cg.tolist(),inertia_body_kg_m2=tensor.tolist())
    envelope=[point('empty',[i for i in items if i.category not in {'payload','crew','energy_fuel'}]),point('mtow',items),
        point('zero_fuel',[i for i in items if i.category!='energy_fuel']),point('payload_dropped',[i for i in items if not i.droppable])]
    variable=[i for i in items if i.consumable or i.droppable or i.category in {'energy_fuel','payload'}]
    if len(variable)>12: raise ValueError('CG corner enumeration budget is 12 varying mass items')
    fixed=[i for i in items if i not in variable]
    corners=[point('mtow',fixed+[i for i,keep in zip(variable,bits) if keep]) for bits in itertools.product((False,True),repeat=len(variable))]
    envelope.extend([max(corners,key=lambda p:p.cg_xyz_m[0]).model_copy(update={'case':'fwd_most'}),min(corners,key=lambda p:p.cg_xyz_m[0]).model_copy(update={'case':'aft_most'})])
    result=MassCgModel(snapshot_sha256=a.snapshot_sha256 or a.model.snapshot_sha256,items=items,envelope=envelope,
        structural_penalty_applied=a.model.structural_penalty_applied or a.penalty is not None)
    return {'model':result.model_dump(mode='json'),'structural_penalty_kg':penalty,
        'evidence_item':evidence(a,'mass_cg','mass_cg','first_order_mass_cg',{'mass_kg':envelope[1].mass_kg,'structural_penalty_kg':penalty},
            ['structural_FEM','load_path_detail','distributed_inertia_validation'],
            {'structure':'explicit kg/Nm * 1g root moment * load factor * (AR/reference_AR)^exponent',
             'envelope':'independent full/zero fuel and payload corners; common SI forward/right/down body frame'})}


def _bounded_least_squares(matrix,target,lo,hi):
    u=np.clip(np.linalg.lstsq(matrix,target,rcond=None)[0],lo,hi)
    for _ in range(1000):
        gradient=matrix.T@(matrix@u-target)
        free=((u>lo+1e-11)&(u<hi-1e-11))|((u<=lo+1e-11)&(gradient<-1e-10))|((u>=hi-1e-11)&(gradient>1e-10))
        # At lower bound, a negative gradient wants a positive step; vice versa at upper.
        if not free.any(): return u
        candidate=u.copy()
        candidate[free]=np.linalg.lstsq(matrix[:,free],target-matrix[:,~free]@u[~free],rcond=None)[0]
        delta=candidate-u
        if np.max(np.abs(delta))<1e-11: return u
        ratios=[1.]
        for i in np.flatnonzero(free):
            if delta[i]>0: ratios.append((hi[i]-u[i])/delta[i])
            if delta[i]<0: ratios.append((lo[i]-u[i])/delta[i])
        step=max(0.,min(ratios))
        if step<=1e-13:
            # Release one violating bound at a time to avoid a zero-step degeneracy.
            scale=np.linalg.norm(matrix,2)**2
            if scale==0: return u
            candidate=np.clip(u-gradient/scale,lo,hi)
            if np.max(abs(candidate-u))<1e-12: return u
            u=candidate
        else: u=np.clip(u+step*delta,lo,hi)
    raise PhysicsError('CONTROL_ALLOCATION_NUMERICS','Bounded least-squares iteration budget exceeded')


def control_allocation(a: ControlAllocationInput):
    matrix=np.asarray([e.column for e in a.effectors]).T
    weights=np.asarray(a.axis_weights); target=np.asarray(a.demand)
    hi=np.array([e.max_abs_command for e in a.effectors]); lo=np.array([e.lower_bound if e.lower_bound is not None else -e.max_abs_command for e in a.effectors])
    u=_bounded_least_squares(weights[:,None]*matrix,weights*target,lo,hi)
    residual=matrix@u-target
    feasible=bool(np.max(abs(weights*residual))<=a.residual_tolerance)
    margins=np.minimum(u-lo,hi-u)
    capacity=np.sum(abs(matrix)*margins[None,:],axis=1)
    report={'commands':dict(zip((e.id for e in a.effectors),u.tolist())),'force_moment_residual':residual.tolist(),
        'weighted_max_residual':float(np.max(abs(weights*residual))),'feasible':feasible,
        'effector_saturation_margin':dict(zip((e.id for e in a.effectors),margins.tolist())),
        'axis_saturation_margin':capacity.tolist(),
        'trim_drag_cost_n':sum(e.drag_cost_n_per_command2*v*v for e,v in zip(a.effectors,u)),
        'trim_power_cost_w':sum(e.power_cost_w_per_command2*v*v for e,v in zip(a.effectors,u)),
        'stability':{'mode':a.stability_mode,'static_margin':a.static_margin,
            'natural_static_stability':'unknown' if a.static_margin is None else 'stable' if a.static_margin>0 else 'unstable' if a.static_margin<0 else 'neutral',
            'open_loop_doubling_time_s':math.log(2)/a.open_loop_growth_rate_s_inv if a.open_loop_growth_rate_s_inv else None}}
    report['evidence_item']=evidence(a,'control_allocation','control_allocation','bounded_control_allocation',
        {'weighted_max_residual':report['weighted_max_residual'],'feasible':feasible},['nonlinear_actuator_dynamics','closed_loop_controller','aeroelasticity'],
        {'model':'local linear 6xm; force N, moment Nm; explicit row weights and command units; RSS is disclosure, not stabilization'})
    if a.require_trim and not feasible: raise PhysicsError('CONTROL_ALLOCATION_INFEASIBLE','Demand outside bounded actuator authority',report)
    return report
