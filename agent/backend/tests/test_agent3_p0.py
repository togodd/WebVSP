"""P0 guarantees: a result belongs to its job, approvals fire once, context survives."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.models.client import ChatClient, LLMConfig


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
        result = client.post(f"/api/agent3/threads/{tid}/turns",
                             json={"text": "查看作业状态"}).json()
        assert result["run"] is not None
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
        result = client.post(f"/api/agent3/threads/{tid}/turns",
                             json={"text": "记住我偏好电动"}).json()
        approval = next(e for e in result["events"] if e["type"] == "approval_requested")
        first = client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                            json={"approved": True})
        assert first.status_code == 200
        second = client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                             json={"approved": True})
        assert second.status_code == 409
        assert second.json()["detail"]["code"] == "APPROVAL_ALREADY_DECIDED"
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
        result = client.post(f"/api/agent3/threads/{tid}/turns",
                             json={"text": "记住我偏好电动"}).json()
        approval = next(e for e in result["events"] if e["type"] == "approval_requested")
        stored = client.app.state.agent.a3store.get_approval(approval["payload"]["approval_id"])
        assert "__state" not in stored.call.arguments
