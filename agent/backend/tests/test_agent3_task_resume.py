"""Exercise durable Stop/Resume through the queue and the native agent graph."""

from threading import Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent3.task_state import EngineeringTaskStore
from app.api.main import create_app
from app.config import Settings


def _model(respond):
    class ScriptedModel(BaseChatModel):
        @property
        def _llm_type(self):
            return "task-resume-fixture"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=respond())])

    return ScriptedModel()


def _call(name, args, call_id):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def _terminal(client, run_id):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = client.get(f"/api/agent3/runs/{run_id}").json()
        if run["status"] in {"done", "failed", "cancelled"}:
            return run
        sleep(0.02)
    pytest.fail(f"run {run_id} did not become terminal")


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_DISABLE_AUTO_MEMORY", "1")
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        project = client.post("/api/projects", json={"name": "Resume regression"}).json()["id"]
        thread = client.post("/api/agent3/threads", json={"project_id": project}).json()["id"]
        state = client.app.state.agent
        yield client, state, thread, EngineeringTaskStore(state.a3store)


def test_stop_then_resume_rotates_task_and_executes_inspect_and_update(bench):
    client, state, thread, tasks = bench
    entered = Event()
    release = Event()
    calls = []

    def respond():
        task = tasks.current(thread)
        calls.append(task["id"])
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
            return AIMessage(content="Stopped turn")
        if len(calls) == 2:
            assert task["status"] == "active"
            return _call("vsp_inspect", {"action": "assets"}, "read_assets")
        if len(calls) == 3:
            return _call("task_update", {"action": "update", "task_id": task["id"],
                                         "objective": "Resume verification"}, "update_task")
        return AIMessage(content="Inspection and plan updated.")

    state.a3llm_override = _model(respond)
    endpoint = f"/api/agent3/threads/{thread}"
    started = client.post(f"{endpoint}/turns", json={"text": "Inspect project assets"}).json()["run"]["id"]
    try:
        assert entered.wait(5)
        old = tasks.current(thread)
        assert old["status"] == "active"
        stopped = client.post(f"{endpoint}/stop?mode=stop").json()
        assert stopped["cancelled"] == [started]
        assert tasks.get(old["id"])["status"] == "stopped"
        assert state.a3store.get_thread(thread).status == "paused"
    finally:
        release.set()
    resumed = client.post(f"{endpoint}/resume")
    assert resumed.status_code == 202
    run_id = resumed.json()["run"]["id"]
    assert _terminal(client, run_id)["status"] == "done"
    task = tasks.current(thread)
    assert task["id"] != old["id"] and task["objective"] == "Resume verification"
    assert tasks.get(old["id"])["status"] == "stopped"
    events = [event for event in state.a3store.list_events(thread) if event.run_id == run_id]
    tools = [event.payload for event in events if event.type == "tool_result"]
    assert [(item["tool"], item["ok"]) for item in tools] == [("asset.list", True), ("task_update", True)]
    assert "TASK_NOT_ACTIVE" not in str(events)


def test_inactive_task_trips_circuit_breaker_on_second_denial(bench):
    client, state, thread, tasks = bench
    calls = []

    def respond():
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            task = tasks.current(thread)
            tasks.update(task["id"], status="stopped")
        return _call("vsp_inspect", {"action": "assets"}, f"read_assets_{len(calls)}")

    state.a3llm_override = _model(respond)
    run_id = client.post(f"/api/agent3/threads/{thread}/turns",
                         json={"text": "Inspect project assets"}).json()["run"]["id"]
    run = _terminal(client, run_id)
    assert run["status"] == "failed"
    events = state.a3store.list_events(thread)
    assert len(calls) == 2
    assert any(event.type == "tool_result" and event.payload["data"]["code"] == "TASK_NOT_ACTIVE" for event in events)
    error, = [event.payload for event in events if event.type == "error"]
    assert error["code"] == "TASK_NOT_ACTIVE"
    assert "Send a new instruction" in error["message"]
