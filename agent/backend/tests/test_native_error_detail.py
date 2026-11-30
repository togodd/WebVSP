from app.agent3.design.error_detail import bounded_error_detail
from tests.test_agent3_design_tools import fixture as design_fixture, tools, make_candidate
from app.agent3.models import ToolCall


def test_long_pyodide_trace_retains_exception_without_js_stack_copies():
    trace = 'Traceback (most recent call last):\n' + '  File "/lib/_pyodide.py", line 619\n' * 20
    trace += 'AttributeError: module openvsp has no attribute MadeUpAPI\n'
    result = bounded_error_detail(trace + ' | Error: ' + trace)
    assert result == 'Isolated Python failed: AttributeError: module openvsp has no attribute MadeUpAPI'
    assert bounded_error_detail('short error') == 'short error'
    assert len(bounded_error_detail('x' * 2000 + 'final cause')) == 400
    assert bounded_error_detail('x' * 2000 + 'final cause').endswith('final cause')


def test_python_failure_observation_exposes_root_cause_and_preserves_no_change(tmp_path):
    runtime, browser, _ = design_fixture.__wrapped__(tmp_path)
    registry = tools(runtime)
    candidate = make_candidate(registry)
    browser.override['engineering_design_python'] = {'ok': False, 'code': 'ANALYSIS_START_FAILED', 'effect_state': 'no_change',
        'solver_launches': 0,
        'message': 'Traceback (most recent call last):\n' + '  File "pyodide.py"\n' * 50 + 'ValueError: Invalid wing parameter\n'}
    result = registry.execute(ToolCall(name='vsp_python', arguments={'snapshot_ref': candidate['candidate_ref'], 'code': 'pass'}), 'thread')
    assert not result.ok and 'ValueError: Invalid wing parameter' in result.error
    assert result.data['effect_state'] == 'no_change'
    assert result.data['solver_launches'] == 0 and result.data['solver_usage_verified'] is True
