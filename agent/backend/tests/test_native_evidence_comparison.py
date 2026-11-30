from copy import deepcopy

import pytest

from tests.test_agent3_design_tools import fixture as design_fixture, tools, run, checked, make_candidate
from app.agent3.models import ToolCall


@pytest.fixture
def fixture(tmp_path):
    return design_fixture.__wrapped__(tmp_path)


def test_native_aerodynamics_persists_solver_binary_digest(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    browser.override['engineering_design_native_analysis'] = {
        'snapshot_sha256': candidate['snapshot_sha256'], 'analysis': 'vspaero_sweep', 'native_analysis': 'VSPAEROSweep',
        'effective_inputs': {}, 'results': None, 'products': [], 'warnings': [], 'data': {'cases': []}}
    result = checked(registry.execute(ToolCall(name='vsp_analyze', arguments={
        'snapshot_ref': candidate['candidate_ref'],
        'options': {'analysis': 'vspaero_sweep', 'conditions': {
            'alpha_start_deg': 0, 'alpha_end_deg': 2, 'alpha_points': 2}}}), 'thread'))
    import json
    item = runtime.state.database.get_artifact(result['evidence']['artifact_ref'])
    saved = json.loads(runtime.state.artifacts.read_bytes(item.content_hash))
    assert result['solver_build'] == saved['solver_build'] == 'b' * 64


def _setup(fixture, records, kind='native_analysis_json'):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidates = [make_candidate(registry), make_candidate(registry)]
    browser.override['engineering_design_candidate_inspect'] = lambda args: {
        'snapshot_sha256': args['snapshot_sha256'], 'geometries': [], 'total': 0, 'next_offset': None,
    }
    refs = []
    for index, (candidate, record) in enumerate(zip(candidates, records)):
        if kind == 'native_analysis_json':
            record['snapshot_sha256'] = candidate['snapshot_sha256']
            metadata = {'source_ref': candidate['candidate_ref'], 'analysis': record['analysis'], 'snapshot_sha256': candidate['snapshot_sha256']}
        else:
            record['native_coupling'] = [{'segment': 'cruise', 'method': 'vspaero_total',
                'snapshot_sha256': candidate['snapshot_sha256'], 'artifacts': ['polar' + str(index)]}]
            polar = runtime.state.artifacts.create(artifact_id='polar' + str(index), project_id='p', artifact_type='native_analysis_json',
                json_payload={'analysis': 'vspaero_sweep', 'snapshot_sha256': candidate['snapshot_sha256']},
                metadata={'source_ref': candidate['candidate_ref'], 'analysis': 'vspaero_sweep', 'snapshot_sha256': candidate['snapshot_sha256']})
            runtime.state.database.save_artifact(polar)
            metadata = {'native_coupling': record['native_coupling']}
        item = runtime.state.artifacts.create(artifact_id='receipt' + str(index), project_id='p',
            artifact_type=kind, json_payload=record, metadata=metadata)
        runtime.state.database.save_artifact(item)
        refs.append(item.id)
    args = dict(candidate_a=candidates[0]['candidate_ref'], candidate_b=candidates[1]['candidate_ref'], evidence_a=refs[0], evidence_b=refs[1])
    return registry, runtime, args


def mass(area=2, density=10):
    return {'analysis': 'comp_mass', 'effective_inputs': {'length_unit': 'm', 'slices': 40},
            'data': {'length_unit': 'm', 'density_assumptions': {'wing': density}, 'totals': {'wet_area': area},
                     'mass_properties': {'mass_kg': area * 10, 'approximation': 'effective solid', 'cg': [1, 0, 0]}}}


def test_comp_mass_receipts_compare_only_same_assumptions(fixture):
    registry, _, args = _setup(fixture, [mass(), mass(3)])
    data = checked(run(registry, 'candidate_compare', **args))['engineering']
    assert data['comparable'] is True
    assert data['metrics']['mass_kg']['delta'] == 10
    assert data['sources'][0]['artifact_ref'] == 'receipt0'


def test_comp_mass_density_mismatch_returns_values_without_deltas(fixture):
    registry, _, args = _setup(fixture, [mass(), mass(3, 20)])
    data = checked(run(registry, 'candidate_compare', **args))['engineering']
    assert not data['comparable'] and data['metrics'] is None and data['values']


@pytest.mark.parametrize('fault', [None, 'build', 'flow', 'unconverged'])
def test_native_sweep_adapter_preserves_flow_build_and_residual_guards(fixture, fault):
    def sweep(offset):
        return {'analysis': 'vspaero_sweep', 'solver_build': 'a' * 64, 'data': {
            'reference': dict(sref=2, bref=4, cref=.5, xcg=0, ycg=0, zcg=0), 'sweepInputs': {'WakeNumIter': 15},
            'cases': [dict(alpha_deg=alpha, beta_deg=0, mach=.1, reynolds=1e6, cl=.1*alpha+.2,
                           cd=.02+offset, ld=(.1*alpha+.2)/(.02+offset), log10_max_residual=-4)
                      for alpha in (0, 2, 4)]}}
    a, b = sweep(0), sweep(.001)
    if fault == 'build': b.pop('solver_build')
    if fault == 'flow': b['data']['cases'][1]['mach'] = .2
    if fault == 'unconverged': b['data']['cases'][1]['log10_max_residual'] = 0
    registry, _, args = _setup(fixture, [a, b])
    data = checked(run(registry, 'candidate_compare', **args, alpha=2))['engineering']
    assert data['comparable'] is (fault is None)
    if fault is None: assert data['metrics']['fields']['cd']['delta'] == pytest.approx(.001)


@pytest.mark.parametrize('fault', ['snapshot', 'project', 'bytes'])
def test_native_comparison_rejects_unbound_evidence(fixture, fault):
    registry, runtime, args = _setup(fixture, [mass(), mass(3)])
    item = runtime.state.database.get_artifact('receipt1')
    if fault == 'snapshot':
        item.metadata['snapshot_sha256'] = 'f' * 64
    elif fault == 'project':
        item.project_id = 'other'
    else:
        runtime.state.artifacts.path_for(item.content_hash).write_text('tampered')
    runtime.state.database.save_artifact(item)
    assert not run(registry, 'candidate_compare', **args).ok


def stability(derivative=-.4):
    return {'analysis': 'vspaero_stability', 'solver_build': 'a' * 64, 'effective_inputs': {'sweep': {'Vinf': 30}},
        'data': {'solver': {'setup': 'same setup'}, 'convergence': [{'max_log10_residual': -4}] * 7,
                 'stability': [{'fields': {**{k: [v] for k, v in zip(
                     ['FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_Sref_', 'FC_Bref_', 'FC_Cref_', 'FC_Xcg_', 'FC_Ycg_', 'FC_Zcg_'],
                     [2, 0, .1, 2, 4, .5, 0, 0, 0])}, 'CMy_Alpha': [derivative]}}]}}


@pytest.mark.parametrize('fault', [None, 'unconverged', 'reference', 'build'])
def test_stability_deltas_need_common_references_and_all_histories(fixture, fault):
    a, b = stability(), stability(-.6)
    if fault == 'unconverged': b['data']['convergence'] = [{'max_log10_residual': 0}] * 7
    if fault == 'reference': b['data']['stability'][0]['fields']['FC_Xcg_'] = [1]
    if fault == 'build': b.pop('solver_build')
    registry, _, args = _setup(fixture, [a, b])
    data = checked(run(registry, 'candidate_compare', **args))['engineering']
    assert data['comparable'] is (fault is None)
    if fault is None: assert data['metrics']['CMy_Alpha']['delta'] == pytest.approx(-.2)
    else: assert data['metrics'] is None


@pytest.mark.parametrize('fault', [None, 'unclosed', 'requirements', 'uncoupled_polar'])
def test_mission_comparison_requires_same_requirements_and_native_coupling(fixture, fault):
    a = {'status': 'closed', 'converged': True, 'mtow_kg': 10,
         'inputs': {'segments': [{'name': 'cruise', 'duration_s': 600, 'polar': [1, 2]},
                                 {'name': 'explicit_other', 'polar': [3, 4]}]}}
    b = deepcopy(a); b['mtow_kg'] = 9; b['inputs']['segments'][0]['polar'] = [2, 3]
    if fault == 'unclosed': b['status'] = 'infeasible_or_unclosed'
    if fault == 'requirements': b['inputs']['segments'][0]['duration_s'] = 1200
    if fault == 'uncoupled_polar': b['inputs']['segments'][1]['polar'] = [5, 6]
    registry, _, args = _setup(fixture, [a, b], 'mission_analysis_json')
    data = checked(run(registry, 'candidate_compare', **args))['engineering']
    assert data['comparable'] is (fault is None)
    if fault is None: assert data['metrics']['mtow_kg']['delta'] == -1
