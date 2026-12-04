"""Project-scoped physics dispatch; native references resolve before any integration."""
import json
import hashlib
from copy import deepcopy
import numpy as np
from pydantic import Field, field_validator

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

    @field_validator('parameters', mode='before')
    @classmethod
    def parse_parameters_object(cls, value):
        # Some providers stringify a free-form object argument. Accept the
        # JSON object form rather than burning retries on a transport quirk;
        # the published schema remains an object and the decoded value still
        # passes the same strict method contract below.
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError as error:
                raise ValueError('parameters must be a JSON object, not a string') from error
        if not isinstance(value, dict):
            raise ValueError('parameters must be a JSON object')
        return value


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


def _contract(name, field):
    schema = MODELS[name].model_json_schema()
    if field is None:
        return schema
    selected = schema
    for name in field.split('.'):
        if selected.get('type') == 'array':
            selected = selected['items']
        if '$ref' in selected:
            selected = schema['$defs'][selected['$ref'].split('/')[-1]]
        if 'anyOf' in selected:
            selected = next(item for item in selected['anyOf'] if item.get('type') != 'null')
            if '$ref' in selected:
                selected = schema['$defs'][selected['$ref'].split('/')[-1]]
        if name == 'items' and selected.get('type') != 'array':
            continue
        selected = selected.get('properties', {}).get(name)
        if selected is None:
            raise ValueError('Unknown contract field; query its parent field first')
    needed = {}
    def references(node):
        if isinstance(node, dict):
            if '$ref' in node:
                key = node['$ref'].split('/')[-1]
                if key not in needed:
                    needed[key] = schema['$defs'][key]
                    references(needed[key])
            for child in node.values():
                references(child)
        elif isinstance(node, list):
            for child in node:
                references(child)
    references(selected)
    return {**selected, **({'$defs': needed} if needed else {})}


def _task_context(owner):
    tasks = getattr(owner.runtime, 'tasks', None)
    thread_id = getattr(owner.runtime, '_thread_id', None)
    return tasks.current(thread_id) if tasks and thread_id else None


def _mission_inputs(owner, parsed, task, requested):
    from app.agent3.prior_knowledge import lookup_verified
    from app.engineering.prior_adoption import PriorAdoptionError, input_ledger, resolve_bindings

    ledger = input_ledger(requested)
    if parsed.prior_bindings:
        checkpoint = (task or {}).get('checkpoint') or {}
        expected = checkpoint.get('snapshot_sha256')
        if expected is not None and expected != parsed.snapshot_sha256:
            raise PriorAdoptionError('PRIOR_SNAPSHOT_MISMATCH', 'snapshot_ref',
                                     'Prior adoption differs from the active task snapshot.',
                                     'Bind the current task snapshot_ref and recompute with matching evidence.')
        for index, binding in enumerate(parsed.prior_bindings):
            override = binding.override
            if override and override.previous_artifact_ref:
                from app.agent3.engineering.contracts import ScopeError
                try:
                    previous = owner.project_artifact(override.previous_artifact_ref, 'engineering_physics_json')
                except ScopeError as error:
                    raise PriorAdoptionError('PRIOR_ARTIFACT_SCOPE', f'prior_bindings[{index}].override.previous_artifact_ref',
                                             'The prior computation is unavailable in this project.',
                                             'Use a same-project engineering_physics_json artifact_ref.') from error
                raw = owner.state.artifacts.read_bytes(previous.content_hash)
                old = json.loads(raw)
                if hashlib.sha256(raw).hexdigest() != previous.content_hash or old.get('context', {}).get('snapshot_sha256') != parsed.snapshot_sha256:
                    raise PriorAdoptionError('PRIOR_PREVIOUS_CONTEXT_MISMATCH', f'prior_bindings[{index}].override.previous_artifact_ref',
                                             'The previous computation has different frozen context or content.',
                                             'Use a same-project computation from this snapshot, or provide a fresh user input without reusing its evidence.')
    resolved, records, missing, conflicts = resolve_bindings(
        parsed, lambda card_id: lookup_verified(owner.runtime.store, card_id), ledger)
    return resolved, ledger, records, missing, conflicts


def execute(owner,args):
    method=args.method.removeprefix('physics.')
    if method=='contract':
        name=args.parameters.get('capability','').removeprefix('physics.')
        if name not in MODELS: return {'capabilities':list(MODELS),'usage':'contract parameters={capability,field?}'}
        field=args.parameters.get('field')
        return {'capability':'physics.'+name,'field':field,'schema':_contract(name, field),
                'context':'Optional parameters.snapshot_ref binds owned frozen bytes; native mission requires it. Query nested fields with dotted names.'}
    if method not in MODELS: raise ValueError('Unknown physics method; query physics contract')
    payload=dict(args.parameters); ref=payload.pop('snapshot_ref',None)
    from app.agent3.model_tools import _coerce_wire_arguments
    payload=_coerce_wire_arguments(MODELS[method].model_json_schema(), payload)
    def invalid_snapshot(reason):
        if method=='mission' and payload.get('prior_bindings'):
            from app.engineering.prior_adoption import PriorAdoptionError
            raise PriorAdoptionError('PRIOR_SNAPSHOT_MISMATCH','snapshot_ref',reason,
                                     'Bind the current owned snapshot_ref with its matching SHA and native evidence.')
        raise ValueError(reason)
    if ref:
        from app.agent3.engineering.contracts import ScopeError
        try:
            snapshot=owner.project_snapshot(ref)
        except ScopeError as error:
            if method=='mission' and payload.get('prior_bindings'):
                from app.engineering.prior_adoption import PriorAdoptionError
                raise PriorAdoptionError('PRIOR_CONTEXT_SCOPE','snapshot_ref',
                                         'The frozen snapshot is unavailable in this project.',
                                         'Use the current same-project snapshot_ref.') from error
            raise
        if hashlib.sha256(owner.state.artifacts.read_bytes(snapshot.content_hash)).hexdigest()!=snapshot.content_hash:
            invalid_snapshot('Frozen physics input hash differs')
        if payload.get('snapshot_sha256') not in (None,snapshot.content_hash): invalid_snapshot('Physics snapshot hash differs')
        payload['snapshot_sha256']=snapshot.content_hash
    elif payload.get('snapshot_sha256'):
        invalid_snapshot('Bind snapshot_ref rather than supplying an unverified snapshot SHA')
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
    task=_task_context(owner)
    composition=None
    if task and task.get('locked_packs'):
        from app.engineering.pack_loader import load_registry
        packs=load_registry(); packs.verify_locks(task['locked_packs'])
        composition=packs.load([p['id'] for p in task['locked_packs']])
        method_id={'vortex_lift':'polhamus_vortex_lift'}.get(method,method)
        unavailable=[entry for entry in composition['unavailable_methods'] if entry['method']==method_id]
        if unavailable:
            raise ValueError('PACK_METHOD_UNAVAILABLE: empty active applicability domain '+json.dumps(unavailable))
    if method=='mission':
        from app.engineering.prior_adoption import ledger_summary
        requested=parsed
        if parsed.stage=='native':
            from app.agent3.vision_gate import require_visual_ready
            require_visual_ready(owner.runtime,owner.project_id,parsed.snapshot_sha256)
            parsed,provenance=native_mission(owner,parsed)
        resolved,ledger,records,missing,conflicts=_mission_inputs(owner,parsed,task,requested)
        if resolved is None:
            result={'method':'physics.mission','stage':parsed.stage,'status':'prior_conflict' if conflicts else 'partial',
                    'validation_status':'unverified','certification_status':'unverified','integration_performed':False,
                    'converged':False,'missing':missing,'conflicts':conflicts,
                    'next_action':conflicts[0]['next_action'] if conflicts else missing[0]['next_action']}
        else:
            result=close_network_mission(resolved,native_verified=parsed.stage=='native')
            result.update(method='physics.mission',stage=parsed.stage,validation_status='native_coupled' if provenance else 'screening',
                          certification_status='unverified',integration_performed=True)
            result['battery_capacity_wh']={source.id: source.mass_kg * source.specific_energy_wh_kg * source.usable_fraction * (1-source.reserve_fraction)
                                           for source in resolved.network.sources if source.kind=='battery' and source.mass_kg is not None}
        if provenance:
            for native_record in provenance:
                model = parsed.segment_models[native_record['segment']]
                ledger.append({'parameter_path': f"segment_models.{native_record['segment']}.polar",
                               'classification':'native_evidence','value':[point.model_dump() for point in model.polar],
                               'artifacts':native_record['artifacts'],'snapshot_sha256':native_record['snapshot_sha256']})
            ledger.append({'parameter_path':'native_coupling','classification':'native_evidence','value':provenance})
        result.update(native_coupling=provenance, prior_provenance=records, input_ledger=ledger,
                      analysis_launches=0,analysis_usage_verified=True,python_executions=0,python_usage_verified=True,
                      solver_launches=0,solver_usage_verified=True,
                      ledger_summary=ledger_summary(ledger), requested_inputs=deepcopy(args.parameters),
                      resolved_inputs=resolved.model_dump(mode='json') if resolved is not None else None,
                      context={'project_id':owner.project_id,'thread_id':getattr(owner.runtime,'_thread_id',None),
                               'task_id':(task or {}).get('id'),'task_version':(task or {}).get('version'),
                               'locked_packs':(task or {}).get('locked_packs',[]),
                               'method_version':'physics.mission@1.1.0','snapshot_sha256':requested.snapshot_sha256,
                               'snapshot_ref':ref})
    else:
        result=mass_cg(parsed,native) if method=='mass_cg' else FUNCTIONS[method](parsed)
    if composition is not None:
        from app.engineering.validity import ValidityEngine
        from app.engineering.domain.evidence import EvidenceItem
        selected={pin['id'] for pin in task['locked_packs']}
        trait_parameters={}
        if method=='vortex_lift' and 'vortex_lift_delta' in selected:
            trait_parameters['vortex_lift_delta']={'selected':True,'physics_input':parsed.model_dump(mode='json')}
            for key in ('coefficient_source','speed_m_s','calibration'):
                value=parsed.model_dump(mode='json').get(key)
                if value is not None:
                    trait_parameters['vortex_lift_delta'][key]=value
        if method=='mission' and 'hybrid_energy_closure' in selected:
            from app.engineering.trait_checks import run_checks
            trait_parameters['hybrid_energy_closure']={'mission_input':(resolved or parsed).model_dump(mode='json')}
            result['trait_checks']=run_checks(composition,trait_parameters,kind='mission_closure')
        if 'evidence_item' in result:
            item=EvidenceItem.model_validate({**result['evidence_item'],'trait_parameters':trait_parameters})
            result['evidence_item']=ValidityEngine(composition).assess(item).model_dump(mode='json')
    artifact=owner.save('engineering_physics_json',json.dumps(result,allow_nan=False).encode(),
        {'capability':'physics.'+method,'snapshot_sha256':parsed.snapshot_sha256,'native_coupling':provenance,
         **({'context':result['context']} if method=='mission' else {})},ref)
    return {**result,'artifact_ref':artifact.id,'artifact_sha256':artifact.content_hash}
