"""Declarative reference topology is not a classified performance benchmark."""
import json
import math
from pathlib import Path
import itertools
import shutil
import os
import subprocess

import pytest

from app.engineering.pack_loader import load_registry,pack_root,registry_class
from app.engineering.capabilities import builtin_capabilities
from app.engineering.domain.topology import TopologyGraph
from app.engineering.domain.evidence import EvidenceBundle,EvidenceItem,ItemValidity
from app.engineering.validity import ValidityEngine

BLUEPRINTS={'conventional-fixed-wing','flying-wing-bwb','quadrotor-multirotor','lift-cruise-evtol',
    'vbot-ducted-vtol-like','f16-like','mirage2000-like','j20-like'}
REFERENCE={'vbot-ducted-vtol-like','f16-like','mirage2000-like','j20-like'}


def test_nine_traits_eight_blueprints_and_all_pairwise_compositions():
    registry=load_registry()
    assert len(registry.traits)==9 and set(registry.blueprints)==BLUEPRINTS
    for names in itertools.combinations(registry.traits,2):
        result=registry.compose(names)
        assert len(result['locked_packs'])==2
    for name,b in registry.blueprints.items():
        data=json.loads((pack_root()/'blueprints'/f'{name}.yaml').read_text())
        assert set(data)=={'id','version','traits','capabilities','topology_skeleton','eval_case'}
        TopologyGraph.model_validate({'locked_packs':[],**b['topology_skeleton']})
        result=registry.load([name]);registry.verify_locks(result['locked_packs'])
        assert name in {pin['id'] for pin in result['locked_packs']}
        for capability in b['capabilities']: assert registry.capabilities.require(capability)


def test_free_trait_combination_and_reference_validity_do_not_claim_performance():
    registry=load_registry()
    composition=registry.compose(['tilt_kinematics','low_observable_shaping','image_reference_alignment'])
    assert not composition.get('blueprint_id')
    engine=ValidityEngine(composition)
    item=EvidenceItem(item_id='native_outer_geometry',kind='geometry_audit',method='native_reopen',snapshot_sha256='a'*64,
        validity=ItemValidity(fidelity='native_reopen_verified',validity_domain={},convergence_status='not_applicable'))
    assessed=engine.assess(item)
    assert 'electromagnetic_RCS' in assessed.validity.missing_evidence
    assert 'continuous_swept_volume' in assessed.validity.missing_evidence
    assert assessed.validity.convergence_status=='not_applicable'
    for name in REFERENCE:
        blueprint=registry.blueprints[name]
        assert blueprint['eval_case'].startswith('universal-stage2-')
        # Skeleton carries roles and native IDs only, never an executable or an aero polar.
        encoded=json.dumps(blueprint['topology_skeleton'])
        assert all(word not in encoded for word in ('tsfc','cl_max','RCS','script','GeometryGraph'))


def test_conflicting_policy_still_reports_both_pack_versions(tmp_path):
    root=tmp_path/'packs';shutil.copytree(pack_root(),root,ignore=shutil.ignore_patterns('__pycache__'))
    path=root/'traits/tilt_kinematics/rules.yaml'
    path.write_text(json.dumps({'set_policy':{'same_wing':'split_between_sets'}}))
    with pytest.raises(ValueError,match='PACK_RULE_CONFLICT') as error:
        registry_class()(root,builtin_capabilities()).compose(['tilt_kinematics','wing_body_blending'])
    assert 'tilt_kinematics@1.0.0' in str(error.value) and 'wing_body_blending@1.0.0' in str(error.value)


def test_cross_configuration_geometry_only_native_reopen_matrix(tmp_path):
    root=Path(__file__).resolve().parents[3]
    fixtures=root/'agent/evals/fixtures/stage2'
    matrix=json.loads((fixtures/'geometry_matrix.json').read_text())
    packs=load_registry()
    work=tmp_path/'native';work.mkdir()
    common=root/'web/frontend/scripts/e2e/fixtures/stage1/common.py'
    (work/'common.py').write_text(common.read_text())
    builder=(fixtures/'build_geometry.py').read_text()
    free=packs.blueprints['conventional-fixed-wing']['topology_skeleton']['parts']
    packs.compose(['wing_body_blending','image_reference_alignment','hybrid_energy_closure'])
    for index,config in enumerate(matrix):
        parts=free if config['id']=='free-combination' else packs.blueprints[config['id']]['topology_skeleton']['parts']
        (work/f'case{index:02}.py').write_text('config='+repr(config)+'\nparts='+repr(parts)+'\n'+builder)
    env={**os.environ,'TMPDIR':'/tmp'};env.pop('WEBVSP_STAGE1_CASE',None)
    if not env.get('WEBVSP_TEST_CHROMIUM'):
        candidates=sorted((Path.home()/'.cache/ms-playwright').glob('chromium-*/chrome-linux*/chrome'))
        if candidates: env['WEBVSP_TEST_CHROMIUM']=str(candidates[-1])
    output=tmp_path/'stage2-native.json'
    result=subprocess.run(['node',str(root/'web/frontend/scripts/e2e/universal-stage1-native.mjs'),str(work),str(output)],
        env=env,capture_output=True,text=True,timeout=900)
    assert result.returncode==0,result.stdout+result.stderr
    reports=json.loads(output.read_text())
    assert {r['check']['case'] for r in reports}==BLUEPRINTS|{'free-combination'}
    for config,report in zip(matrix,reports):
        assert report['external_requests']==[] and len(report['sha256'])==64
        assert report['first']['named_sets']==report['second']['named_sets']
        metrics=report['check']['metrics'];groups=metrics['sets']
        composition=packs.compose(['wing_body_blending','image_reference_alignment','hybrid_energy_closure']) if config['id']=='free-combination' else packs.load([config['id']])
        item=ValidityEngine(composition).assess(EvidenceItem(item_id='native_geometry',kind='geometry_audit',method='native_reopen',
            snapshot_sha256=report['sha256'],validity=ItemValidity(fidelity='native_reopen_verified',validity_domain={'scope':'public proportions and legal native geometry sets'},convergence_status='not_applicable')))
        bundle=EvidenceBundle(bundle_id=config['id'],snapshot_sha256=report['sha256'],locked_packs=composition['locked_packs'],
            blueprint_id=None if config['id']=='free-combination' else config['id'],items=[item],
            unknowns=['native_aerodynamic_performance','installed_propulsion','RCS'],overall_confidence='L1_geometry')
        assert bundle.overall_confidence=='L1_geometry' and all(i.kind=='geometry_audit' for i in bundle.items)
        if config['id']=='j20-like': assert 'electromagnetic_RCS' in item.validity.missing_evidence

        assert metrics['scope']=='geometry_only'
        native={s['name']:s['geometry_ids'] for s in report['first']['named_sets']}
        for role,members in groups.items(): assert native.get('stage2_'+role,[])==sorted(members)
        assert not any(set(a)&set(b) for a,b in itertools.combinations(groups.values(),2))
        assert set(sum(groups.values(),[]))==set(metrics['ids'].values())
        ratios=metrics['ratios']
        if config['span_m']:
            assert ratios['span_m']==pytest.approx(config['span_m'],rel=1e-8)
            assert ratios['area_m2']==pytest.approx(config['area_m2'],rel=1e-8)
        if 'span_length' in ratios: assert ratios['span_length']==pytest.approx(config['span_m']/config['length_m'],rel=1e-8)
        if metrics['ducts']:
            assert metrics['tip_clearance_m']==pytest.approx(.03)
            assert metrics['ducts'][0]['sigma_geom']==pytest.approx(metrics['ducts'][0]['Ae']/metrics['ducts'][0]['Amin'])
            from app.engineering.physics import ducted_fan
            from app.engineering.physics_models import DuctedFanInput
            area=math.pi*metrics['rotor_diameter_m']**2/4
            sigma=metrics['ducts'][0]['Ae']/area
            physics=ducted_fan(DuctedFanInput(source='generic 100 N fixture on native geometry; no named aircraft performance',
                snapshot_sha256=report['sha256'],thrust_n=100.,density_kg_m3=1.225,disk_area_m2=area,
                sigma_duct=sigma,figure_of_merit=.8,tip_clearance_ratio=.01,clearance_loss_per_ratio=1.))
            assert physics['ideal_power_w']==pytest.approx(100*math.sqrt(100/(4*1.225*metrics['ducts'][0]['Ae'])))
            assert physics['evidence_item']['validity']['missing_evidence']
    # Optional local evidence export; the permanent report stores hashes/metrics, not full .vsp3 blobs.
    if os.environ.get('WEBVSP_STAGE2_EVIDENCE'):
        evidence=[{k:r[k] for k in ('sha256','external_requests')}|{'case':r['check']['case'],'metrics':r['check']['metrics']} for r in reports]
        Path(os.environ['WEBVSP_STAGE2_EVIDENCE']).write_text(json.dumps(evidence,indent=2)+'\n')


from tests.test_universal_slice_a_vision import service as service


def test_runtime_blueprint_and_trait_locks_survive_restart(service):
    from app.agent3.task_state import EngineeringTaskStore
    from app.agent3.tools_impl import build_registry
    from app.agent3.model_tools import resolve_call
    from app.agent3.models import ToolCall
    tasks=EngineeringTaskStore(service.runtime.store)
    task=tasks.ensure_task(service.runtime._thread_id,'p','Declarative reference lock fixture')
    registry=build_registry(service.runtime,'p')
    call=resolve_call(registry,ToolCall(name='knowledge',arguments={'action':'pack_load','name':'j20-like, hybrid_energy_closure'}))
    result=registry.execute(call,service.runtime._thread_id)
    assert result.ok,result.error
    resumed=EngineeringTaskStore(service.runtime.store).get(task['id'])
    pins=resumed['locked_packs']
    assert {'j20-like','hybrid_energy_closure'}<={p['id'] for p in pins}
    packs=load_registry();packs.verify_locks(pins)
    assert packs.load([p['id'] for p in pins])['locked_packs']==pins
