"""ProgressGuard reads top-level tool error codes, including middleware refusals."""
from __future__ import annotations

import json

from langchain_core.messages import AIMessage, ToolMessage

from app.agent3.progress_guard import stalled_observations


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
