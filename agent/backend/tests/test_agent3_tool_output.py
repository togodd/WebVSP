import json

from app.agent3.design.python_tool import compact_python_data
from app.agent3.tool_output import MAX_TOOL_MESSAGE_BYTES, _compact_model_summary, project_output


def test_wide_model_summary_fits_its_budget():
    summary = {
        'geometries': [{'id': str(i), 'name': '飞机' * 60} for i in range(40)],
        'control_groups': [{'name': 'Elevator', 'parameters': {'ActiveFlag': 1}}],
        'vspaero': {'Sref': 2.2},
    }
    compact = _compact_model_summary(summary)
    assert len(json.dumps(compact, ensure_ascii=False, separators=(',', ':')).encode()) <= 2400
    assert compact['geometry_count'] == 40
    assert compact['control_groups'] == summary['control_groups']
    assert compact['vspaero'] == summary['vspaero']


def test_projection_keeps_semantic_card_and_actionable_parameter_preview():
    parameters = [
        {'id': f'p{i}', 'name': 'Sweep', 'group': 'XSec_1', 'active': True,
         'value': 15, 'container': 'xsec', 'lower': -89, 'upper': 89}
        for i in range(200)
    ]
    semantic = {'airfoils': [{'station': i, 'Camber': .02} for i in range(12)]}
    payload = {'ok': True, 'data': {'parameters': parameters, 'parameters_count': 200,
                                   'semantic_summary': semantic}}
    message, truncated = project_output(payload)
    data = json.loads(message)['data']
    assert truncated and len(message.encode()) <= MAX_TOOL_MESSAGE_BYTES
    assert data['semantic_summary'] == semantic
    assert data['parameters_truncated'] and 'parameters_count' not in data
    assert data['parameters'][0] == {k: parameters[0][k] for k in ('id', 'name', 'group', 'value', 'active')}
    assert 'parameter_names=[...]' in data['hint']
    assert payload['data']['parameters_count'] == 200


def test_short_unicode_stdout_survives_python_and_message_compaction():
    stdout = '翼' * 333 + '\n'
    raw = {'geometries': [{'id': '编号' * 40, 'name': '机翼' * 40, 'type': 'Wing'}] * 20,
           'stdout': stdout, 'value': 'x' * 5000, 'python_evidence': {'artifact_ref': 'receipt'},
           'candidate_ref': 'candidate', 'snapshot_sha256': 'a' * 64,
           'model_summary': {'vspaero': {'details': 'x' * 4000}}}
    compact = compact_python_data(raw)
    assert compact['stdout'] == stdout and not compact['stdout_truncated']
    message, truncated = project_output({'ok': True, 'data': {**compact, 'digest': raw}})
    data = json.loads(message)['data']
    assert truncated and len(message.encode()) <= MAX_TOOL_MESSAGE_BYTES
    assert data['stdout'] == stdout
    assert data['python_evidence']['artifact_ref'] == 'receipt'


def test_batch_projection_keeps_both_mass_and_all_short_sweep_cases():
    cases = [{'alpha_deg': alpha, 'cl': .2, 'cd': .03, 'log10_max_residual': -1.3}
             for alpha in (0, 2, 4)]
    batch = [
        {'analysis': 'comp_mass', 'digest': {'mass_properties': {'mass_kg': 12, 'cg': [1.2, 0, 0]},
                                            'components': ['large catalogue' * 120] * 12},
         'evidence': {'artifact_ref': 'mass'}},
        {'analysis': 'vspaero_sweep', 'digest': {'cases': cases, 'case_count': 3, 'products': ['x' * 512] * 15},
         'evidence': {'artifact_ref': 'sweep'}},
    ]
    output, truncated = project_output({'ok': True, 'data': {'batch': batch, 'solver_launches': 1}})
    assert truncated and len(output.encode()) <= MAX_TOOL_MESSAGE_BYTES
    mass, sweep = json.loads(output)['data']['batch']
    assert mass['digest']['mass_properties']['mass_kg'] == 12
    assert sweep['digest']['cases'] == cases
    assert sweep['evidence']['artifact_ref'] == 'sweep'
