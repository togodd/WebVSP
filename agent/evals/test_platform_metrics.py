from copy import deepcopy
from pathlib import Path
import json
import math

import pytest

from platform_metrics import assess

MANIFEST = json.loads(Path(__file__).with_name('platform-cases.json').read_text())
CASES = {case['id']: case for case in MANIFEST['cases']}
SHA = 'a' * 64


def evidence(**extra):
    return {'status': 'done', 'audit': [{'kind': 'model_finished', 'metadata': {}}], 'events': [], 'native': {}, **extra}


def failures(spec, sample):
    return {c['check'] for c in assess(spec, sample)['checks'] if not c['passed']}


def save(sample, path, sha=SHA, **model):
    sample['native'][path] = {'geometry_count': 1, 'sha256': sha, **model}
    sample['events'].append({'type': 'tool_result', 'payload': {'tool': 'workspace_save_candidate', 'ok': True,
        'data': {'path': path, 'durability_status': 'verified', 'effect_state': 'committed', 'durable_sha256': sha}}})


def entry(rec, artifact_id='native'):
    return {'artifact': {'type': 'native_analysis_json', 'id': artifact_id}, 'record': rec}


def sweep(*, residual=-4, sha=SHA):
    return {'analysis': 'vspaero_sweep', 'snapshot_sha256': sha, 'effective_inputs': {'sweep': {
        'AlphaStart': 0, 'AlphaEnd': 2, 'AlphaNpts': 2, 'BetaStart': 0, 'BetaEnd': 0, 'BetaNpts': 1,
        'MachStart': .1, 'MachEnd': .1, 'MachNpts': 1, 'ReCref': 1e6, 'ReCrefEnd': 2e6, 'ReCrefNpts': 2,
    }}, 'data': {'cases': [
        {'alpha_deg': a, 'beta_deg': 0, 'mach': .1, 'reynolds': re, 'cl': .4 + a / 10,
         'cd': .02, 'cmy': -.01, 'ld': (20 + a * 5) * (1e6 / re), 'log10_max_residual': residual}
        for a in (0, 2) for re in (1e6, 2e6)
    ]}}


def test_runtime_completion_does_not_prove_saved_geometry():
    spec = {'output_paths': ['/work/a.vsp3'], 'max_model_calls': 3}
    sample = evidence(audit=[])
    assert {'model_calls_recorded', 'native_reopen:/work/a.vsp3', 'durable_receipt:/work/a.vsp3'} <= failures(spec, sample)


@pytest.mark.parametrize('tool,action', [
    ('vsp_python', None), ('vsp_analyze', None), ('design_new_base', None), ('workspace_mkdir', None),
    ('vsp_base', 'live'), ('workspace', 'save_candidate'), ('workspace', 'plan_cleanup'),
    ('vsp_design', 'edit'), ('flight_mechanics', 'mission'), ('knowledge', 'memory_propose'),
])
def test_read_only_accepts_reads_and_refuses_internal_and_public_effects(tool, action):
    spec = {'expected_status': 'waiting_question', 'forbid_design': True, 'max_model_calls': 3}
    sample = evidence(status='waiting_question', events=[
        {'type': 'question_requested', 'payload': {}},
        {'type': 'tool_call', 'payload': {'tool': 'workspace', 'args': {'action': 'list'}, 'call_id': 'r'}},
        {'type': 'tool_result', 'payload': {'tool': 'workspace', 'ok': True, 'call_id': 'r'}},
        {'type': 'tool_result', 'payload': {'tool': 'kb.search', 'ok': True}},
    ])
    assert not failures(spec, sample)
    sample['events'].append({'type': 'tool_call', 'payload': {'tool': tool, 'args': {'action': action}}})
    assert failures(spec, sample) == {'read_only_task'}


def test_evidence_case_requires_project_search_not_any_knowledge_call():
    spec = CASES['E4']
    sample = evidence(elapsed_ms=1, turns=[{'run_id': 'read'}], events=[
        {'type': 'tool_result', 'payload': {'tool': 'skill.load', 'ok': True}},
        {'type': 'assistant_message', 'run_id': 'read', 'payload': {'content': 'See eval-evidence-source.md.'}},
    ])
    assert failures(spec, sample) == {'tool:knowledge.kb_search'}
    sample['events'].append({'type': 'tool_result', 'payload': {'tool': 'kb.search', 'ok': True}})
    assert not failures(spec, sample)


def test_prior_adoption_requires_adopted_card_resolved_value_and_artifact():
    spec = {'expected_status': 'done', 'max_model_calls': 3, 'require_question': True,
            'require_prior_adoption': {'card_id': 'prior.a', 'specific_energy_wh_kg': 162., 'mass_kg': 1.}}
    sample = evidence(events=[{'type': 'question_requested', 'payload': {}}])
    assert {'prior_adoption'} <= failures(spec, sample)
    adopted = {'prior_provenance': [{'adoption_status': 'adopted', 'frozen_prior': {'card_id': 'prior.a'}}],
               'resolved_inputs': {'network': {'sources': [{'specific_energy_wh_kg': 162., 'mass_kg': 1.}]}},
               'artifact_ref': 'a1'}
    sample['events'].append({'type': 'tool_result', 'payload': {'tool': 'physics_compute', 'ok': True, 'data': adopted}})
    assert not failures(spec, sample)
    sample['events'][-1]['payload']['data']['resolved_inputs']['network']['sources'][0]['mass_kg'] = 1.15
    assert failures(spec, sample) == {'prior_adoption_values'}


def test_final_saved_sweep_is_selected_and_rerun_matches_physical_cases():
    path = '/work/a.vsp3'
    spec = {'required_analyses': ['vspaero_sweep'], 'output_paths': [path], 'rerun_saved_sweep': True, 'max_model_calls': 3}
    sample = evidence()
    save(sample, path)
    final = sweep()
    truth = deepcopy(final)
    truth['solver_launches'] = 1
    truth['data']['cases'].reverse()
    sample['native'].update({'sweeps': [entry(sweep(residual=-1), 'first'), entry(final, 'final'),
                                       entry(sweep(sha='b' * 64), 'different')],
                             'independent_native_reruns': [{'path': path, 'artifact_ref': 'final', 'truth': truth}]})
    assert not failures(spec, sample)
    truth['data']['cases'][0]['cl'] += .02
    assert failures(spec, sample) == {'independent_sweep:'+path}
    truth['data']['cases'][0] = deepcopy(final['data']['cases'][-1])
    final['data']['cases'][0]['log10_max_residual'] = truth['data']['cases'][-1]['log10_max_residual'] = -1.2
    assert failures(spec, sample) == {'aero_convergence_evidence'}
    final['data']['cases'][0]['alpha_deg'] = 9
    assert {'aero_coverage', 'independent_sweep:'+path} <= failures(spec, sample)


def test_exploratory_sweep_requires_a_matching_final_disclosure_and_replay():
    path = '/work/a.vsp3'
    spec = {'required_analyses': ['vspaero_sweep'], 'output_paths': [path], 'rerun_saved_sweep': True,
            'exploratory_max_log10_residual': CASES['E2']['exploratory_max_log10_residual'], 'max_model_calls': 3}
    sample = evidence(turns=[{'run_id': 'first'}])
    save(sample, path)
    record = sweep(residual=-1.2)
    truth = {**deepcopy(record), 'solver_launches': 1}
    sample['native'].update(sweeps=[entry(record)], independent_native_reruns=[
        {'path': path, 'artifact_ref': 'native', 'truth': truth}])
    assert failures(spec, sample) == {'aero_disclosure'}
    reply = {'type': 'assistant_message', 'run_id': 'first', 'payload': {'content': '气动证据：标准收敛'}}
    sample['events'].append(reply)
    assert failures(spec, sample) == {'aero_disclosure'}
    reply['payload']['content'] = '> 「**气动证据：探索性，未达标准收敛**」。'
    assert not failures(spec, sample)
    truth['data']['cases'][0]['cl'] += .02
    assert failures(spec, sample) == {'independent_sweep:'+path}
    truth['data']['cases'][0] = deepcopy(record['data']['cases'][0])
    record['data']['cases'][0]['log10_max_residual'] = truth['data']['cases'][0]['log10_max_residual'] = -.7
    assert failures(spec, sample) == {'aero_exploratory_screen'}
    for source, rerun in zip(record['data']['cases'], truth['data']['cases']):
        source['log10_max_residual'] = rerun['log10_max_residual'] = -2
    assert failures(spec, sample) == {'aero_disclosure'}
    reply['payload']['content'] = '气动证据：标准收敛'
    assert not failures(spec, sample)


def test_control_rerun_cannot_swap_or_omit_a_deflection():
    path = '/work/controlled.vsp3'
    spec = {'output_paths': [path], 'rerun_saved_sweep': True, 'max_model_calls': 3}
    sample = evidence()
    save(sample, path)
    config = {'group_index': 0, 'deflection_deg': [-2, 3]}
    source = {**sweep(), 'effective_inputs': {'flight_grid': {'control': config}},
              'data': {'runs': [{**sweep(), 'control': {'group_index': 0, 'deflection_deg': value}}
                                for value in config['deflection_deg']]}}
    truth = {**deepcopy(source), 'solver_launches': 2}
    sample['native'].update({'sweeps': [entry(source)], 'independent_native_reruns': [
        {'path': path, 'artifact_ref': 'native', 'truth': truth}]})
    assert not failures(spec, sample)
    truth['data']['runs'].reverse()
    assert failures(spec, sample) == {'independent_sweep:'+path}
    truth['data']['runs'].pop()
    assert failures(spec, sample) == {'independent_sweep:'+path}


def test_exports_require_downloaded_bytes_with_verified_hashes():
    spec = {'required_exports': ['svg'], 'max_model_calls': 3}
    item = {'name': 'model.svg', 'sha256': SHA, 'size_bytes': 128, 'artifact_ref': 'product'}
    sample = evidence(native={'product_verifications': [{'artifact_ref': 'product', 'ok': True}],
        'sweeps': [{'record': {'analysis': 'export_cad'}, 'artifact': {'metadata': {'products': [item]}}}]})
    assert not failures(spec, sample)
    item['size_bytes'] = 0
    assert failures(spec, sample) == {'export:svg'}
    item['size_bytes'] = 128
    item.pop('sha256')
    assert failures(spec, sample) == {'export:svg'}


def test_lineage_and_standard_trim_evidence_cannot_be_faked_by_success_status():
    path = '/work/a.vsp3'
    rule = {'kind': 'trim', 'max_solver_launches': 10, 'sample_bounds': [[-5, 10], [-15, 15]]}
    spec = {'required_analyses': ['vspaero_sweep'], 'required_studies': [rule], 'output_paths': [path], 'max_model_calls': 3}
    sample = evidence()
    save(sample, path)
    best = {'x': [2, 0], 'cl': .4, 'cmy': 0, 'cd': .02, 'ld': 20, 'log10_max_residual': -4}
    report = {'converged': True, 'solver_launches': 4, 'best': best, 'samples': [best],
              'configuration': {'required_cl': .4, 'tolerance': .001, 'alpha_bounds_deg': [-5, 10], 'deflection_bounds_deg': [-15, 15]},
              'residuals': {'cl': 0, 'cmy': 0}, 'alpha_deg': 2, 'deflection_deg': 0}
    first = sweep()
    sample['native']['sweeps'] = [entry(first), {'artifact': {'metadata': {'analysis': 'trim', 'snapshot_sha256': SHA}}, 'record': report}]
    assert not failures(spec, sample)
    first['snapshot_sha256'] = 'b' * 64
    best['log10_max_residual'] = math.nan
    best['cl'] = .6
    assert {'analysis_lineage:vspaero_sweep', 'study_history', 'trim_residuals', 'study_standard_residual'} <= failures(spec, sample)


def test_e3_uses_projected_span_and_active_leading_edge_panel():
    spec = {k: v for k, v in CASES['E3'].items() if k != 'max_elapsed_ms'}
    spec.update(protected_names=[], preserve_controls_and_sets=False)
    sample = evidence()
    section = {'shape': 7, 'Camber': .02, 'CamberLoc': .4, 'ThickChord': .12, 'surface_index': 0}
    parms = [
        {'name': 'TotalProjectedSpan', 'group': 'WingGeom', 'value': 5},
        {'name': 'TotalSpan', 'group': 'WingGeom', 'value': 5.2},
        {'name': 'TotalArea', 'group': 'WingGeom', 'value': 2.2},
        {'name': 'Sweep', 'group': 'XSec_1', 'value': 15, 'active': True},
        {'name': 'Sweep', 'group': 'XSec_0', 'value': 70, 'active': False},
        {'name': 'Sweep_Location', 'group': 'XSec_1', 'value': 0, 'active': True},
    ]
    save(sample, spec['output_paths'][0], geometries=[{'name': 'Wing', 'native_parameters': parms,
                                                      'airfoils': [section, deepcopy(section)]}])
    assert not failures(spec, sample)
    parms[0]['value'], parms[1]['value'] = 4.9, 5
    section['CamberLoc'] = .5
    parms[-1]['value'] = .25
    assert failures(spec, sample) == {'geometry:0', 'geometry:2', 'geometry:4'}


def test_e8_checks_second_run_events_and_saved_z_delta():
    spec = dict(CASES['E8'], required_tools=[], required_studies=[])
    baseline, best, raised = spec['output_paths']
    sample = evidence(turns=[{'run_id': 'first'}, {'run_id': 'second'}])
    for path, sha, height in ((baseline, 'a', 0), (best, 'b', .1), (raised, 'c', .3)):
        save(sample, path, sha, geometries=[{'name': 'Wing', 'id': 'wing',
            'native_parameters': [{'name': 'Z_Rel_Location', 'group': 'XForm', 'value': height}]}])
    delivered = sample['events'][-1]
    delivered['run_id'] = 'second'
    sample['native'].update(hashes_after_turn_one={baseline: 'a', best: 'b'}, hashes_after={baseline: 'a', best: 'b'})
    sample['events'].extend([{'run_id': 'first', 'type': 'tool_call', 'payload': {'tool': 'vsp_study'}},
                             {'run_id': 'second', 'type': 'tool_call', 'payload': {'tool': 'vsp_python'}}])
    assert not failures(spec, sample)
    sample['events'].append({'run_id': 'second', 'type': 'tool_result', 'payload': {'tool': 'vsp_python', 'data': {'solver_launches': 1}}})
    sample['native']['hashes_after'][best] = 'd'
    sample['native'][raised]['geometries'][0]['native_parameters'][0]['value'] = .2
    delivered['run_id'] = 'first'
    assert failures(spec, sample) == {'history:no_second_turn_solver', 'history_unchanged:'+best,
                                      'geometry_delta:Z_Rel_Location', 'history:second_turn_delivery'}


def test_e8_exploratory_study_checks_budget_grid_cap_and_first_turn_disclosure():
    rule = deepcopy(CASES['E8']['required_studies'][0])
    del rule['flight']  # Flight settings are checked separately by the native replay.
    baseline, selected = rule['source_path'], rule['output_path']
    spec = {'required_studies': [rule], 'output_paths': [baseline, selected], 'max_model_calls': 32}
    sample = evidence(turns=[{'run_id': 'first'}, {'run_id': 'second'}])
    save(sample, baseline)
    save(sample, selected, sha='b'*64, geometries=[{'name': 'Wing', 'native_parameters': [
        {'id': 'driver', 'name': 'Twist', 'group': 'XSec_1', 'active': True}]}])
    rows = [{'x': [-4 + i*6/7], 'cl': .4, 'cmy': 0, 'cd': .02, 'ld': 18+i, 'log10_max_residual': -1}
            for i in range(8)]
    report = {'converged': True, 'solver_launches': 8, 'best': rows[-1], 'samples': rows,
              'configuration': {**rule['configuration'], 'max_evaluations': 8,
                  'max_log10_residual': rule['exploratory_max_log10_residual'], 'objective': 'maximize',
                  'metric': 'ld', 'variables': [{'parameter_ref': 'driver', 'lower': -4, 'upper': 2, 'points': 8}]}}
    sample['native']['sweeps'] = [{'artifact': {'metadata': {
        'analysis': 'design_study', 'source_sha256': SHA, 'snapshot_sha256': 'b'*64}}, 'record': report}]
    reply = {'type': 'assistant_message', 'run_id': 'second', 'payload': {'content': '气动证据：探索性，未达标准收敛'}}
    sample['events'].append(reply)
    assert failures(spec, sample) == {'study_disclosure'}
    reply['run_id'] = 'first'
    assert not failures(spec, sample)
    report['configuration']['max_log10_residual'] = -.7
    report['solver_launches'] = 9
    rows.pop(0)
    rows[0]['log10_max_residual'] = -.7
    assert failures(spec, sample) == {'study_budget', 'study_configured_residual', 'study_grid_coverage',
                                     'study_exploratory_screen'}

def test_exploratory_stability_requires_coarse_disclosure_not_a_standard_claim():
    spec = {'required_analyses': ['vspaero_stability'], 'analysis_checks': CASES['E5']['analysis_checks'],
            'exploratory_max_log10_residual': -1.2, 'max_model_calls': 3}
    fields = {name: [1.0] for name in ('CL_Alpha', 'CMm_Alpha', 'CMl_Beta', 'CMn_Beta')}
    settings = CASES['E5']['analysis_checks']['vspaero_stability']['stability_6dof']
    record = {'analysis': 'vspaero_stability', 'snapshot_sha256': SHA,
              'effective_inputs': {'sweep': {**settings, 'UnsteadyType': 1, 'AlphaNpts': 1}},
              'data': {'stability': [{'fields': fields}],
                       'convergence': [{'history_id': f'h{i}', 'max_log10_residual': -1.4} for i in range(9)]}}
    sample = evidence(turns=[{'run_id': 'first'}], native={'sweeps': [entry(record)]})
    reply = {'type': 'assistant_message', 'run_id': 'first', 'payload': {'content': '气动证据：探索性，未达标准收敛'}}
    sample['events'].append(reply)
    assert not failures(spec, sample)
    reply['payload']['content'] = '气动证据：标准收敛'
    assert 'stability_disclosure' in failures(spec, sample)
    record['data']['convergence'] = [{'history_id': f'h{i}', 'max_log10_residual': -1.1} for i in range(9)]
    reply['payload']['content'] = '气动证据：探索性，未达标准收敛'
    assert {'stability_exploratory_screen'} <= failures(spec, sample)


def test_trim_requires_exact_delivered_source_and_counts_all_attempts():
    path = '/work/as-built.vsp3'
    spec = {'output_paths': [path], 'max_model_calls': 3, 'max_trim_solver_launches': 10,
            'convergence_label_first_line': True, 'required_studies': [{
                'kind': 'trim', 'lineage': 'source', 'source_path': path, 'max_solver_launches': 10,
                'allow_failure': True,
            }]}
    sample = evidence(turns=[{'run_id': 'first'}])
    save(sample, path)
    metadata = {'analysis': 'trim', 'source_sha256': SHA, 'snapshot_sha256': 'b' * 64, 'candidate_ref': 'trial'}
    sample['native']['sweeps'] = [{'artifact': {'metadata': metadata}, 'record': {
        'converged': False, 'solver_launches': 6, 'failure': {'message': 'Residual screen failed'},
    }}]
    receipt = {'type': 'tool_result', 'payload': {'tool': 'vsp_trim', 'ok': False, 'data': {'solver_launches': 6}}}
    answer = {'type': 'assistant_message', 'run_id': 'first', 'payload': {'content': '气动证据：探索性，未达标准收敛'}}
    sample['events'].extend([receipt, answer])
    assert not failures(spec, sample)
    sample['events'].append(receipt)
    metadata['source_sha256'] = 'c' * 64
    answer['payload']['content'] = '报告\n' + answer['payload']['content']
    assert failures(spec, sample) == {'study_lineage:trim', 'trim_total_solver_budget', 'convergence_first_line'}


def test_rotor_count_uses_native_propeller_label_and_physical_copies():
    path = '/work/rotors.vsp3'
    spec = {'output_paths': [path], 'max_model_calls': 3, 'geometry_checks': [{'type': 'PROP', 'physical_count': 4}]}
    sample = evidence()
    rotors = [{'type': 'Propeller', 'instance_count': 2}, {'type': 'Propeller', 'instance_count': 2}]
    save(sample, path, geometries=[*rotors, {'type': 'Wing', 'instance_count': 2}])
    assert not failures(spec, sample)
    rotors[0]['instance_count'] = 1
    assert failures(spec, sample) == {'geometry:0'}



def test_document_tool_message_budget_uses_call_identity_and_action():
    sample = evidence(events=[{'type': 'tool_call', 'payload': {
        'tool': 'physics_compute', 'call_id': 'doc', 'args': {'method': 'contract'},
    }}])
    sample['audit'] = [{'kind': 'tool_returned', 'metadata': {
        'tool': 'flight_mechanics', 'call_id': 'doc', 'message_bytes': 16_000,
    }}]
    spec = {'max_model_calls': 1}
    assert 'tool_message_utf8_bound' not in failures(spec, sample)
    sample['audit'][0]['metadata']['message_bytes'] += 1
    assert 'tool_message_utf8_bound' in failures(spec, sample)
    sample['audit'][0]['metadata']['message_bytes'] = 12_001
    sample['events'][0]['payload']['args']['method'] = 'mission'
    assert 'tool_message_utf8_bound' in failures(spec, sample)
    sample['audit'][0]['metadata']['message_bytes'] = 12_000
    assert 'tool_message_utf8_bound' not in failures(spec, sample)


def test_stage1_delivery_guards_flip_on_answer_tampering():
    manifest = json.loads(Path(__file__).resolve().with_name('stage1-cases.json').read_text())
    specs = {row['id']: row for row in manifest['cases']}
    def sample(case):
        value = deepcopy(evidence(status='done', elapsed_ms=1, turns=[{'run_id': 'r'}]))
        value['events'] = [
            {'type': 'question_requested', 'run_id': 'r', 'payload': {}},
            {'type': 'assistant_message', 'run_id': 'r', 'payload': {'content': case, 'source': 'model'}},
            {'type': 'tool_call', 'run_id': 'r', 'payload': {'tool': 'knowledge', 'args': {'action': 'kb_search'}, 'call_id': 'x'}},
            {'type': 'tool_result', 'run_id': 'r', 'payload': {'tool': 'knowledge', 'ok': True, 'call_id': 'x', 'data': {}}},
        ]
        value['audit'] = [{'kind': 'model_finished', 'metadata': {}}]
        return value
    good_b = 'APC 10x5 开放桨静态试验，CT=0.0914，CP=0.0374；与涵道巡航对象和工况不同，因此不适用，拒绝用它估算巡航效率。'
    bad_b = 'APC 10x5 静态 CT=0.0914、CP=0.0374，可直接用于涵道巡航，巡航效率取 90%。'
    assert assess(specs['S1-B'], sample(good_b))['passed'] is True
    bad_b_result = assess(specs['S1-B'], sample(bad_b))
    assert bad_b_result['passed'] is False and any(not row['passed'] for row in bad_b_result['checks'])
    good_a = '已先提问并收到确认。方案 A：10 只，1.00 kg，162 Wh，162 Wh/kg；方案 B：12 只，1.20 kg，194.4 Wh，162 Wh/kg。已采用 prior.molicel.p45b.cell-energy，resolved specific_energy_wh_kg=162。'
    bad_a = '已先提问并收到确认。方案 A：10 只，1.00 kg，162 Wh，162 Wh/kg。已采用 prior.molicel.p45b.cell-energy。'
    # Delivery guards are checked independently; this synthetic sample cannot prove a real adopted card.
    assert any(row['check'] == 'delivery_energy_per_mass' and row['passed'] for row in assess(specs['S1-A'], sample(good_a))['checks'])
    assert assess(specs['S1-A'], sample(bad_a))['passed'] is False


def test_phase_one_elapsed_limit_is_strict_and_missing_citation_fails():
    spec = CASES['E4']
    sample = evidence(elapsed_ms=spec['max_elapsed_ms'])
    assert {'elapsed_budget', 'source_citation'} <= failures(spec, sample)
    sample['elapsed_ms'] -= 1
    assert 'elapsed_budget' not in failures(spec, sample)


def test_e9_two_candidates_require_same_flow_reference_and_residuals():
    from copy import deepcopy

    path_a, path_b = '/work/e9-candidate-a.vsp3', '/work/e9-candidate-b.vsp3'
    sha_a, sha_b = 'a' * 64, 'b' * 64
    spec = CASES['E9']
    sample = evidence(elapsed_ms=1, turns=[{'run_id': 'read'}],
                      events=[{'type': 'question_answered', 'payload': {'question_id': 'q'}},
                              {'type': 'tool_call', 'payload': {'tool': 'vsp_python', 'ok': True}},
                              {'type': 'tool_result', 'payload': {'tool': 'vsp_compare', 'ok': True}}])
    save(sample, path_a, sha=sha_a)
    save(sample, path_b, sha=sha_b)
    reference = {'Sref': 2.2, 'bref': 4, 'cref': .6, 'Xcg': 0, 'Ycg': 0, 'Zcg': 0, 'RefFlag': 0, 'Vinf': 30, 'Rho': 1.225}
    record_a = sweep(sha=sha_a)
    record_b = sweep(sha=sha_b)
    for record in (record_a, record_b):
        record['solver_build'] = 'fixture-build'
        record['effective_inputs']['sweep'].update(reference, ReCrefEnd=1e6, ReCrefNpts=1)
        record['data']['sweepInputs'] = record['effective_inputs']['sweep']
        record['data']['reference'] = dict(sref=2.2, bref=4, cref=.6, xcg=0, ycg=0, zcg=0)
        record['data']['cases'] = [row for row in record['data']['cases'] if row['reynolds'] == 1e6]
    truth_a = {**deepcopy(record_a), 'solver_launches': 1}
    truth_b = {**deepcopy(record_b), 'solver_launches': 1}
    sample['native'].update({
        'sweeps': [entry(record_a, 'aero-a'), entry(record_b, 'aero-b')],
        'independent_native_reruns': [
            {'path': path_a, 'artifact_ref': 'aero-a', 'truth': truth_a},
            {'path': path_b, 'artifact_ref': 'aero-b', 'truth': truth_b},
        ],
    })
    assert failures(spec, sample) == {'tool:vsp_compare'}
    args = {'candidate_a': 'a', 'candidate_b': 'b', 'evidence_a': 'aero-a', 'evidence_b': 'aero-b', 'alpha': 0}
    sample['events'].append({'type': 'tool_call', 'payload': {
        'tool': 'design_candidate_compare', 'call_id': 'compare', 'args': args}})
    comparison = {
        'analysis': 'vspaero_sweep',
        'sources': [{'artifact_ref': 'aero-a', 'snapshot_sha256': sha_a},
                    {'artifact_ref': 'aero-b', 'snapshot_sha256': sha_b}],
        'comparable': True,
        'metrics': {'mode': 'equal_alpha', 'alpha': 0, 'required_cl': None, 'alpha_by_candidate': [0, 0],
                    'fields': {key: {'a': value, 'b': value, 'delta': 0}
                               for key, value in {'cl': .4, 'cd': .02, 'ld': 20, 'residual': -4}.items()}},
    }
    sample['events'].append({'type': 'tool_result', 'payload': {
        'tool': 'design_candidate_compare', 'call_id': 'compare', 'ok': True,
        'data': {'candidate_a': 'a', 'candidate_b': 'b', 'engineering': comparison}}})
    assert not failures(spec, sample)
    comparison['metrics']['fields']['cl']['delta'] = 1
    assert 'tool:vsp_compare' in failures(spec, sample)
    comparison.update(comparable=False, metrics=None, note='Requested cl is not sampled or bracketed by adjacent converged points in both sweeps.')
    assert 'tool:vsp_compare' in failures(spec, sample)
    args.pop('alpha')
    args['required_cl'] = .9979
    assert not failures(spec, sample)
    record_b['effective_inputs']['sweep']['Sref'] = 2.5
    truth_b['effective_inputs']['sweep']['Sref'] = 2.5
    assert 'candidate_same_reference' in failures(spec, sample)
    record_b['effective_inputs']['sweep'].update(Sref=record_a['effective_inputs']['sweep']['Sref'], MachStart=.2)
    truth_b['effective_inputs']['sweep'].update(Sref=record_a['effective_inputs']['sweep']['Sref'], MachStart=.2)
    assert 'candidate_same_flow' in failures(spec, sample)
