"""Stage 1D: data-only semantics through actual evidence and provider consumers."""
from copy import deepcopy
import importlib.util
import itertools
import json
from pathlib import Path
import shutil

import pytest
from langchain_core.messages import ToolMessage

from app.agent3.evidence import ProjectEvidence
from app.engineering.capabilities import builtin_capabilities
from app.engineering.domain.evidence import EvidenceItem, ItemValidity
from app.engineering.domain.topology import TopologyGraph
from app.engineering.pack_loader import load_registry, pack_root, registry_class
from app.engineering.trait_checks import HANDLERS, run_checks
from app.engineering.validity import ValidityEngine
from tests.test_autodesign_stage1a_guidance import stage1a as stage1a, _call, _next_provider_messages
from tests.test_autodesign_stage1c_adoption import _parameters, _binding, _run, _saved


def mission(power=100.):
    p=_parameters()
    p['network']['sources'][0].update(mass_kg=1.,specific_energy_wh_kg=162.)
    p['segment_models']['load']['prescribed_shaft_power_w']=power
    return p


def poses(follow=True):
    return {'layout':'tilting','joints':[{'id':'native_hinge','axis':'y','children':['native_rotor'],'poses':[
        {'angle_deg':0.,'children':{'native_rotor':{'position_m':[1.,0.,0.],'direction':[1.,0.,0.],'clearance_m':.03}}},
        {'angle_deg':90.,'children':{'native_rotor':{'position_m':[0.,0.,-1.] if follow else [1.,0.,0.],
         'direction':[0.,0.,-1.] if follow else [1.,0.,0.],'clearance_m':.03}}}]}]}


def vortex():
    return {'selected':True,'coefficient_source':'user:synthetic calibration fixture; not literature',
            'physics_input':{'source':'synthetic calibration fixture','alpha_deg':10.,'sweep_deg':60.,
                             'k_p':2.,'k_v':1.,'max_valid_alpha_deg':15.,'mach':.2},
            'speed_m_s':30.,'calibration':{'source':'user:synthetic calibration fixture',
                                          'alpha_deg':[-15.,15.],'mach':[0.,.3],'speed_m_s':[10.,40.]}}


def samples():
    images={'absolute_dimensions_requested':True,'visual_iterations':2,'images':[
        {'id':'front','projection':'orthographic','confirmed':True,'scale_m_per_px':.01,
         'reference_id':'ruler','reference_length_m':1.,'source':'user:front','scale_source':'user:ruler'},
        {'id':'side','projection':'orthographic','confirmed':True,'scale_m_per_px':.02,
         'reference_id':'ruler','reference_length_m':1.,'source':'user:side','scale_source':'user:ruler'}]}
    conflicting=deepcopy(images);conflicting['images'][1]['reference_length_m']=2.
    duct={key:{'value':value,'source':'native:BOR geometry'} for key,value in [('A0_m2',2.),('Amin_m2',1.),('Ae_m2',1.5)]}
    cell=mission();cell['network']['sources'][0].pop('max_c_rate')
    over=vortex();over['speed_m_s']=50.
    return {
        'wing_body_blending':('geometry_audit',
            {'wings':[{'geom_id':'WING_A','blend_entity_ids':['blend_1']}],
             'memberships':{'thin_lifting':['WING_A','blend_1'],'thick_body':['body']}},
            {'wings':[{'geom_id':'WING_A','blend_entity_ids':['blend_1']}],
             'memberships':{'thin_lifting':['WING_A'],'thick_body':['blend_1']}}, 'verified','failed'),
        'image_reference_alignment':('visual_alignment',images,conflicting,'verified','pending'),
        'vtol_rotor_duct':('geometry_audit',duct,{**duct,'static_estimate_requested':True,
            'open_prop_static_curve_ref':'prior.uiuc.apce-10x5.2508.ct'},'verified','pending'),
        'tilt_kinematics':('geometry_audit',poses(),poses(False),'verified','failed'),
        'hybrid_energy_closure':('mission_closure',{'mission_input':mission()}, {'mission_input':cell},'verified','pending'),
        'relaxed_static_stability':('geometry_audit',{'purpose':'geometry_only'},
            {'purpose':'stability','pose':'cruise','evidence_level':'local_linear_trim',
             'closed_loop_safety_claim':True},'not_applicable','failed'),
        'vortex_lift_delta':('aero_sweep',vortex(),over,'verified','pending'),
        'supersonic_area_rule':('wave_drag',{'purpose':'wave_drag','method':'native_area_rule','mach':1.5,
            'area_distribution_ref':'area:fixture','wave_drag_ref':'wave:fixture'},
            {'purpose':'wave_drag','method':'native_area_rule','mach':1.05,'full_aircraft_performance_claim':True},'verified','failed'),
        'low_observable_shaping':('geometry_audit',{'public_sources':['https://example.org/public-outline'],
            'observable_features':['edge directions'],'electromagnetic_RCS':'unknown'},
            {'public_sources':['https://example.org/public-outline'],'rcs_m2':.1},'verified','failed'),
    }


@pytest.mark.parametrize('name',sorted(samples()))
def test_each_trait_positive_negative_and_real_project_evidence_consumer(name):
    packs=load_registry();composition=packs.compose([name])
    kind,positive,negative,good_status,bad_status=samples()[name]
    assert packs.traits[name]['version']=='1.1.0'
    assert packs.traits[name]['rules']
    assert len(list((pack_root()/'traits'/name).iterdir()))==6
    assert packs.traits[name]['checks'][0]['handler'] in HANDLERS
    for parameters,status in [(positive,good_status),(negative,bad_status)]:
        item=EvidenceItem(item_id='fixture',kind=kind,method='native_reopen',snapshot_sha256='a'*64,
            trait_parameters={name:parameters},validity=ItemValidity(fidelity='native_reopen_verified',
                validity_domain={},convergence_status='not_applicable'))
        bundle={'bundle_id':'fixture','snapshot_sha256':'a'*64,'locked_packs':composition['locked_packs'],
                'items':[item.model_dump(mode='json')],'overall_confidence':'L1_geometry'}
        # The report/Inspector implementation, with real lock validation and exact Pack Schema.
        result=ProjectEvidence().evidence_bundle('p',bundle,composition['locked_packs'])
        check=result['items'][0]['trait_checks'][0]
        assert check['status']==status,check
        assert check['pack_id']==name+'@1.1.0'
        if status=='pending':
            assert check['missing'] and check['pending_decisions']
        if status=='failed':
            assert result['items'][0]['validity']['out_of_domain_warnings']
    if name=='wing_body_blending':
        text=json.dumps(check)
        assert all(word in text for word in ('WING_A','blend_1','thin_lifting','thick_body'))
    with pytest.raises(ValueError,match='PACK_PARAMETER_INVALID'):
        run_checks(composition,{name:{'unregistered_executable_condition':'x > 1'}})


def test_conditional_questions_geometry_and_zero_discharge_are_pruned():
    packs=load_registry()
    for name,parameters in [('tilt_kinematics',{'layout':'fixed'}),('vortex_lift_delta',{'selected':False}),
                            ('relaxed_static_stability',{'purpose':'geometry_only'}),
                            ('supersonic_area_rule',{'purpose':'geometry_only'})]:
        check=run_checks(packs.compose([name]),{name:parameters})[0]
        assert check['status']=='not_applicable' and not check['pending_decisions']
    parameters=mission(0.)
    parameters['network']['sources'][0].pop('max_c_rate')
    check=run_checks(packs.compose(['hybrid_energy_closure']),{'hybrid_energy_closure':{'mission_input':parameters}})[0]
    assert check['status']=='verified' and not check['pending_decisions']
    from app.engineering.network_mission import close_network_mission
    from app.engineering.physics_models import NetworkMissionInput
    result=close_network_mission(NetworkMissionInput.model_validate(parameters))
    assert result['source_energy_wh']['battery']==0
    no_scale=deepcopy(samples()['image_reference_alignment'][1]);no_scale['absolute_dimensions_requested']=False
    for image in no_scale['images']: image.pop('scale_m_per_px')
    check=run_checks(packs.compose(['image_reference_alignment']),{'image_reference_alignment':no_scale})[0]
    assert check['evidence']['proportional_geometry_allowed'] and not check['evidence']['absolute_dimensions_verified']
    assert check['pending_decisions']==[]


def test_same_schema_rejects_illegal_units_and_parameters():
    packs=load_registry()
    for name,parameters in [('vtol_rotor_duct',{'Amin_m2':{'value':0.,'source':'native'}}),
                            ('image_reference_alignment',{'visual_iterations':4}),
                            ('low_observable_shaping',{'electromagnetic_RCS':'measured'}),
                            ('vortex_lift_delta',{'selected':True,'physics_input':{'k_p':-1.}}),
                            ('hybrid_energy_closure',{'mission_input':{'mass_kg':-1}})]:
        with pytest.raises(ValueError,match='PACK_PARAMETER_INVALID'):
            run_checks(packs.compose([name]),{name:parameters})
    with pytest.raises(ValueError,match='unlocked Trait'):
        run_checks(packs.compose(['wing_body_blending']),{'vortex_lift_delta':{}})


def test_all_36_pairs_version_compatibility_and_rule_owners(tmp_path):
    packs=load_registry()
    rows=[]
    for names in itertools.combinations(sorted(packs.traits),2):
        composition=packs.compose(names)
        assert len(composition['locked_packs'])==2
        assert not composition['unavailable_methods']
        packs.verify_locks(composition['locked_packs'])
        rows.append({'traits':names,'accepted':True,'reason':'Distinct method policies; no shared contradictory assignment or empty method domain.'})
    assert len(rows)==36
    root=tmp_path/'packs';shutil.copytree(pack_root(),root,ignore=shutil.ignore_patterns('__pycache__'))
    path=root/'traits/tilt_kinematics/rules.yaml';p=json.loads(path.read_text());p['set_policy']={'same_wing':'split'};path.write_text(json.dumps(p))
    with pytest.raises(ValueError,match='PACK_RULE_CONFLICT') as error:
        registry_class()(root,builtin_capabilities()).compose(['tilt_kinematics','wing_body_blending'])
    assert all(name+'@1.1.0' in str(error.value) for name in ('wing_body_blending','tilt_kinematics'))
    path.write_text(json.dumps(packs.traits['tilt_kinematics']['rules']))
    path=root/'traits/wing_body_blending/pack.yaml';p=json.loads(path.read_text());p['version']='1.2.0';path.write_text(json.dumps(p))
    updated=registry_class()(root,builtin_capabilities())
    with pytest.raises(ValueError,match='PACK_LOCK_MISMATCH'):
        updated.verify_locks(packs.compose(['wing_body_blending'])['locked_packs'])
    updated.verify_locks(updated.compose(['wing_body_blending'])['locked_packs'])
    path=root/'traits/image_reference_alignment/checks.yaml';p=json.loads(path.read_text());p[0]['handler']='eval';path.write_text(json.dumps(p))
    with pytest.raises(ValueError,match='PACK_INVALID'):
        registry_class()(root,builtin_capabilities())


def test_empty_applicability_is_unavailable_and_preserves_both_owners(tmp_path):
    root=tmp_path/'packs';shutil.copytree(pack_root(),root,ignore=shutil.ignore_patterns('__pycache__'))
    path=root/'traits/wing_body_blending/validity.yaml'
    path.write_text(json.dumps([{'id':'synthetic_incompatible_domain','kind':'aero_sweep','method':'polhamus_vortex_lift',
                                 'domains':{'mach':[.8,.9]},'missing':[]}]))
    packs=registry_class()(root,builtin_capabilities());composition=packs.compose(['wing_body_blending','vortex_lift_delta'])
    assert composition['validity_domains']['polhamus_vortex_lift.mach'] is None
    assert set(composition['unavailable_methods'][0]['sources'])=={'wing_body_blending@1.1.0','vortex_lift_delta@1.1.0'}
    item=EvidenceItem(item_id='unavailable',kind='aero_sweep',method='polhamus_vortex_lift',snapshot_sha256='a'*64,
        operating_condition={'mach':.85,'alpha_deg':5.},validity=ItemValidity(fidelity='polhamus_vortex_lift',
             validity_domain={},convergence_status='not_applicable'))
    assert any('empty active validity domain' in warning for warning in ValidityEngine(composition).assess(item).validity.out_of_domain_warnings)


def test_blueprint_contract_and_generic_fixture_reject_missing_or_cycle_before_writes():
    packs=load_registry()
    for name,blueprint in packs.blueprints.items():
        raw=json.loads((pack_root()/'blueprints'/f'{name}.yaml').read_text())
        assert set(raw)=={'id','version','traits','capabilities','topology_skeleton','eval_case'}
        assert blueprint['version']=='1.1.0'
        TopologyGraph.model_validate({'locked_packs':[],**blueprint['topology_skeleton']})
    fixture=Path(__file__).resolve().parents[2]/'evals/fixtures/stage2/build_geometry.py'
    spec=importlib.util.spec_from_file_location('stage1d_builder',fixture)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    parts=packs.blueprints['vbot-ducted-vtol-like']['topology_skeleton']['parts']
    ordered=module.ordered_parts(list(reversed(parts)))
    indexes={p['id']:i for i,p in enumerate(ordered)}
    assert all(indexes[p['parent_id']]<indexes[p['id']] for p in ordered if p.get('parent_id'))
    for parent,match in [('missing','Unknown parent'),('body','cycle')]:
        bad=[{**parts[0],'parent_id':parent}]
        with pytest.raises(ValueError,match=match):module.build_geometry({},bad)
        with pytest.raises(ValueError,match='unknown parent|cycle'):TopologyGraph(locked_packs=[],parts=bad)


def test_actual_catalog_load_middleware_and_complete_artifact_readback(stage1a):
    packs=load_registry();stage1a.tasks.ensure_task(stage1a.thread.id,'p','Stage 1D projection stress')
    captures=[]
    for arguments in [{'action':'pack_catalog'},*({'action':'pack_load','name':name} for name in packs.traits),
                      {'action':'pack_load','name':','.join(packs.blueprints)}]:
        result,content,_=_call(stage1a,'knowledge',arguments)
        assert result['ok'],result
        messages=_next_provider_messages(stage1a,content)
        observation=next(m for m in messages if isinstance(m,ToolMessage))
        assert observation.content==content and len(content.encode('utf-8'))<=16000
        captures.append({'arguments':arguments,'bytes':len(content.encode('utf-8'))})
        if arguments['action']=='pack_load':
            ref=result['data']['artifact_ref']
            read,_,_=_call(stage1a,'vsp_inspect',{'action':'artifact','artifact_ref':ref,'query':'packs[0].schema.type'})
            assert read['ok'] and json.loads(read['data']['content'])=='object'
            artifact=stage1a.database.get_artifact(ref)
            detail=json.loads(stage1a.state.artifacts.read_bytes(artifact.content_hash))
            for card in detail['packs']:
                assert card['schema']==packs.traits[card['id']]['schema']
                assert card['checks']==packs.traits[card['id']]['checks']
                assert card['required_user_decisions'][0]['when']
            for blueprint in detail['blueprints']:
                assert blueprint['topology_skeleton']==packs.blueprints[blueprint['id']]['topology_skeleton']
    import os
    if os.environ.get('WEBVSP_STAGE1D_MESSAGES'):
        Path(os.environ['WEBVSP_STAGE1D_MESSAGES']).write_text(json.dumps(captures,indent=2)+'\n')


def test_mission_real_consumer_preserves_cell_pack_and_zero_discharge(stage1a):
    _call(stage1a,'knowledge',{'action':'pack_catalog'})
    stage1a.tasks.ensure_task(stage1a.thread.id,'p','Stage 1D source closure')
    _call(stage1a,'knowledge',{'action':'pack_load','name':'hybrid_energy_closure'})
    binding=_binding(stage1a)
    result,_,_=_run(stage1a,_parameters(binding));assert result['ok'],result
    saved,_=_saved(stage1a,result)
    assert saved['trait_checks'][0]['status']=='verified'
    bad=_parameters({**binding,'mode':'direct'})
    result,_,_=_run(stage1a,bad)
    assert not result['ok'] and 'PRIOR_OBJECT_LEVEL_MISMATCH' in json.dumps(result)
    zero=mission(0.);zero['network']['sources'][0].pop('max_c_rate');zero['assumptions']=[]
    result,_,_=_run(stage1a,zero);assert result['ok'],result
    saved,_=_saved(stage1a,result)
    assert saved['trait_checks'][0]['status']=='verified' and saved['source_energy_wh']['battery']==0.


def test_real_vortex_physics_consumer_uses_same_schema_and_calibration(stage1a):
    stage1a.tasks.ensure_task(stage1a.thread.id,'p','Stage 1D calibrated first-order model')
    _call(stage1a,'knowledge',{'action':'pack_load','name':'vortex_lift_delta'})
    outer=vortex();p={**outer['physics_input'],**{key:outer[key] for key in ('coefficient_source','calibration','speed_m_s')}}
    for speed,status in [(30.,'verified'),(50.,'pending')]:
        p['speed_m_s']=speed
        result,content,_=_call(stage1a,'flight_mechanics',{'action':'physics','method':'vortex_lift','parameters':p})
        assert result['ok'],result
        artifact=stage1a.database.get_artifact(result['data']['artifact_ref'])
        stored=json.loads(stage1a.state.artifacts.read_bytes(artifact.content_hash))
        assert stored['evidence_item']['trait_checks'][0]['status']==status
        assert 'high_alpha_stall_separation' in stored['evidence_item']['validity']['missing_evidence']
        assert len(content.encode())<=12000


@pytest.mark.parametrize(('trait','metrics'),[
    ('low_observable_shaping',{'rcs_m2':.1}),
    ('relaxed_static_stability',{'closed_loop_safe':True}),
    ('supersonic_area_rule',{'full_aircraft_performance_claim':True}),
])
def test_unsupported_summary_claims_cannot_bypass_trait_parameters(trait,metrics):
    item=EvidenceItem(item_id='unsupported',kind='geometry_audit',method='native_reopen',snapshot_sha256='a'*64,
        summary_metrics=metrics,validity=ItemValidity(fidelity='native_reopen_verified',
            validity_domain={},convergence_status='not_applicable'))
    with pytest.raises(ValueError,match='TRAIT_EVIDENCE_CLAIM_REJECTED'):
        ValidityEngine(load_registry().compose([trait])).assess(item)


def test_empty_domain_is_rejected_before_real_physics_dispatch(stage1a,tmp_path,monkeypatch):
    stage1a.tasks.ensure_task(stage1a.thread.id,'p','Disjoint method domains')
    root=tmp_path/'domain-packs';shutil.copytree(pack_root(),root,ignore=shutil.ignore_patterns('__pycache__'))
    path=root/'traits/wing_body_blending/validity.yaml'
    path.write_text(json.dumps([{'id':'synthetic_incompatible_domain','kind':'aero_sweep','method':'polhamus_vortex_lift',
                                'domains':{'mach':[.8,.9]},'missing':[]}]))
    monkeypatch.setattr('app.engineering.pack_loader.load_registry',lambda:registry_class()(root,builtin_capabilities()))
    result,_,_=_call(stage1a,'knowledge',{'action':'pack_load','name':'vortex_lift_delta,wing_body_blending'})
    assert result['ok']
    def forbidden(*args,**kwargs):pytest.fail('Empty domain reached physics')
    monkeypatch.setitem(__import__('app.agent3.design.physics_tool',fromlist=['FUNCTIONS']).FUNCTIONS,'vortex_lift',forbidden)
    result,_,_=_call(stage1a,'flight_mechanics',{'action':'physics','method':'vortex_lift','parameters':vortex()['physics_input']})
    assert not result['ok'] and 'PACK_METHOD_UNAVAILABLE' in json.dumps(result)
    assert 'wing_body_blending@1.1.0' in json.dumps(result) and 'vortex_lift_delta@1.1.0' in json.dumps(result)
