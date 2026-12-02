"""An unconfirmed explicit candidate save fences the current native agent run."""
from __future__ import annotations
from tests.agent3_helpers import platform_calls

import base64
import hashlib
import json
import time
from threading import Lock

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

from app.agent3.design_tools import CANDIDATE_TYPE
from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry
from app.agent3.workspace_save_guard import WorkspaceSaveGuard
from app.api.main import create_app
from app.compute.host import RecordingHost
from app.config import Settings

SESSION = "00000000-0000-4000-8000-000000000001"
SAVE = "workspace_save_candidate"
PAGE_SAVE = "agent_workspace_write_bytes"
CANDIDATE = "guard-test-candidate"
PATH = "designs/candidate.vsp3"
BYTES = b"<Vsp_Geometry/>"
SHA256 = hashlib.sha256(BYTES).hexdigest()
UNKNOWN = {
    "ok": False, "code": "DURABLE_VERIFICATION_UNKNOWN", "message": "No durable save receipt",
    "effect_state": "unknown", "durability_status": "unknown", "durable_sha256": None,
}
VERIFIED = {
    "ok": True, "effect_state": "committed", "durability_status": "verified", "path": PATH,
    "expected_sha256": SHA256, "durable_sha256": SHA256, "sha256": SHA256, "file_version": SHA256,
    "byte_count": len(BYTES), "summary": "Saved",
}
MODEL_ANSWER = "Final answer supplied by the test model"


class ScriptedModel(BaseChatModel):
    replies: list[AIMessage]
    _requests: list = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self):
        return "workspace-save-guard-test"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        index = len(self._requests)
        self._requests.append(messages)
        return ChatResult(generations=[ChatGeneration(message=self.replies[index])])

    @property
    def requests(self):
        return self._requests


def _save_call(call_id="save", path=PATH, ref=CANDIDATE):
    return {"id": call_id, "name": "workspace", "args": {"action":"save_candidate", "candidate_ref": ref, "path": path}}


def _model(*calls):
    return ScriptedModel(replies=[AIMessage(content="", tool_calls=platform_calls(list(calls))), AIMessage(content=MODEL_ANSWER)])


@pytest.fixture
def bench(tmp_path):
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        project = client.post("/api/projects", json={"name": "save guard"}).json()["id"]
        thread = client.post("/api/agent3/threads", json={"project_id": project}).json()["id"]
        state.database.save_artifact(state.artifacts.create(
            artifact_id=CANDIDATE, project_id=project, artifact_type=CANDIDATE_TYPE, data=BYTES,
        ))
        host = RecordingHost(results={PAGE_SAVE: UNKNOWN})
        state.hosts.connect(host, SESSION)
        yield client, state, thread, host


def _wait_for_run(client, thread, run_id):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent3/runs/{run_id}").json()
        if run["status"] not in {"queued", "running"}:
            break
        time.sleep(0.02)
    snapshot = client.get(f"/api/agent3/threads/{thread}").json()
    events = [event for event in snapshot["events"] if event["run_id"] == run_id]
    assert run["status"] not in {"queued", "running", "failed"}, (run, events)
    return snapshot["thread"], events


def _turn(client, thread, text="Save the stored candidate only."):
    response = client.post(f"/api/agent3/threads/{thread}/turns",
                           json={"text": text, "browser_session_id": SESSION})
    assert response.status_code == 202, response.text
    return _wait_for_run(client, thread, response.json()["run"]["id"])


def _events(events, event_type):
    return [event for event in events if event["type"] == event_type]


def test_save_frozen_baseline_uses_its_exact_bytes(bench):
    from app.agent3.design_tools import _BASE_TYPE

    client, state, thread, host = bench
    project = state.a3store.get_thread(thread).project_id
    base = "base_" + "a" * 32
    state.database.save_artifact(state.artifacts.create(
        artifact_id=base, project_id=project, artifact_type=_BASE_TYPE, data=BYTES,
    ))
    host.results[PAGE_SAVE] = VERIFIED
    state.a3llm_override = _model(_save_call(ref=base))
    _, events = _turn(client, thread)
    (result,) = _events(events, "tool_result")
    assert result["payload"]["data"]["candidate_ref"] == base
    assert result["payload"]["data"]["durable_sha256"] == SHA256


def _assert_notice(events, path=PATH):
    (notice,) = _events(events, "assistant_message")
    assert notice["payload"]["source"] == "runtime"
    assert notice["payload"]["reason"] == "workspace_save_unconfirmed"
    assert notice["payload"]["path"] == path
    # The notice may escape path punctuation for Markdown rendering.
    assert path in notice["payload"]["content"].replace("\\", "")
    return notice


def test_unconfirmed_save_stops_before_next_model_call_and_next_turn_is_fresh(bench):
    client, state, thread, host = bench
    model = state.a3llm_override = _model(_save_call())
    snapshot, events = _turn(client, thread)

    assert snapshot["status"] == "paused"
    assert len(model.requests) == 1
    (receipt,) = _events(events, "tool_result")
    assert receipt["payload"]["tool"] == SAVE and receipt["payload"]["ok"] is False
    assert receipt["payload"]["data"] == {
        **UNKNOWN, "path": PATH, "expected_sha256": SHA256, "candidate_ref": CANDIDATE,
    }
    notice = _assert_notice(events)
    assert receipt["seq"] < notice["seq"]
    (api, args), = host.calls
    assert api == PAGE_SAVE and args["path"] == PATH
    assert base64.b64decode(args["base64"]) == BYTES
    assert args["__target"]["run_id"] == notice["run_id"]

    stream = client.get(f"/api/agent3/threads/{thread}/events", params={"once": True, "after": receipt["seq"]})
    assert stream.status_code == 200
    streamed = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
    assert _events(streamed, "assistant_message") == [notice]

    # Only a new user turn may make a separate, explicitly requested attempt.
    host.results[PAGE_SAVE] = VERIFIED
    followup = state.a3llm_override = _model(_save_call("next-turn-save"))
    snapshot, new_events = _turn(client, thread, "I checked the workspace. Try saving the candidate now.")
    assert snapshot["status"] == "idle"
    assert len(followup.requests) == 2
    (saved,) = _events(new_events, "tool_result")
    assert saved["run_id"] != receipt["run_id"]
    assert saved["payload"]["ok"] is True
    assert saved["payload"]["data"]["durability_status"] == "verified"
    assert [event["payload"]["content"] for event in _events(new_events, "assistant_message")] == [MODEL_ANSWER]
    assert [api for api, _ in host.calls] == [PAGE_SAVE, PAGE_SAVE]


def test_one_unconfirmed_save_fences_the_other_save_in_same_tool_batch(bench):
    client, state, thread, host = bench
    paths = {"save-a": PATH, "save-b": "designs/other.vsp3"}
    model = state.a3llm_override = _model(*(_save_call(call_id, path) for call_id, path in paths.items()))
    _, events = _turn(client, thread)

    assert len(model.requests) == 1
    (api, args), = host.calls
    assert api == PAGE_SAVE
    receipts = {event["payload"]["call_id"]: event["payload"] for event in _events(events, "tool_result")}
    assert receipts.keys() == paths.keys()
    # LangGraph may dispatch either call first; identify the winner by the actual page request.
    for call_id, path in paths.items():
        assert receipts[call_id]["ok"] is False
        data = receipts[call_id]["data"]
        if path == args["path"]:
            assert data["code"] == UNKNOWN["code"] and data["durability_status"] == "unknown"
        else:
            assert data["code"] == "WORKSPACE_SAVE_UNCONFIRMED"
            assert data["effect_state"] == "no_change"
    _assert_notice(events, args["path"])


@pytest.mark.parametrize("sibling", [
    {"id": "python", "name": 'workspace', "args": {'action': 'live_python', 'code': "print('should not run')"}},
    {"id": "question", "name": "ask_user", "args": {"question": "Which label?", "options": [
        {"id": "a", "label": "A"}, {"id": "b", "label": "B"},
    ]}},
], ids=["approval", "question"])
def test_unconfirmed_save_wins_over_a_same_batch_interrupt(bench, sibling):
    client, state, thread, host = bench
    model = state.a3llm_override = _model(_save_call(), sibling)
    snapshot, events = _turn(client, thread)

    assert len(model.requests) == 1
    assert [api for api, _ in host.calls] == [PAGE_SAVE]
    assert not _events(events, "approval_requested")
    assert not _events(events, "question_requested")
    assert not _events(events, "question_answered")
    assert snapshot["status"] == "paused"
    _assert_notice(events)


@pytest.mark.parametrize("reply", [
    {"ok": False, "code": "FILE_EXISTS", "effect_state": "no_change"},
    {"ok": False, "code": "DURABLE_DIGEST_MISMATCH", "effect_state": "unknown",
     "durability_status": "mismatch", "durable_sha256": "a" * 64},
], ids=["preflight-refusal", "durable-mismatch"])
def test_known_save_failures_still_reach_provider(bench, reply):
    client, state, thread, host = bench
    host.results[PAGE_SAVE] = reply
    model = state.a3llm_override = _model(_save_call())
    _, events = _turn(client, thread)

    assert len(model.requests) == 2
    (observation,) = [message for message in model.requests[1] if isinstance(message, ToolMessage)]
    assert json.loads(observation.content)["data"]["code"] == reply["code"]
    (answer,) = _events(events, "assistant_message")
    assert answer["payload"]["content"] == MODEL_ANSWER


def test_unknown_result_from_another_tool_is_not_a_save_guard(bench):
    client, state, thread, host = bench
    host.results["agent_workspace_mkdir"] = {**UNKNOWN, "path": "designs"}
    model = state.a3llm_override = _model({"id": "mkdir", "name": "workspace", "args": {"action":"mkdir", "path": "designs"}})
    _, events = _turn(client, thread, "Make a workspace folder.")

    assert len(model.requests) == 2
    (receipt,) = _events(events, "tool_result")
    assert receipt["payload"]["data"]["durability_status"] == "unknown"
    assert receipt["payload"]["ok"] is False
    (answer,) = _events(events, "assistant_message")
    assert answer["payload"]["content"] == MODEL_ANSWER


def test_same_run_durable_unknown_receipt_stops_a_rebuilt_agent(bench):
    client, state, thread, host = bench
    model = state.a3llm_override = ScriptedModel(replies=[AIMessage(content=MODEL_ANSWER)])
    # Seed the persisted native receipt before the worker constructs its runtime and graph.
    run, _, _ = state.a3store.enqueue_run(thread, SESSION, message={"text": "Save the stored candidate only."})
    state.a3store.append_event(thread, "tool_result", {
        "tool": SAVE, "call_id": "before-rebuild", "ok": False,
        "summary": UNKNOWN["message"], "error": UNKNOWN["message"], "duration_ms": 2,
        "data": {**UNKNOWN, "path": PATH, "expected_sha256": SHA256, "candidate_ref": CANDIDATE},
    }, run.id)
    state.a3runs.submit(thread, run.id)
    _, events = _wait_for_run(client, thread, run.id)

    assert not model.requests
    assert not host.calls
    assert _assert_notice(events)["run_id"] == run.id


def test_unconfirmed_save_stops_automatic_continuation_of_an_active_plan(bench):
    client, state, thread, _ = bench
    from app.agent3.task_state import EngineeringTaskStore
    task = EngineeringTaskStore(state.a3store).ensure_task(thread, state.a3store.get_thread(thread).project_id, "Save")
    todos = {"id": "plan", "name": 'task_update', "args": {'action': 'update', 'task_id': task['id'], 'stages': [{'content': 'Save the candidate', 'status': 'in_progress'}, {'content': 'Review results', 'status': 'pending'}]}}
    model = state.a3llm_override = ScriptedModel(replies=[
        AIMessage(content="", tool_calls=platform_calls([todos])),
        AIMessage(content="", tool_calls=platform_calls([_save_call()])),
        AIMessage(content=MODEL_ANSWER),
    ])
    snapshot, events = _turn(client, thread)

    assert len(model.requests) == 2
    _assert_notice(events)
    assert snapshot["status"] == "paused"
    task = client.get(f"/api/agent3/threads/{thread}/engineering-task").json()["task"]
    assert task["status"] == "paused"
    assert [stage["status"] for stage in task["stages"]] == ["in_progress", "pending"]


@pytest.mark.parametrize("effect, blocked", [
    ("write", True), ("execute", True), ("artifact", True), ("network", True),
    ("read", False), ("model", False),
])
def test_save_dispatch_fence_blocks_only_mutating_effects(effect, blocked):
    registry = Registry()
    lock = Lock()
    guard = WorkspaceSaveGuard("Save the candidate.")
    guard.observe({**UNKNOWN, "path": PATH})
    spec = ToolSpec(name="vsp_python", description="Probe dispatch", family="test", effect=effect)
    dispatched = []

    def handler(args):
        dispatched.append(args)
        return ToolResult(call_id="", ok=True, summary="Dispatched")

    registry.register(spec, handler)
    tool = _tool_from_spec(spec, registry, "thread", lock, save_guard=guard)
    result = tool.invoke({"type": "tool_call", "name": spec.name, "id": "probe-tool-call", "args": {}})
    payload = json.loads(result.content)
    assert payload["ok"] is not blocked
    if blocked:
        assert not dispatched
        assert payload["data"]["code"] == "WORKSPACE_SAVE_UNCONFIRMED"
        assert payload["data"]["effect_state"] == "no_change"
    else:
        assert dispatched == [{}]
