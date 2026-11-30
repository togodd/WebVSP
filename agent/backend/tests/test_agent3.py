"""Agent 3.0 runtime: threads, events, approvals and resources."""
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
    # Keep tests offline: a configured key would call the real provider.
    client.app.state.agent.llm = ChatClient(LLMConfig(base_url="http://127.0.0.1:9", api_key="",
                                                      model="test", session="t"))
    return client


def _project(client: TestClient) -> str:
    return client.post("/api/projects", json={"name": "agent3"}).json()["id"]


def test_thread_turn_streams_events():
    with _client() as client:
        pid = _project(client)
        client.app.state.agent.a3llm_override = answer_model("你好")
        thread = client.post("/api/agent3/threads", json={"project_id": pid, "title": "t"}).json()
        events = run_turn(client, thread["id"], "你好")
        types = [event["type"] for event in events]
        assert types[0] == "run_state"
        assert "user_message" in types
        assert "assistant_message" in types
        events = client.get(f"/api/agent3/threads/{thread['id']}").json()["events"]
        assert [event["seq"] for event in events] == sorted(event["seq"] for event in events)
        stream = client.get(f"/api/agent3/threads/{thread['id']}/events",
                            params={"after": 0, "once": True})
        assert stream.status_code == 200
        assert "event: user_message" in stream.text


def test_write_tools_wait_for_approval_and_resume():
    with _client() as client:
        pid = _project(client)
        client.app.state.agent.a3llm_override = tool_then_answer_model(
            "memory_propose", {"text": "优先电动", "kind": "preference"}, answer="已提交")
        thread = client.post("/api/agent3/threads", json={"project_id": pid}).json()
        events = run_turn(client, thread["id"], "记住我偏好电动")
        types = [event["type"] for event in events]
        assert "approval_requested" in types
        approval = next(event for event in events if event["type"] == "approval_requested")
        decided = client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                              json={"approved": True}).json()
        assert decided["approval"]["status"] == "approved"
        from tests.agent3_helpers import wait_for_events
        wait_for_events(client, thread["id"], after=approval["seq"])
        memory = client.get("/api/agent3/memory", params={"project_id": pid}).json()
        assert memory and memory[0]["status"] == "proposed"


def test_knowledge_ingest_and_search_returns_sources():
    with _client() as client:
        pid = _project(client)
        docs = Path(tempfile.mkdtemp()) / "handbook.md"
        docs.write_text("# 参考面积\n\n比较升阻系数前，应确认 Sref 定义相同。\n", encoding="utf-8")
        ingest = client.post("/api/agent3/knowledge/ingest",
                             json={"project_id": pid, "path": str(docs)}).json()
        assert ingest["chunks"] >= 1
        hits = client.post("/api/agent3/knowledge/search",
                           json={"project_id": pid, "query": "Sref"}).json()["results"]
        assert hits and hits[0]["source_path"] == str(docs.resolve())
        other = client.post("/api/agent3/knowledge/search",
                            json={"project_id": "other", "query": "Sref"}).json()["results"]
        assert other == []


def test_skill_install_validates_and_lists():
    with _client() as client:
        pid = _project(client)
        directory = Path(tempfile.mkdtemp()) / "aero-review"
        directory.mkdir()
        (directory / "SKILL.md").write_text(
            "---\nname: aero-review\ndescription: Review VSPAERO results.\n---\nCheck convergence.\n",
            encoding="utf-8")
        installed = client.post("/api/agent3/skills/install",
                                json={"project_id": pid, "path": str(directory)}).json()
        assert installed["name"] == "aero-review"
        assert installed["enabled"] is False
        listed = client.get("/api/agent3/skills", params={"project_id": pid}).json()
        assert listed[0]["enabled"] == 0


def test_asset_and_memory_lifecycle():
    with _client() as client:
        pid = _project(client)
        asset = client.post("/api/agent3/assets", json={"project_id": pid, "name": "uav",
                                                        "artifact_id": "a1", "revision": 2}).json()
        assert asset["revision"] == 2
        assets = client.get("/api/agent3/assets", params={"project_id": pid}).json()
        assert assets[0]["name"] == "uav"
        item = client.post("/api/agent3/memory", json={"project_id": pid, "text": "优先电动"}).json()
        client.post(f"/api/agent3/memory/{item['id']}/decide", json={"approved": True})
        approved = client.get("/api/agent3/memory", params={"project_id": pid, "status": "approved"}).json()
        assert approved and approved[0]["text"] == "优先电动"


def test_asset_can_be_registered_from_the_projects_geometry():
    with _client() as client:
        pid = _project(client)
        state = client.app.state.agent
        state.database.save_artifact(state.artifacts.create(
            artifact_id="geo-1", project_id=pid, artifact_type="geometry_vsp3",
            data=b"model", metadata={"checks": {"wing.span": True}}))
        first = client.post("/api/agent3/assets/from-project",
                            json={"project_id": pid, "name": "uav"}).json()
        assert first["revision"] == 1
        second = client.post("/api/agent3/assets/from-project",
                             json={"project_id": pid, "name": "uav"}).json()
        assert second["revision"] == 2
        listed = client.get("/api/agent3/assets", params={"project_id": pid}).json()
        assert {row["revision"] for row in listed} == {1, 2}


def test_asset_registration_needs_a_geometry():
    with _client() as client:
        pid = _project(client)
        response = client.post("/api/agent3/assets/from-project", json={"project_id": pid})
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "NO_GEOMETRY"


def test_memory_can_be_forgotten():
    with _client() as client:
        pid = _project(client)
        item = client.post("/api/agent3/memory", json={"project_id": pid, "text": "优先电动"}).json()
        client.post(f"/api/agent3/memory/{item['id']}/decide", json={"approved": True})
        client.post(f"/api/agent3/memory/{item['id']}/forget")
        approved = client.get("/api/agent3/memory", params={"project_id": pid, "status": "approved"}).json()
        assert approved == []
        forgotten = client.get("/api/agent3/memory", params={"project_id": pid, "status": "forgotten"}).json()
        assert forgotten[0]["text"] == "优先电动"


def test_provider_endpoint_never_reveals_the_key():
    with _client() as client:
        body = client.get("/api/agent3/provider").json()
        assert "api_key" not in body
        assert body["key_present"] in (True, False)
        assert body["model"]
