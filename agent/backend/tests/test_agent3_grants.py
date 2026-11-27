"""Approval scopes: once, this thread, or the whole project."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from tests.agent3_helpers import run_turn, tool_then_answer_model


def _client(tool: str = "memory_propose") -> TestClient:
    client = TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))
    client.app.state.agent.a3llm_override = tool_then_answer_model(
        tool, {"text": "优先电动", "kind": "preference"}, answer="已提交")
    return client


def _thread(client: TestClient) -> tuple[str, str]:
    pid = client.post("/api/projects", json={"name": "grants"}).json()["id"]
    tid = client.post("/api/agent3/threads", json={"project_id": pid}).json()["id"]
    return pid, tid


def _ask(client: TestClient, tid: str) -> list[dict]:
    return run_turn(client, tid, "记住我偏好电动")


def test_once_scope_asks_again_next_turn():
    with _client() as client:
        pid, tid = _thread(client)
        events = _ask(client, tid)
        approval = next(e for e in events if e["type"] == "approval_requested")
        client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                    json={"approved": True, "scope": "once"})
        assert client.get("/api/agent3/grants", params={"project_id": pid}).json() == []
        again = _ask(client, tid)
        assert any(e["type"] == "approval_requested" for e in again)


def test_thread_scope_skips_the_next_approval():
    with _client() as client:
        pid, tid = _thread(client)
        events = _ask(client, tid)
        approval = next(e for e in events if e["type"] == "approval_requested")
        decided = client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                              json={"approved": True, "scope": "thread"}).json()
        assert decided["grant"]["scope"] == "thread"
        second = _ask(client, tid)
        assert not any(e["type"] == "approval_requested" for e in second)
        assert any(e["type"] == "assistant_message" for e in second)


def test_project_scope_covers_other_threads_of_the_same_project():
    with _client() as client:
        pid, tid = _thread(client)
        events = _ask(client, tid)
        approval = next(e for e in events if e["type"] == "approval_requested")
        client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                    json={"approved": True, "scope": "project"})
        other = client.post("/api/agent3/threads", json={"project_id": pid}).json()["id"]
        events = _ask(client, other)
        assert not any(e["type"] == "approval_requested" for e in events)


def test_revoking_a_grant_restores_the_approval():
    with _client() as client:
        pid, tid = _thread(client)
        events = _ask(client, tid)
        approval = next(e for e in events if e["type"] == "approval_requested")
        client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                    json={"approved": True, "scope": "thread"})
        grant = client.get("/api/agent3/grants", params={"project_id": pid}).json()[0]
        client.delete(f"/api/agent3/grants/{grant['id']}")
        again = _ask(client, tid)
        assert any(e["type"] == "approval_requested" for e in again)


def test_a_project_grant_silences_a_per_call_tool():
    """A tool with approval="once" must still honour a remembered scope."""
    with _client() as client:
        pid, tid = _thread(client)
        events = _ask(client, tid)
        approval = next(e for e in events if e["type"] == "approval_requested")
        client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                    json={"approved": True, "scope": "project"})
        grants = client.get("/api/agent3/grants", params={"project_id": pid}).json()
        assert grants and grants[0]["scope"] == "project"
        second = _ask(client, tid)
        assert not any(e["type"] == "approval_requested" for e in second)
        assert client.get("/api/agent3/grants", params={"project_id": pid}).json()
