"""Data-only pack contracts and an untemplated native geometry/evidence replay."""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
from pydantic import ValidationError

from app.agent3.task_state import EngineeringTaskStore
from app.engineering.capabilities import builtin_capabilities
from app.engineering.domain.evidence import EvidenceBundle, EvidenceItem, ItemValidity
from app.engineering.domain.topology import TopologyGraph
from app.engineering.pack_loader import load_registry, pack_root, registry_class
from app.engineering.validity import ValidityEngine
from tests.test_universal_slice_a_vision import service as service


def clone_packs(tmp_path):
    root = tmp_path / 'packs'
    shutil.copytree(pack_root(), root, ignore=shutil.ignore_patterns('__pycache__'))
    return root


def change(root, name, file, fn):
    path = root / 'traits' / name / file
    value = json.loads(path.read_text())
    fn(value)
    path.write_text(json.dumps(value))


def test_pack_safety_capability_dependency_and_version(tmp_path):
    root = clone_packs(tmp_path)
    path = root / 'traits/wing_body_blending/unsafe.py'
    path.write_text('raise RuntimeError("must never execute")')
    with pytest.raises(ValueError, match='PACK_EXECUTABLE_REJECTED'):
        registry_class()(root, builtin_capabilities())
    path.unlink()
    change(root, 'wing_body_blending', 'pack.yaml', lambda p: p['required_capabilities'].update({'physics.nonexistent':'1.0.0'}))
    with pytest.raises(ValueError, match='PACK_CAPABILITY_MISSING'):
        registry_class()(root, builtin_capabilities())


def test_set_policy_and_numeric_conflicts_name_both_pack_versions(tmp_path):
    root = clone_packs(tmp_path)
    change(root, 'image_reference_alignment', 'rules.yaml', lambda p: p.update(set_policy={'same_wing':'split_between_sets'}))
    with pytest.raises(ValueError, match='PACK_RULE_CONFLICT') as exc:
        registry_class()(root, builtin_capabilities()).compose(['image_reference_alignment','wing_body_blending'])
    assert 'image_reference_alignment@1.1.0' in str(exc.value)
    assert 'wing_body_blending@1.1.0' in str(exc.value)
    change(root, 'image_reference_alignment', 'rules.yaml', lambda p: p.pop('set_policy'))
    change(root, 'wing_body_blending', 'rules.yaml', lambda p: p.update(numeric_bounds={'visual_iterations':[4,5]}))
    with pytest.raises(ValueError, match='PACK_RULE_CONFLICT'):
        registry_class()(root, builtin_capabilities()).compose(['image_reference_alignment','wing_body_blending'])


def test_validity_domains_take_intersection_and_empty_domain_is_explicit(tmp_path):
    root = clone_packs(tmp_path)
    # A synthetic finite interval tests merge mechanics. The shipped area-rule
    # policy no longer invents a universal upper-Mach calibration boundary.
    change(root, 'supersonic_area_rule', 'validity.yaml', lambda rows: rows.append({
        'id':'synthetic_wave_interval','kind':'wave_drag','domains':{'mach':[1.2,5.]},'missing':[]}))
    rule = {'id':'lower_mach','kind':'wave_drag','domains':{'mach':[1.5,3.]},'missing':[]}
    path=root/'traits/wing_body_blending/validity.yaml'
    path.write_text(json.dumps([rule]))
    packs=registry_class()(root,builtin_capabilities())
    merged=packs.compose(['wing_body_blending','supersonic_area_rule'])
    assert merged['validity_domains']['wave_drag.mach']==[1.5,3.]
    rule['domains']['mach']=[6.,7.]
    path.write_text(json.dumps([rule]))
    merged=registry_class()(root,builtin_capabilities()).compose(['wing_body_blending','supersonic_area_rule'])
    assert merged['validity_domains']['wave_drag.mach'] is None
    assert merged['unavailable_methods'][0]['sources']==['supersonic_area_rule@1.1.0','wing_body_blending@1.1.0']


def test_task_pins_survive_checkpoint_restart_and_reject_changed_pack(service, tmp_path):
    tasks=EngineeringTaskStore(service.runtime.store)
    task=tasks.ensure_task(service.runtime._thread_id,'p','Compose a new concept')
    packs=load_registry()
    composed=packs.compose(['wing_body_blending','image_reference_alignment'])
    task=tasks.lock_packs(task['id'],composed['locked_packs'])
    tasks.update(task['id'],checkpoint={'stage':'geometry','snapshot_sha256':'a'*64})
    resumed=EngineeringTaskStore(service.runtime.store).get(task['id'])
    assert resumed['locked_packs']==composed['locked_packs']
    packs.verify_locks(resumed['locked_packs'])
    root=clone_packs(tmp_path)
    (root/'traits/wing_body_blending/guidance.md').write_text('Changed guidance')
    with pytest.raises(ValueError,match='PACK_LOCK_MISMATCH'):
        registry_class()(root,builtin_capabilities()).verify_locks(resumed['locked_packs'])


def test_evaluation_digest_and_freeze_include_pack_data(tmp_path):
    module_path=Path(__file__).resolve().parents[2]/'evals/evaluation_source.py'
    spec=importlib.util.spec_from_file_location('slice_b_evaluation_source',module_path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    for directory in ('agent/backend/app','agent/skills','agent/packs'):
        (tmp_path/directory).mkdir(parents=True)
    (tmp_path/'.eval-revision').write_text('fixture')
    path=tmp_path/'agent/packs/pack.yaml';path.write_text('{}')
    before=module.source_digest(tmp_path)
    frozen=module.freeze_source(tmp_path)
    try:
        path.write_text('{"changed":true}')
        assert module.source_digest(tmp_path)!=before
        assert module.source_digest(frozen)==before
        assert (frozen/'agent/packs/pack.yaml').read_text()=='{}'
    finally:
        shutil.rmtree(frozen)


def test_topology_reference_and_parent_cycle_rejection():
    part={'id':'body','role':'body_fuselage','vsp_geom_type':'FUSELAGE','aero_set_role':'thick_body'}
    with pytest.raises(ValidationError,match='unknown parent'):
        TopologyGraph(locked_packs=[],parts=[{**part,'parent_id':'missing'}])
    with pytest.raises(ValidationError,match='cycle'):
        TopologyGraph(locked_packs=[],parts=[{**part,'parent_id':'body'}])
    with pytest.raises(ValidationError,match='unknown part'):
        TopologyGraph(locked_packs=[],parts=[part],joints=[{'node_id':'missing','axis':'y','poses_deg':{'hover':90.}}])


def test_zero_blueprint_composition_native_freeze_and_per_item_evidence(service,tmp_path):
    packs=load_registry()
    composed=packs.compose(['wing_body_blending','image_reference_alignment'])
    assert 'blueprint_id' not in composed and composed['locked_packs']
    request=tmp_path/'input.json';request.write_text(json.dumps({'span':5.2,'chord':.7,'body_length':3.4}))
    output=tmp_path/'output.json'
    root=Path(__file__).resolve().parents[3]
    env=dict(os.environ)
    if not env.get('WEBVSP_TEST_CHROMIUM'):
        candidates=sorted((Path.home()/'.cache/ms-playwright').glob('chromium-*/chrome-linux*/chrome'))
        if candidates:env['WEBVSP_TEST_CHROMIUM']=str(candidates[-1])
    result=subprocess.run(['node',str(root/'web/frontend/scripts/e2e/universal-slice-a-vision.mjs'),str(request),str(output)],env=env,capture_output=True,text=True,timeout=150)
    assert result.returncode==0,result.stdout+result.stderr
    replay=json.loads(output.read_text())
    built,reopened=replay['built'],replay['reopened']
    sha=hashlib.sha256(base64.b64decode(built['snapshot'])).hexdigest()
    assert sha==built['sha256']
    assert {g['id'] for g in built['geometry']}=={g['id'] for g in reopened['geometry']}
    graph=TopologyGraph(locked_packs=composed['locked_packs'],snapshot_sha256=sha,parts=[{
        'id':str(i),'role':'lifting_surface' if g['type'].upper()=='WING' else 'body_fuselage',
        'vsp_geom_type':g['type'],'geom_id':g['id'],
        'aero_set_role':'thin_lifting' if g['type'].upper()=='WING' else 'thick_body',
    } for i,g in enumerate(reopened['geometry'])])
    assert graph.blueprint_id is None and len(graph.parts)==2
    engine=ValidityEngine(composed)
    def item(key,kind,fidelity,status):
        return EvidenceItem(item_id=key,kind=kind,method='native_reopen' if kind=='geometry_audit' else 'assumed',snapshot_sha256=sha,
            validity=ItemValidity(fidelity=fidelity,validity_domain={},convergence_status=status))
    geometry=engine.assess(item('geometry','geometry_audit','native_reopen_verified','not_applicable'))
    visual=engine.assess(item('visual','visual_alignment','unscaled_concept','not_applicable'))
    aero=engine.assess(item('aero','aero_sweep','analytical_polar','unconverged'))
    bundle=EvidenceBundle(bundle_id='new-concept',snapshot_sha256=sha,locked_packs=composed['locked_packs'],
        items=[geometry,visual,aero],overall_confidence='L1_geometry')
    assert 'aerodynamics' in bundle.items[1].validity.missing_evidence
    assert bundle.items[2].validity.convergence_status=='unconverged'
    assert bundle.items[0].validity.fidelity=='native_reopen_verified'


@pytest.mark.parametrize('names', ['wing_body_blending,image_reference_alignment',
                                  'wing_body_blending, image_reference_alignment'])
def test_public_knowledge_pack_binding_and_resumed_lock_guard(service, monkeypatch, tmp_path, names):
    from app.agent3.tools_impl import build_registry
    from app.agent3.model_tools import resolve_call
    from app.agent3.models import ToolCall
    service.runtime.tasks = EngineeringTaskStore(service.runtime.store)
    task = service.runtime.tasks.ensure_task(service.runtime._thread_id, 'p', 'Runtime binding')
    registry = build_registry(service.runtime, 'p')
    call = resolve_call(registry, ToolCall(name='knowledge', arguments={
        'action':'pack_load','name':names}))
    result = registry.execute(call, service.runtime._thread_id)
    assert result.ok, result.error
    assert len(result.data['locked_packs']) == 2
    assert service.runtime.tasks.get(task['id'])['locked_packs'] == result.data['locked_packs']
    root = clone_packs(tmp_path)
    (root/'traits/wing_body_blending/guidance.md').write_text('Changed on disk')
    monkeypatch.setattr('app.engineering.pack_loader.load_registry', lambda: registry_class()(root, builtin_capabilities()))
    registry.apply_run_guard(service.runtime)
    call = resolve_call(registry, ToolCall(name='knowledge',arguments={'action':'pack_catalog'}))
    result = registry.execute(call, service.runtime._thread_id)
    assert not result.ok and result.data['code'] == 'PACK_LOCK_MISMATCH'


def test_yaml_duplicate_keys_and_executable_tags_are_rejected(tmp_path):
    root = clone_packs(tmp_path)
    path = root/'traits/image_reference_alignment/rules.yaml'
    for content in ['set_policy: {}\nset_policy: {}\n', '!!python/object/apply:os.system [false]']:
        path.write_text(content)
        with pytest.raises(ValueError, match='PACK_INVALID'):
            registry_class()(root, builtin_capabilities())
