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

