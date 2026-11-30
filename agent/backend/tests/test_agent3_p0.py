"""P0 guarantees: a result belongs to its job, approvals fire once, context survives."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.models.client import ChatClient, LLMConfig
from tests.agent3_helpers import answer_model, run_turn, tool_then_answer_model


def _client() -> TestClient:
    client = TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))
    client.app.state.agent.llm = ChatClient(LLMConfig(base_url="http://127.0.0.1:9", api_key="",
                                                      model="test", session="t"))
    return client


def _thread(client: TestClient) -> tuple[str, str]:
    pid = client.post("/api/projects", json={"name": "p0"}).json()["id"]
    thread = client.post("/api/agent3/threads", json={"project_id": pid}).json()
    return pid, thread["id"]


def test_aero_status_never_borrows_another_jobs_sweep():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        artifact = state.artifacts.create(
            artifact_id="aero-a", project_id=pid, artifact_type="aero_result",
            json_payload={"mode": "sweep", "cases": [{"alpha": 2, "cl": 0.4, "cd": 0.03, "ld": 13.0,
                                                      "converged": True}]},
            metadata={"mode": "sweep", "task_id": "task-a"},
        )
        state.database.save_artifact(artifact)
        task = state.runner.submit(project_id=pid, task_type=__import__(
            "app.domain.schemas", fromlist=["TaskType"]).TaskType.vspaero,
            payload={"mode": "sweep"})
        run_turn(client, tid, "查看作业状态")
        # The status tool for a different task must not report task-a's numbers.
        from app.agent3.runtime import Runtime
        from app.agent3.tools_impl import build_registry

        runtime = Runtime(state, state.a3store)
        runtime.registry = build_registry(runtime, pid)
        other = runtime.registry.execute(
            __import__("app.agent3.models", fromlist=["ToolCall"]).ToolCall(
                name="analysis.status", arguments={"task_id": task.id}), tid)
        assert other.ok
        assert other.data["cases"] == 0
        assert other.data["ready"] is False or other.data["status"] in ("queued", "running", "failed")


def test_the_same_approval_cannot_write_twice():
    with _client() as client:
        pid, tid = _thread(client)
        client.app.state.agent.a3llm_override = tool_then_answer_model(
            "memory_propose", {"text": "优先电动", "kind": "preference"})
        events = run_turn(client, tid, "记住我偏好电动")
        approval = next(e for e in events if e["type"] == "approval_requested")
        first = client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                            json={"approved": True})
        assert first.status_code == 200
        second = client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                             json={"approved": True})
        assert second.status_code == 409
        assert second.json()["detail"]["code"] == "APPROVAL_ALREADY_DECIDED"
        from tests.agent3_helpers import wait_for_events
        wait_for_events(client, tid, after=approval["seq"])
        memory = client.get("/api/agent3/memory", params={"project_id": pid}).json()
        assert len(memory) == 1


def test_follow_up_turns_see_previous_tool_results():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        from app.agent3.runtime import Runtime

        runtime = Runtime(state, state.a3store)
        runtime.store.append_event(tid, "user_message", {"text": "查翼展"})
        runtime.store.append_event(tid, "tool_result", {
            "tool": "model.read_params", "ok": True, "summary": "主翼：1 个参数",
            "data": {"geom": "主翼", "params": {"WingGeom.TotalSpan": 3.0}},
        })
        runtime.store.append_event(tid, "assistant_message", {"content": "翼展 3.0 m。"})
        history = runtime._history(tid)
        joined = " ".join(str(message["content"]) for message in history)
        assert "主翼" in joined
        assert "3.0" in joined
        assert history[0]["role"] == "system"


def test_approval_does_not_store_transcript_in_tool_arguments():
    with _client() as client:
        _, tid = _thread(client)
        client.app.state.agent.a3llm_override = tool_then_answer_model(
            "memory_propose", {"text": "优先电动", "kind": "preference"})
        events = run_turn(client, tid, "记住我偏好电动")
        approval = next(e for e in events if e["type"] == "approval_requested")
        stored = client.app.state.agent.a3store.get_approval(approval["payload"]["approval_id"])
        assert "__state" not in stored.call.arguments


def test_stop_signals_the_inflight_run():
    """Stop marks a cancellation event for running runs instead of only editing rows."""
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        run = state.a3store.create_run(tid)
        state.a3store.set_thread_status(tid, "running")
        response = client.post(f"/api/agent3/threads/{tid}/stop")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "stopping"
        assert run.id in body["cancelled"]
        token = state.a3cancel[run.id]
        assert token.is_set()


def test_a_stopped_run_does_not_call_the_model(monkeypatch):
    """If the stop arrives before the worker starts, no model request is made."""
    from app.agent3.langchain_engine import LangChainRuntime

    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        state.a3store.append_event(tid, "user_message", {"text": "写一篇长综述"}, "run_x")
        run = state.a3store.create_run(tid)
        client.post(f"/api/agent3/threads/{tid}/stop")

        asked = []
        def refuse(self, thread, project_id):
            asked.append(1)
            raise AssertionError("model must not be built after a stop")

        monkeypatch.setattr(LangChainRuntime, "_agent", refuse, raising=True)
        runtime = LangChainRuntime(state, state.a3store)
        runtime.resume_run(tid, run.id)
        assert asked == []
        assert state.a3store.get_run(run.id).status == "cancelled"
        assert state.a3store.get_thread(tid).status == "paused"


def test_stop_aborts_a_running_model_call(monkeypatch):
    """A stop closes the client, sets the token and the run ends cancelled, not answered."""
    from app.agent3.langchain_engine import LangChainRuntime

    class Boom(RuntimeError):
        pass

    def exploding_agent(self, thread, project_id):
        raise Boom("client closed by stop")

    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        state.a3llm_override = answer_model("never")
        run = state.a3store.create_run(tid)
        state.a3store.set_thread_status(tid, "running")
        runtime = LangChainRuntime(state, state.a3store)
        token = runtime._cancel_token(run.id)
        token.set()
        monkeypatch.setattr(LangChainRuntime, "_agent", exploding_agent, raising=True)
        runtime.run_turn(state.a3store.get_thread(tid), run, "写一篇长综述")
        assert state.a3store.get_run(run.id).status == "cancelled"
        assert not any(event.type == "assistant_message"
                       for event in state.a3store.list_events(tid))


def test_resume_continues_a_paused_thread():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        state.a3store.append_event(tid, "user_message", {"text": "写一篇长综述"})
        state.a3store.set_thread_status(tid, "paused")
        response = client.post(f"/api/agent3/threads/{tid}/resume")
        assert response.status_code == 202
        run = state.a3store.get_run(response.json()["run"]["id"])
        assert run is not None
        import time
        for _ in range(100):
            if state.a3store.get_run(run.id).status != "running":
                break
            time.sleep(0.05)
        events = state.a3store.list_events(tid)
        assert any(event.type == "run_state" and event.payload.get("status") == "resumed"
                   for event in events)


def test_resume_refuses_a_running_thread():
    with _client() as client:
        pid, tid = _thread(client)
        client.app.state.agent.a3store.set_thread_status(tid, "running")
        response = client.post(f"/api/agent3/threads/{tid}/resume")
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "NOT_PAUSED"


def test_concurrent_appends_never_collide():
    """The worker and an HTTP request can append at the same moment."""
    import threading

    with _client() as client:
        pid, tid = _thread(client)
        store = client.app.state.agent.a3store
        errors: list[Exception] = []

        def writer(index: int) -> None:
            try:
                for _ in range(10):
                    store.append_event(tid, "run_state", {"writer": index})
            except Exception as error:  # noqa: BLE001 - collected for the assertion
                errors.append(error)

        threads = [threading.Thread(target=writer, args=(index,)) for index in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        events = store.list_events(tid)
        assert [event.seq for event in events] == list(range(1, 61))


def test_cancelling_a_run_cancels_only_its_durable_active_jobs():
    from app.agent3.runtime import Runtime
    from app.domain.schemas import Task, TaskStatus, TaskType

    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        run = state.a3store.create_run(tid)
        for i in range(505):
            state.a3store.append_event(tid, "run_state", {"step": i})
        for task_id, owner, status in (("owned", run.id, TaskStatus.running), ("foreign", "other", TaskStatus.running),
                                       ("completed", run.id, TaskStatus.succeeded)):
            state.database.save_task(Task(id=task_id, project_id=pid, task_type=TaskType.isolated_vspaero,
                                          status=status, payload={"agent_run_id": owner}))
        state.a3store.append_event(tid, "tool_result", {"tool": "analysis_submit", "ok": True, "data": {"run_id": "owned"}}, run.id)
        cancelled = []
        state.runner.cancel = lambda task_id: cancelled.append(task_id) or object()
        Runtime(state, state.a3store)._finish_cancelled(state.a3store.get_thread(tid), run)
        assert cancelled == ["owned"]
        last = state.a3store.list_events(tid, after=500)[-1]
        assert last.payload == {"status": "cancelled", "cancelled_tasks": ["owned"]}


def test_thread_can_be_renamed_and_deleted():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        state.a3store.append_event(tid, "user_message", {"text": "hello"})
        renamed = client.patch(f"/api/agent3/threads/{tid}", json={"title": "机翼校核"}).json()
        assert renamed["title"] == "机翼校核"
        listed = client.get("/api/agent3/threads", params={"project_id": pid}).json()
        assert listed[0]["title"] == "机翼校核"
        response = client.delete(f"/api/agent3/threads/{tid}")
        assert response.status_code == 200
        assert client.get(f"/api/agent3/threads/{tid}").status_code == 404
        assert client.get("/api/agent3/threads", params={"project_id": pid}).json() == []
        assert state.a3store.list_events(tid) == []


def test_a_running_thread_cannot_be_deleted():
    with _client() as client:
        pid, tid = _thread(client)
        client.app.state.agent.a3store.set_thread_status(tid, "running")
        response = client.delete(f"/api/agent3/threads/{tid}")
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "THREAD_RUNNING"


def test_tools_declare_and_forward_their_budget():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        from app.agent3.runtime import Runtime
        from app.agent3.tools_impl import build_registry

        runtime = Runtime(state, state.a3store)
        runtime.registry = build_registry(runtime, pid)
        specs = {spec.name: spec for spec in runtime.registry.specs()}
        assert specs["python.run"].timeout_s == 300
        assert specs["model.read_params"].timeout_s in (None, 120.0)

        seen = {}
        class QuietHost:
            def call(self, api, arguments, cancel=None, timeout_s=None):
                seen["timeout"] = timeout_s
                return {"geoms": []}

        state.hosts.connect(QuietHost())
        runtime._tool_timeout = specs["python.run"].timeout_s
        call = __import__("app.agent3.models", fromlist=["ToolCall"]).ToolCall(
            name="python.run", arguments={"code": "print(1)"})
        runtime.registry.execute(call, tid)
        assert seen["timeout"] == 300


def test_a_timeout_is_reported_as_an_observation():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        from app.agent3.runtime import Runtime
        from app.agent3.tools_impl import build_registry
        from app.compute.host import HostError

        runtime = Runtime(state, state.a3store)
        runtime.registry = build_registry(runtime, pid)

        class SlowHost:
            def call(self, api, arguments, cancel=None, timeout_s=None):
                raise HostError(f"{api} timed out after {timeout_s:.0f}s")

        state.hosts.connect(SlowHost())
        call = __import__("app.agent3.models", fromlist=["ToolCall"]).ToolCall(
            name="python.run", arguments={"code": "pass", "timeout_s": 5})
        result = runtime.registry.execute(call, tid)
        assert not result.ok
        assert "timed out after 5s" in (result.error or "")


def test_python_exception_is_a_failed_tool_result():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        from app.agent3.runtime import Runtime
        from app.agent3.tools_impl import build_registry

        runtime = Runtime(state, state.a3store)
        runtime.registry = build_registry(runtime, pid)

        class FailingPython:
            def call(self, api, arguments, cancel=None, timeout_s=None):
                return {"ok": False, "stdout": "", "error": "NameError: missing_variable"}

        state.hosts.connect(FailingPython())
        call = __import__("app.agent3.models", fromlist=["ToolCall"]).ToolCall(
            name="python.run", arguments={"code": "print(missing_variable)"})
        result = runtime.registry.execute(call, tid)
        assert not result.ok
        assert "NameError" in (result.error or "")
        assert result.data["ok"] is False


def test_confirmed_memory_reaches_the_model_context():
    with _client() as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        from app.agent3.models import MemoryItem

        state.a3store.save_memory(MemoryItem(project_id=pid, kind="preference",
                                             text="优先电动", status="approved"))
        state.a3store.save_memory(MemoryItem(project_id=pid, kind="rejected",
                                             text="不要后掠翼", status="rejected"))
        from app.agent3.runtime import Runtime

        runtime = Runtime(state, state.a3store)
        system = runtime._history(tid)[0]["content"]
        assert "优先电动" in system
        assert "不要后掠翼" in system
        assert "do not propose these again" in system


def test_usage_reports_tokens_latency_and_failures():
    with _client() as client:
        pid, _ = _thread(client)
        state = client.app.state.agent
        state.database.save_model_call(pid, {"kind": "chat", "model": "m", "prompt_tokens": 10,
                                             "completion_tokens": 5, "cost_usd": 0.001,
                                             "latency_ms": 100, "ok": True})
        state.database.save_model_call(pid, {"kind": "chat", "model": "m", "prompt_tokens": 20,
                                             "completion_tokens": 8, "cost_usd": 0.002,
                                             "latency_ms": 300, "ok": False, "error": "boom"})
        body = client.get("/api/agent3/usage", params={"project_id": pid}).json()
        assert body["calls"] == 2
        assert body["prompt_tokens"] == 30
        assert body["errors"] == 1
        assert body["latency_p50_ms"] in (100.0, 300.0)
        assert body["by_kind"]["chat"]["calls"] == 2


def test_event_stream_rejects_missing_and_deleted_threads():
    with _client() as client:
        for suffix in ("", "?once=true"):
            response = client.get("/api/agent3/threads/missing/events" + suffix)
            assert response.status_code == 404
            assert response.json()["detail"] == "thread not found"
        _, tid = _thread(client)
        response = client.get(f"/api/agent3/threads/{tid}/events?once=true")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert client.delete(f"/api/agent3/threads/{tid}").status_code == 200
        assert client.get(f"/api/agent3/threads/{tid}/events?once=true").status_code == 404
