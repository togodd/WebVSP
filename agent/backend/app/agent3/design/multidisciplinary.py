"""Project-owned, hash-bound native evidence adapters for mission and dynamics."""
from __future__ import annotations
import hashlib
import json
import math
from typing import Literal
import numpy as np
from pydantic import Field
from app.engineering.mission import MissionInput, PolarPoint, close_mission
from app.engineering.dynamics import DynamicsInput, native_derivatives, rigid_body_modes
from app.agent3.convergence import standard_convergence
from app.agent3.engineering_tools import Identifier, Number, Strict, _result, _descriptor


def read_evidence(owner, ref: str, analysis: str) -> dict:
    item=owner.project_artifact(ref,'native_analysis_json')
    raw=owner.state.artifacts.read_bytes(item.content_hash)
    if hashlib.sha256(raw).hexdigest()!=item.content_hash:
        raise ValueError('Native evidence hash differs')
    receipt=json.loads(raw)
    if receipt.get('analysis')!=analysis or receipt.get('snapshot_sha256')!=item.metadata.get('snapshot_sha256'):
        raise ValueError('Native analysis type/snapshot differs from saved metadata')
    snapshot=owner.project_snapshot(item.metadata['source_ref'])
    frozen=owner.state.artifacts.read_bytes(snapshot.content_hash)
    if snapshot.content_hash!=receipt['snapshot_sha256'] or hashlib.sha256(frozen).hexdigest()!=snapshot.content_hash:
        raise ValueError('Native evidence source snapshot hash differs')
    return receipt


def scalar_fields(receipt: dict, object_name: str) -> dict:
    objects=[o for o in receipt['results']['objects'] if o['name']==object_name]
    if len(objects)!=1: raise ValueError('Missing unique native result '+object_name)
    return {f['name']:f['value'] for f in objects[0]['fields'] if f['index']==0}


def scalar(fields: dict,name: str) -> float:
    values=fields.get(name)
    if not isinstance(values,list) or len(values)!=1 or type(values[0]) not in (float,int) or not math.isfinite(values[0]):
        raise ValueError('Missing finite scalar native field '+name)
    return values[0]


def _near(actual,expected,label,rtol=.005):
    if not math.isfinite(actual) or abs(actual-expected)>rtol*max(abs(expected),1e-8):
        raise ValueError('Native evidence mismatch: '+label)


def couple_mission(a: MissionInput, load) -> tuple[MissionInput,list[dict]]:
    """Do not mix total CD with another parasite/wave model or extrapolate flow."""
    resolved=a.model_copy(deep=True)
    return resolved,couple_segments(resolved.segments,load)


def couple_segments(segments,load):
    from app.agent3.atmosphere import standard_atmosphere
    provenance=[]
    for segment in segments:
        binding=segment.aero_evidence
        if binding is None: continue
        if segment.mode!='wing' or segment.climb_rate_mps!=0:
            raise ValueError('One native polar describes one wing flight condition; split altitude-changing segments')
        sweep=load(binding.sweep_ref,'vspaero_sweep'); data=sweep['data']
        scale=1 if binding.length_unit=='m' else .3048
        rho_scale=1 if binding.solver_density_unit=='kg_m3' else 515.3788184
        settings=data['sweepInputs']; atmosphere=standard_atmosphere(segment.altitude_m)
        speed=segment.speed_mps
        _near(settings['Vinf']*scale,speed,'TAS')
        _near(settings['Rho']*rho_scale,atmosphere['density_kg_m3'],'density')
        _near(settings['MachStart'],speed/atmosphere['sound_speed_mps'],'Mach',.01)
        area=data['reference']['sref']*scale**2
        _near(area,segment.wing_area_m2,'wing reference area')
        if binding.method=='vspaero_total' and (binding.parasite_ref or binding.wave_ref):
            raise ValueError('Total VSPAERO CD cannot receive a second parasite/wave contribution')
        if segment.additive_wave_cd!=0: raise ValueError('Native coupling cannot also add user wave drag')
        increment=0.; evidence=[binding.sweep_ref]
        if binding.method=='parasite_plus_wake_induced_plus_wave':
            if not binding.parasite_ref: raise ValueError('Explicit decomposition requires ParasiteDrag evidence')
            parasite=load(binding.parasite_ref,'parasite_drag')
            if parasite['snapshot_sha256']!=sweep['snapshot_sha256']: raise ValueError('Aerodynamic snapshots differ')
            p=scalar_fields(parasite,'Parasite_Drag')
            # ParasiteDrag emits explicit unit labels. Refuse ambiguous units.
            if p.get('Vinf_Label')!=['Vinf (m/s)'] or p.get('Sref_Label')!=['S_ref (m^2)'] or p.get('Rho_Label')!=['Density (kg/m^3)']:
                raise ValueError('ParasiteDrag coupling requires m/s, m² and kg/m³ outputs; configure SI units')
            _near(scalar(p,'FC_Vinf'),speed,'parasite TAS')
            _near(scalar(p,'FC_Sref'),area,'parasite Sref')
            _near(scalar(p,'FC_Rho'),atmosphere['density_kg_m3'],'parasite density')
            increment=scalar(p,'Total_CD_Total'); evidence.append(binding.parasite_ref)
            if binding.wave_ref:
                wave=load(binding.wave_ref,'wave_drag')
                if wave['snapshot_sha256']!=sweep['snapshot_sha256']: raise ValueError('Wave-drag snapshot differs')
                w=scalar_fields(wave,'WaveDrag'); mach=scalar(w,'Mach')
                if mach<1.2: raise ValueError('Supersonic area-rule WaveDrag is not a transonic drag-rise model')
                _near(mach,settings['MachStart'],'wave Mach')
                _near(scalar(wave['effective_inputs'],'NativeReferenceArea')*scale**2,area,'wave Sref')
                increment+=scalar(w,'CDWave'); evidence.append(binding.wave_ref)
        rows=data['cases']
        if len(rows)<2 or any(row.get('invalid') or not standard_convergence(row.get('log10_max_residual')) or abs(row['beta_deg'])>1e-6 for row in rows):
            raise ValueError('Mission needs at least two converged symmetric polar samples')
        key='cd' if binding.method=='vspaero_total' else 'cdi_wake'
        polar=sorted([PolarPoint(cl=row['cl'],cd=row[key]+increment) for row in rows],key=lambda row:row.cl)
        if any(b.cl<=a.cl for a,b in zip(polar,polar[1:])): raise ValueError('Native CL branch is not unique')
        segment.polar=polar; segment.aero_evidence=None
        segment.source='Native hash-bound '+binding.method+': '+','.join(evidence)
        provenance.append({'segment':segment.name,'snapshot_sha256':sweep['snapshot_sha256'],'artifacts':evidence,
            'method':binding.method,'decomposition_source':binding.decomposition_source,'incremental_cd':increment})
    return provenance


def mission(owner,a):
    resolved,provenance=couple_mission(a,lambda ref,kind:read_evidence(owner,ref,kind))
    data=close_mission(resolved); data['native_coupling']=provenance
    artifact=owner.save('mission_analysis_json',json.dumps(data,allow_nan=False).encode(),{'native_coupling':provenance})
    return {**data,'evidence':_descriptor(artifact)}


class NativeModesInput(Strict):
    stability_ref: Identifier
    mass_ref: Identifier
    length_unit: Literal['m','ft']
    solver_density_unit: Literal['kg_m3','slug_ft3']
    sound_speed_mps: Number = Field(gt=0)
    thrust_body_n: list[Number] = Field(min_length=3,max_length=3)
    flight_path_deg: Number = Field(default=0,ge=-20,le=20)


def modes(owner,a: NativeModesInput):
    stability=read_evidence(owner,a.stability_ref,'vspaero_stability')
    mass=read_evidence(owner,a.mass_ref,'comp_mass')
    result=couple_modes(stability,mass,a)
    artifact=owner.save('dynamic_modes_json',json.dumps(result,allow_nan=False).encode(),{'snapshot_sha256':stability['snapshot_sha256'],'stability_ref':a.stability_ref,'mass_ref':a.mass_ref})
    return _result('Computed local rigid-body modes at verified native trim',{**result,'evidence':_descriptor(artifact)},effect='committed')


def couple_modes(stability: dict,mass: dict,a: NativeModesInput) -> dict:
    if stability['snapshot_sha256']!=mass['snapshot_sha256']: raise ValueError('Mass and stability snapshots differ')
    data=stability['data']; cases=data['stability']
    if len(cases)!=1: raise ValueError('Select a single trimmed stability point')
    convergence=data.get('convergence',[])
    if len(convergence)<7 or any(not standard_convergence(c.get('max_log10_residual')) for c in convergence):
        raise ValueError('Need converged base and all six perturbed stability histories')
    fields=cases[0]['fields']; massdata=mass['data']
    if massdata['length_unit']!=a.length_unit: raise ValueError('Mass length unit differs')
    properties=massdata['mass_properties']
    if not properties: raise ValueError('Native mass properties are missing')
    scale=1 if a.length_unit=='m' else .3048
    cg=properties['cg']
    for axis,coordinate in zip('XYZ',cg):
        if abs(scalar(fields,f'FC_{axis}cg_')-coordinate)>1e-5*max(1,scalar(fields,'FC_Cref_')):
            raise ValueError('Stability moment reference is not the mass CG; re-run at actual CG')
    if abs(scalar(fields,'FC_Beta_'))>1e-5 or any(abs(scalar(fields,key))>1e-8 for key in ['FC_Roll__Rate','FC_Pitch_Rate','FC_Yaw___Rate']):
        raise ValueError('Modes currently require symmetric zero-rate trim')
    inertia=properties['inertia_kg_length2']
    # Native reports positive products of inertia, while the physical tensor
    # uses negative off-diagonal products; rotate aft/right/up to forward/right/down.
    tensor=np.array([[inertia['Ixx'],-inertia['Ixy'],-inertia['Ixz']],[-inertia['Ixy'],inertia['Iyy'],-inertia['Iyz']],[-inertia['Ixz'],-inertia['Iyz'],inertia['Izz']]])
    rotation=np.diag([-1,1,-1]); tensor=rotation@tensor@rotation*scale**2
    speed=scalar(fields,'FC_Vinf_')*scale
    _near(scalar(fields,'FC_Mach_'),speed/a.sound_speed_mps,'stability Mach/speed',.01)
    args=DynamicsInput(mass_kg=properties['mass_kg'],inertia_body_kg_m2=tensor.tolist(),speed_mps=speed,
        density_kg_m3=scalar(fields,'FC_Rho_')*(1 if a.solver_density_unit=='kg_m3' else 515.3788184),sound_speed_mps=a.sound_speed_mps,
        wing_area_m2=scalar(fields,'FC_Sref_')*scale**2,span_m=scalar(fields,'FC_Bref_')*scale,chord_m=scalar(fields,'FC_Cref_')*scale,
        alpha_deg=scalar(fields,'FC_AoA_'),flight_path_deg=a.flight_path_deg,thrust_body_n=a.thrust_body_n,
        derivatives=native_derivatives(fields),source=f'{a.stability_ref}+{a.mass_ref}, snapshot {stability["snapshot_sha256"]}')
    return rigid_body_modes(args)
