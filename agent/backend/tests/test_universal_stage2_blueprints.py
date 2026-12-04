"""Declarative reference topology is not a classified performance benchmark."""
import json
import base64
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
    assert 'tilt_kinematics@1.1.0' in str(error.value) and 'wing_body_blending@1.1.0' in str(error.value)


def test_cross_configuration_geometry_only_native_reopen_matrix(tmp_path, monkeypatch):
    root=Path(__file__).resolve().parents[3]
    fixtures=root/'agent/evals/fixtures/stage2'
    matrix=json.loads((fixtures/'geometry_matrix.json').read_text())
    packs=load_registry()
    work=tmp_path/'native';work.mkdir()
    common=root/'web/frontend/scripts/e2e/fixtures/stage1/common.py'
    (work/'common.py').write_text(common.read_text())
    builder=(fixtures/'build_geometry.py').read_text()
    # Strong guard: a fresh trait-only registry must work even if every Blueprint read fails.
    original_text, original_bytes = Path.read_text, Path.read_bytes
    def deny_text(path, *args, **kwargs):
        if path.parent.name == 'blueprints' and path.suffix == '.yaml':
            raise AssertionError('Free combination read a Blueprint skeleton')
        return original_text(path, *args, **kwargs)
    def deny_bytes(path, *args, **kwargs):
        if path.parent.name == 'blueprints' and path.suffix == '.yaml':
            raise AssertionError('Free combination read a Blueprint skeleton')
        return original_bytes(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', deny_text)
    monkeypatch.setattr(Path, 'read_bytes', deny_bytes)
    free_packs=registry_class()(pack_root(),builtin_capabilities(),include_blueprints=False)
    free_config=next(c for c in matrix if c['id']=='free-combination')
    free_composition=free_packs.compose(free_config['traits'])
    with pytest.raises(AssertionError,match='Blueprint skeleton'):
        (pack_root()/'blueprints/conventional-fixed-wing.yaml').read_text()
    for index,config in enumerate(matrix):
        skeleton={'parts':config['parts']} if 'parts' in config else packs.blueprints[config['id']]['topology_skeleton']
        parts=skeleton['parts']
        code='config='+repr(config)+'\nparts='+repr(parts)+'\njoints='+repr(skeleton.get('joints',[]))+'\n'+builder
        if skeleton.get('joints'):
            # Actual native negative: miswired assembly retains its declaration but is parented outside the HINGE.
            code += '''
record = next(iter(metrics['poses'].values()))
child, child_geom = next(iter(record['children'].items()))
original_parent = vsp.GetGeomParent(child_geom)
original_relative = {axis+suffix: vk._get(child_geom, axis+suffix, 'XForm') for axis in 'XYZ' for suffix in ('_Rel_Location', '_Rel_Rotation')}
vsp.SetGeomParent(child_geom, vsp.GetGeomParent(record['geom_id']))
vsp.Update()
metrics['negative_actual_parent'] = vsp.GetGeomParent(child_geom)
negative_poses = []
for pose, angle in record['poses_deg'].items():
    vk._set(record['geom_id'], 'JointRotate', 'Hinge', angle)
    negative_poses.append({'angle_deg': angle, 'children': {child: native_pose(child_geom)}})
metrics['negative_joint_following'] = {'layout': 'tilting', 'joints': [{'id': 'disconnected_native_child', 'axis': record['axis'], 'children': [child], 'poses': negative_poses}]}
vk._set(record['geom_id'], 'JointRotate', 'Hinge', 0)
vsp.SetGeomParent(child_geom, original_parent)
for parameter, value in original_relative.items():
    vk._set(child_geom, parameter, 'XForm', value)
vsp.Update()
finish(config['id'], metrics)
'''
        (work/f'case{index:02}.py').write_text(code)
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
        composition=free_composition if config['id']=='free-combination' else packs.load([config['id']])
        skeleton={'parts':config['parts']} if 'parts' in config else packs.blueprints[config['id']]['topology_skeleton']
        assert_declared_native(config,skeleton,report)
        if metrics.get('negative_joint_following'):
            from app.engineering.trait_checks import run_checks
            failed=run_checks(packs.compose(['tilt_kinematics']),{'tilt_kinematics':metrics['negative_joint_following']})
            assert failed[0]['status']=='failed' and 'did not follow' in failed[0]['errors'][0]
        for joint_id, record in report['first']['poses'].items():
            from app.engineering.trait_checks import run_checks
            parameters={'layout':'tilting','joints':[{'id':joint_id,'axis':record['axis'],
                'children':list(record['children']), 'poses':[{'angle_deg':record['poses_deg'][pose],
                'children':{child:{k:v for k,v in data.items() if k!='rotation_deg'} for child,data in children.items()}}
                for pose,children in record['readbacks'].items()]}]}
            checked=run_checks(packs.compose(['tilt_kinematics']),{'tilt_kinematics':parameters})
            assert checked[0]['status']=='verified',checked
        active={pin['id'] for pin in composition['locked_packs']}
        trait_parameters={}
        if 'wing_body_blending' in active:
            trait_parameters['wing_body_blending']={'memberships':metrics['sets'],
                'wings':[{'geom_id':metrics['ids'][p['id']],'blend_entity_ids':[]} for p in skeleton['parts'] if p['vsp_geom_type']=='WING']}
        if 'tilt_kinematics' in active:
            trait_parameters['tilt_kinematics']=parameters if report['first']['poses'] else {'layout':'fixed'}
        item=ValidityEngine(composition).assess(EvidenceItem(item_id='native_geometry',kind='geometry_audit',method='native_reopen',
            snapshot_sha256=report['sha256'],trait_parameters=trait_parameters,
            validity=ItemValidity(fidelity='native_reopen_verified',validity_domain={'scope':'public proportions and legal native geometry sets'},convergence_status='not_applicable')))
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
        evidence=[{k:r[k] for k in ('sha256','external_requests','first','second')}|{'case':r['check']['case'],'metrics':r['check']['metrics']} for r in reports]
        path=Path(os.environ['WEBVSP_STAGE2_EVIDENCE'])
        frozen=path.with_suffix('');frozen.mkdir(exist_ok=True)
        for record, report in zip(evidence,reports):
            model=frozen/(record['sha256']+'.vsp3')
            model.write_bytes(base64.b64decode(report['b64']))
            record['frozen_model_path']=str(model)
        path.write_text(json.dumps(evidence,indent=2)+'\n')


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


def assert_declared_native(config, skeleton, report):
    """Independent declaration -> each reopened engine; never just reopen equality."""
    parts=skeleton['parts']
    metrics=report['check']['metrics']
    for run in ('first','second'):
        native=report[run]
        by_name={g['name']:g for g in native['geometries']}
        assert set(by_name)=={p['id'] for p in parts}
        assert len({g['id'] for g in by_name.values()})==len(parts)
        sets={row['name']:set(row['geometry_ids']) for row in native['named_sets']}
        for role in ('thin_lifting','thick_body','propulsor','internal_non_aero'):
            expected={by_name[p['id']]['id'] for p in parts if p['aero_set_role']==role}
            assert sets.get('stage2_'+role,set())==expected
        for part in parts:
            g=by_name[part['id']]
            assert {'PROPELLER':'PROP'}.get(g['type'].upper(),g['type'].upper())==part['vsp_geom_type']
            expected_parent=by_name[part['parent_id']]['id'] if part.get('parent_id') else 'NONE'
            assert (g.get('parent') or 'NONE')==expected_parent
            def val(name,group):
                return next(p['value'] for p in g['native_parameters'] if p['name']==name and p['group']==group)
            if part['vsp_geom_type']=='WING':
                vertical=part.get('orientation')=='vertical' or part['role']=='vertical_tail'
                assert val('X_Rel_Rotation','XForm')==pytest.approx(90 if vertical else 0)
                assert val('Sym_Planar_Flag','Sym')==(0 if vertical else 2)
                assert val('TotalSpan','WingGeom')==pytest.approx(config['span_m']*part.get('span_scale',1.))
                assert val('TotalArea','WingGeom')==pytest.approx(config['area_m2']*part.get('area_scale',1.))
                assert len(g['subsurfaces'])==len(part.get('controls',[]))
            if part['vsp_geom_type']=='PROP':
                if part['id'] in metrics['rotors']:
                    rotor=metrics['rotors'][part['id']]
                    assert rotor['duct_id']==part['parent_id']
                    duct=by_name[part['parent_id']]
                    amin=next(p['value'] for p in duct['native_parameters'] if p['name']=='Amin' and p['group']=='Design')
                    assert (2*math.sqrt(amin/math.pi)-val('Diameter','Design'))/2==pytest.approx(.03,abs=1e-8)
                    assert val('Y_Rel_Rotation','XForm')==pytest.approx(0)
                else:
                    assert val('Diameter','Design')==pytest.approx(.8)
                    assert val('Y_Rel_Rotation','XForm')==pytest.approx(-90 if part.get('orientation')=='lift' else 0)
                    assert [val(a+'_Rel_Location','XForm') for a in 'XYZ']==pytest.approx(part.get('position_m',[0,0,0]))
            if part['vsp_geom_type']=='FUSELAGE':
                assert val('Length','Design')==pytest.approx(config['length_m'])
        for joint in skeleton.get('joints',[]):
            key=joint['node_id']
            record=native['poses'][key]
            assert record['axis']==joint['axis'] and record['poses_deg']==joint['poses_deg']
            assert set(record['readbacks'])==set(joint['poses_deg'])
            first_pose=next(iter(record['readbacks'].values()))
            for pose,angle in joint['poses_deg'].items():
                for child,readback in record['readbacks'][pose].items():
                    construction=metrics['poses'][key]['readbacks'][pose][child]
                    for field in ('position_m','rotation_deg','direction'):
                        assert readback[field]==pytest.approx(construction[field],abs=1e-7)
                    # The declared axis, rather than the construction receipt, predicts direction.
                    expected=rotate_vector([1.,0.,0.],joint['axis'],angle)
                    assert readback['direction']==pytest.approx(expected,abs=1e-7)
                    joint_part=next(p for p in parts if p['id']==key)
                    pivot=joint_part.get('position_m',[0,0,0])
                    child_part=next(p for p in parts if p['id']==child)
                    local=child_part.get('position_m',[0,0,0])
                    if child in metrics['rotors']:
                        rotor=metrics['rotors'][child]
                        duct_part=next(p for p in parts if p['id']==rotor['duct_id'])
                        local=[a+b for a,b in zip(duct_part.get('position_m',[0,0,0]),[rotor['axial_location'],0,0])]
                        duct_read=record['readbacks'][pose][rotor['duct_id']]
                        offset=[a-b for a,b in zip(readback['position_m'],duct_read['position_m'])]
                        assert offset==pytest.approx([rotor['axial_location']*a for a in expected],abs=1e-7)
                    expected_position=[a+b for a,b in zip(pivot,rotate_vector(local,joint['axis'],angle))]
                    assert readback['position_m']==pytest.approx(expected_position,abs=1e-7)
                    if 'clearance_m' in readback:
                        assert readback['clearance_m']==pytest.approx(.03,abs=1e-8)
                    if angle!=next(iter(joint['poses_deg'].values())):
                        assert any(abs(a-b)>1e-6 for a,b in zip(readback['direction'],first_pose[child]['direction']))
        if config.get('blueprint_reads')==0:
            assert metrics['blueprint_reads']==0 and len(config['traits'])>=2


def rotate_vector(vector,axis,angle):
    """Rodrigues rotation from the declared kinematic axis, independent of native Euler reads."""
    unit=[float(a==axis) for a in 'xyz']
    c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
    dot=sum(a*b for a,b in zip(vector,unit))
    cross=[unit[1]*vector[2]-unit[2]*vector[1],unit[2]*vector[0]-unit[0]*vector[2],unit[0]*vector[1]-unit[1]*vector[0]]
    return [v*c+x*s+u*dot*(1-c) for v,x,u in zip(vector,cross,unit)]
