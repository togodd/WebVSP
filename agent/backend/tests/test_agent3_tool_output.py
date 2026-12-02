import json

from app.agent3.design.python_tool import compact_python_data
from app.agent3.tool_output import _compact_model_summary, project_output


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
    assert truncated and len(message.encode()) <= 3500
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
    assert truncated and len(message.encode()) <= 3500
    assert data['stdout'] == stdout
    assert data['python_evidence']['artifact_ref'] == 'receipt'
