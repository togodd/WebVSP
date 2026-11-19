"""Agent 3.0 runtime: threads, events, approvals and resources."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.models.client import ChatClient, LLMConfig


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
        thread = client.post("/api/agent3/threads", json={"project_id": pid, "title": "t"}).json()
        result = client.post(f"/api/agent3/threads/{thread['id']}/turns",
                             json={"text": "你好"}).json()
        types = [event["type"] for event in result["events"]]
        assert types[0] == "user_message"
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
        thread = client.post("/api/agent3/threads", json={"project_id": pid}).json()
        # The rule planner asks for a memory proposal, a write effect.
        result = client.post(f"/api/agent3/threads/{thread['id']}/turns",
                             json={"text": "记住我偏好电动"}).json()
        types = [event["type"] for event in result["events"]]
        assert "approval_requested" in types
        approval = next(event for event in result["events"] if event["type"] == "approval_requested")
        decided = client.post(f"/api/agent3/approvals/{approval['payload']['approval_id']}",
                              json={"approved": True}).json()
        assert decided["approval"]["status"] == "approved"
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
                                json={"project_id": pid, "path": str(directory), "enable": True}).json()
        assert installed["name"] == "aero-review"
        listed = client.get("/api/agent3/skills", params={"project_id": pid}).json()
        assert listed[0]["enabled"] == 1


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
