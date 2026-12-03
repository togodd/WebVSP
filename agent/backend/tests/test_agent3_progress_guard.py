"""ProgressGuard reads top-level tool error codes, including middleware refusals."""
from __future__ import annotations

import json

from langchain_core.messages import AIMessage, ToolMessage

from app.agent3.progress_guard import empty_catalogue_reads, repeated_catalogue_reads, stalled_observations


def test_top_level_budget_refusal_counts_as_no_progress():
    messages = [
        AIMessage(content=""),
        ToolMessage(
            content=json.dumps({"ok": False, "code": "TASK_BUDGET", "message": "limit"}),
            tool_call_id="call-1",
            name="vsp_analyze",
        ),
    ]
    assert stalled_observations(messages) == ["TASK_BUDGET"]


def test_successful_batch_breaks_the_stall_chain():
    messages = [
        AIMessage(content=""),
        ToolMessage(
            content=json.dumps({"ok": False, "code": "TASK_BUDGET"}),
            tool_call_id="call-1",
            name="vsp_analyze",
        ),
        AIMessage(content=""),
        ToolMessage(
            content=json.dumps({"ok": True, "summary": "new evidence"}),
            tool_call_id="call-2",
            name="vsp_analyze",
        ),
    ]
    assert stalled_observations(messages) == []


def test_invalid_arguments_stall_non_build_tools_across_model_batches():
    messages = []
    for index, name in enumerate(('vsp_analyze', 'workspace', 'flight_mechanics', 'vsp_inspect')):
        messages.extend([
            AIMessage(content=''),
            ToolMessage(content='{}', name=name, tool_call_id=f'bad-{index}', artifact={
                'ok': False, 'data': {'error': {'code': 'INVALID_ARGUMENT'}},
            }),
        ])
    assert stalled_observations(messages) == ['INVALID_ARGUMENT'] * 4

def test_repeated_catalogue_reads_after_analysis_trigger_delivery_guidance():
    messages = [
        AIMessage(content=''),
        ToolMessage(content='{}', name='vsp_analyze', tool_call_id='analysis', artifact={'ok': True}),
    ]
    for index in range(3):
        messages.extend([
            AIMessage(content=''),
            ToolMessage(content='{}', name='vsp_inspect', tool_call_id=f'read-{index}', artifact={'ok': True}),
        ])
    assert repeated_catalogue_reads(messages) == 3
    messages[1].artifact = {'ok': False}
    assert repeated_catalogue_reads(messages) == 0

def test_calculation_error_counts_as_no_progress():
    messages = [
        AIMessage(content=''),
        ToolMessage(content='{}', name='calculate', tool_call_id='calc', artifact={
            'ok': False, 'data': {'code': 'CALCULATION_ERROR'},
        }),
    ]
    assert stalled_observations(messages) == ['CALCULATION_ERROR']

def test_empty_catalogue_reads_stop_invented_parameter_loops():
    messages = []
    for index in range(4):
        messages.extend([
            AIMessage(content=''),
            ToolMessage(content='{}', name='geometry_inspect', tool_call_id=f'empty-{index}', artifact={
                'ok': True, 'data': {'parameters_count': 0},
            }),
        ])
    assert empty_catalogue_reads(messages) == 4



def _exchange(i, name, arguments, tool, data):
    call_id = f'call-{i}'
    return [AIMessage(content='', tool_calls=[{'id': call_id, 'name': name, 'args': arguments}]),
            ToolMessage(content='{}', name=name, tool_call_id=call_id,
                        artifact={'ok': True, 'tool': tool, 'data': data})]


def _wrap(messages):
    from types import SimpleNamespace

    from langchain.agents.middleware.types import ModelRequest
    from langchain_core.messages import SystemMessage

    from app.agent3.progress_guard import ProgressGuard

    owner = SimpleNamespace(_thread_id='thread', tasks=SimpleNamespace(current=lambda _: None))
    request = ModelRequest(model=None, messages=messages, system_message=SystemMessage('Static prefix'))
    return request, ProgressGuard(owner).wrap_model_call(request, lambda current: current)


def test_source_only_python_warns_at_two_and_stops_at_three():
    from app.agent3.progress_guard import repeated_source_reads

    first = _exchange(1, 'vsp_python', {'code': 'print(inspect.getsource(vk.add_wing))'}, 'vsp_python', {})
    second = _exchange(2, 'vsp_python', {'code': 'print([name for name in dir(vsp) if "Units" in name])'}, 'vsp_python', {})
    third = _exchange(3, 'vsp_python', {'code': 'print(inspect.getsource(vk.add_prop))'}, 'vsp_python', {})
    request, advisory = _wrap(first + second)
    assert advisory.system_message is request.system_message
    assert advisory.messages[:-1] == request.messages
    assert 'Stop reading vspkit source code' in advisory.messages[-1].content
    stopped = _wrap(first + second + third)[1]
    assert isinstance(stopped, AIMessage) and 'three source-only' in stopped.content
    assert stalled_observations(first + second + third)
    changed = _exchange(4, 'vsp_python', {'code': 'print(vk.help()); vk.add_wing("Wing", 4, 2)'}, 'vsp_python', {})
    assert repeated_source_reads(first + second + changed) == 0


def test_geometry_guidance_is_scoped_to_consecutive_reads_of_the_same_snapshot_and_part():
    from app.agent3.progress_guard import repeated_geometry_reads

    def read(i, ref='candidate', geom='wing', success=True):
        messages = _exchange(i, 'vsp_inspect', {'action': 'candidate', 'candidate_ref': ref, 'geometry_id': geom},
                             'design_candidate_inspect', {'semantic_summary': {'dimensions': {'TotalArea': 2.2}}})
        messages[-1].artifact['ok'] = success
        return messages

    first_three = [message for i in range(3) for message in read(i)]
    request, advisory = _wrap(first_three)
    assert advisory.system_message is request.system_message
    assert 'semantic_summary' in advisory.messages[-1].content
    assert repeated_geometry_reads(first_three + read(4, ref='other'))[0] == 1
    assert repeated_geometry_reads(first_three + read(4, geom='tail'))[0] == 1
    assert repeated_geometry_reads(first_three + read(4, success=False))[0] == 0
    stopped = _wrap(first_three + read(4) + read(5))[1]
    assert isinstance(stopped, AIMessage) and 'Semantic fields obtained: dimensions' in stopped.content


def test_two_deterministic_preflight_failures_give_repair_guidance_and_four_stop():
    from app.agent3.progress_guard import deterministic_preflight_failures

    def failure(i):
        data = {'code': 'EMPTY_GEOM_SET', 'stage': 'preflight', 'effect_state': 'no_change',
                'retryable': False, 'next_action': 'Add lifting surfaces to thin set 3.'}
        return [AIMessage(content='', tool_calls=[{'id': f'f{i}', 'name': 'vsp_analyze', 'args': {}}]),
                ToolMessage(content='{}', name='vsp_analyze', tool_call_id=f'f{i}',
                            artifact={'ok': False, 'tool': 'vsp_analyze', 'data': data})]

    two = [message for i in range(2) for message in failure(i)]
    assert deterministic_preflight_failures(two) == ['Add lifting surfaces to thin set 3.'] * 2
    request, advisory = _wrap(two)
    assert advisory is not request
    assert 'Do not request a larger analysis/solver budget' in advisory.messages[-1].content
    four = [message for i in range(4) for message in failure(i)]
    stopped = _wrap(four)[1]
    # AIMessage is the terminal stop; four DUPLICATE_FAILURE-class batches are not needed
    # because the same structured preflight signal already proves no progress.
    assert isinstance(stopped, AIMessage)
