"""Project-scoped physics dispatch; native references resolve before any integration."""
import json
import hashlib
import numpy as np
from pydantic import Field

from app.engineering.domain import Strict
from app.engineering.physics_models import (DuctedFanInput, VortexLiftInput, ControlAllocationInput,
    MassCgInput, NetworkInput, NetworkMissionInput)
from app.engineering.physics import ducted_fan, vortex_lift, mass_cg, control_allocation
from app.engineering.propulsion_network import propulsion_network
from app.engineering.network_mission import close_network_mission
from app.engineering.domain.mass import MassItem
from app.engineering.mission import Segment
from .multidisciplinary import read_evidence, couple_segments

MODELS={'ducted_fan':DuctedFanInput,'vortex_lift':VortexLiftInput,'mass_cg':MassCgInput,
        'control_allocation':ControlAllocationInput,'propulsion_network':NetworkInput,'mission':NetworkMissionInput}
FUNCTIONS={'ducted_fan':ducted_fan,'vortex_lift':vortex_lift,'mass_cg':mass_cg,
           'control_allocation':control_allocation,'propulsion_network':propulsion_network}


class PhysicsInput(Strict):
    method: str = Field(min_length=1,max_length=80)
    parameters: dict


def _native_mass(owner,ref):
    receipt=read_evidence(owner,ref,'comp_mass'); data=receipt['data']
    if data['length_unit']!='m' or not data.get('mass_properties'): raise ValueError('Native mass requires verified SI MassProps')
    props=data['mass_properties']; inertia=props['inertia_kg_length2']
    raw=np.array([[inertia['Ixx'],-inertia['Ixy'],-inertia['Ixz']],[-inertia['Ixy'],inertia['Iyy'],-inertia['Iyz']],[-inertia['Ixz'],-inertia['Iyz'],inertia['Izz']]])
    rotation=np.diag([-1,1,-1])
    item=MassItem(id='native_comp_mass',category='structure',mass_kg=props['mass_kg'],
        cg_xyz_m=(rotation@np.asarray(props['cg'])).tolist(),inertia_cg_kg_m2=(rotation@raw@rotation).tolist(),
        method='native_comp_mass',source=ref)
    return receipt['snapshot_sha256'],item


def native_mission(owner,args):
    if not args.snapshot_sha256: raise ValueError('Native task closure requires a frozen snapshot_ref')
    resolved=args.model_copy(deep=True); pairs=[]
    for segment in resolved.mission.segments:
        if segment.mode in {'hover','vertical_climb'}:
            raise ValueError('Native rotor task closure requires dedicated native rotor performance evidence')
        if segment.mode not in {'wing_cruise','wing_climb','wing_loiter','dash_supersonic','maneuver'}: continue
        model=resolved.segment_models[segment.id]
        if model.polar is not None or model.cd0 is not None or model.induced_k is not None:
            raise ValueError('Native task closure cannot mix supplied drag models with native aerodynamic evidence')
        if model.aero_evidence is None: raise ValueError('Every native wing segment requires native aerodynamic evidence')
        if segment.altitude_end_m not in (None,segment.altitude_start_m) or segment.climb_rate_mps:
            raise ValueError('Split altitude-changing native wing conditions before coupling')
        from app.agent3.atmosphere import standard_atmosphere
        speed=segment.speed_mps or segment.mach*standard_atmosphere(segment.altitude_start_m)['sound_speed_mps']
        legacy=Segment(name=segment.id,mode='wing',duration_s=segment.duration_s or segment.distance_m/speed,
            altitude_m=segment.altitude_start_m,speed_mps=speed,load_factor=segment.load_factor,
            propulsion_ref='coupling_only',wing_area_m2=model.wing_area_m2,aero_evidence=model.aero_evidence,source=model.source)
        pairs.append((model,legacy))
    if not pairs: raise ValueError('Native rotor-only closure requires dedicated native rotor performance evidence; use screening for 1D momentum')
    def load(ref,kind):
        receipt=read_evidence(owner,ref,kind)
        if receipt['snapshot_sha256']!=args.snapshot_sha256: raise ValueError('Native mission evidence differs from frozen snapshot')
        return receipt
    provenance=couple_segments([legacy for _,legacy in pairs],load)
    for model,legacy in pairs:
        model.polar=legacy.polar; model.cd0=None; model.induced_k=None; model.aero_evidence=None; model.source=legacy.source
    return resolved,provenance


def execute(owner,args):
    method=args.method.removeprefix('physics.')
    if method=='contract':
        name=args.parameters.get('capability','').removeprefix('physics.')
        if name not in MODELS: return {'capabilities':list(MODELS),'usage':'contract parameters={capability,field?}'}
        schema=MODELS[name].model_json_schema(); field=args.parameters.get('field')
        return {'capability':'physics.'+name,'schema':schema if field is None else schema['properties'][field],
                'context':'Optional parameters.snapshot_ref binds owned frozen bytes; native mission requires it.'}
    if method not in MODELS: raise ValueError('Unknown physics method; query physics contract')
    payload=dict(args.parameters); ref=payload.pop('snapshot_ref',None)
    if ref:
        snapshot=owner.project_snapshot(ref)
        if hashlib.sha256(owner.state.artifacts.read_bytes(snapshot.content_hash)).hexdigest()!=snapshot.content_hash:
            raise ValueError('Frozen physics input hash differs')
        if payload.get('snapshot_sha256') not in (None,snapshot.content_hash): raise ValueError('Physics snapshot hash differs')
        payload['snapshot_sha256']=snapshot.content_hash
    elif payload.get('snapshot_sha256'):
        raise ValueError('Bind snapshot_ref rather than supplying an unverified snapshot SHA')
    native=None
    if method=='mass_cg':
        if any(i.get('method')=='native_comp_mass' for i in payload.get('model',{}).get('items',[])):
            raise ValueError('Native mass items must come from owned native_mass_ref, not supplied values')
        if payload.get('native_mass_ref'):
            sha,native=_native_mass(owner,payload['native_mass_ref'])
            if payload.get('snapshot_sha256') not in (None,sha): raise ValueError('Native mass and geometry snapshots differ')
            payload['snapshot_sha256']=sha
    if method=='mass_cg' and payload.get('model',{}).get('snapshot_sha256') not in (None,payload.get('snapshot_sha256')):
        raise ValueError('Mass model snapshot requires matching owned frozen context')
    parsed=MODELS[method].model_validate(payload)
    provenance=[]
    if method=='mission':
        if parsed.stage=='native':
            from app.agent3.vision_gate import require_visual_ready
            require_visual_ready(owner.runtime,owner.project_id,parsed.snapshot_sha256)
            parsed,provenance=native_mission(owner,parsed)
        result=close_network_mission(parsed,native_verified=parsed.stage=='native')
        result['native_coupling']=provenance
    else:
        result=mass_cg(parsed,native) if method=='mass_cg' else FUNCTIONS[method](parsed)
    if 'evidence_item' in result:
        task=getattr(owner.runtime,'tasks',None)
        task=task.current(owner.runtime._thread_id) if task and getattr(owner.runtime,'_thread_id',None) else None
        if task and task.get('locked_packs'):
            from app.engineering.pack_loader import load_registry
            from app.engineering.validity import ValidityEngine
            from app.engineering.domain.evidence import EvidenceItem
            packs=load_registry(); packs.verify_locks(task['locked_packs'])
            result['evidence_item']=ValidityEngine(packs.load([p['id'] for p in task['locked_packs']])).assess(EvidenceItem.model_validate(result['evidence_item'])).model_dump(mode='json')
    artifact=owner.save('engineering_physics_json',json.dumps(result,allow_nan=False).encode(),
        {'capability':'physics.'+method,'snapshot_sha256':parsed.snapshot_sha256,'native_coupling':provenance},ref)
    return {**result,'artifact_ref':artifact.id,'artifact_sha256':artifact.content_hash}
