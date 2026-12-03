"""Resource-panel API contracts: uploads, source visibility and custom toggles."""
from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent3 import knowledge
from app.api.main import create_app
from app.config import Settings


def _client() -> TestClient:
    return TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))


def _project(client: TestClient) -> str:
    return client.post("/api/projects", json={"name": "resources"}).json()["id"]


def _zip(skill_name: str, body: str) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as bundle:
        bundle.writestr(
            f"{skill_name}/SKILL.md",
            f"---\nname: {skill_name}\ndescription: Uploaded package.\n---\n\n{body}\n",
        )
    return stream.getvalue()


def test_zip_upload_auto_enables_a_method_only_package():
    with _client() as client:
        pid = _project(client)
        response = client.post(
            "/api/agent3/skills/upload",
            params={"project_id": pid},
            files={"file": ("rules.zip", _zip("zip-rules", "Check the wing span."), "application/zip")},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "zip-rules"
        assert data["enabled"] is True
        assert data["builtin"] is False
        assert data["source"] == "custom"


def test_knowledge_sources_default_to_active_and_can_include_history():
    with _client() as client:
        pid = _project(client)
        path = Path(tempfile.mkdtemp()) / "handbook.md"
        path.write_text("# Handbook\n\nActive source.\n", encoding="utf-8")
        source = knowledge.ingest(client.app.state.agent.a3store, pid, "default", path)
        knowledge.remove(client.app.state.agent.a3store, source["source_id"])
        active = client.get("/api/agent3/knowledge/sources", params={"project_id": pid}).json()
        assert active == []
        history = client.get("/api/agent3/knowledge/sources", params={
            "project_id": pid, "include_inactive": "true",
        }).json()
        assert history and history[0]["status"] == "removed"


def test_custom_toggle_and_delete_reject_foreign_or_missing_ids():
    with _client() as client:
        pid = _project(client)
        other = _project(client)
        created = client.post("/api/agent3/skills/create", json={
            "project_id": pid, "name": "owned-rules",
            "description": "Owned by the first project.", "body": "Use the checklist.",
        }).json()
        assert client.post(f"/api/agent3/skills/{created['id']}/toggle",
                           json={"project_id": other, "enabled": False}).status_code == 404
        assert client.delete(f"/api/agent3/skills/{created['id']}",
                             params={"project_id": other}).status_code == 404
        assert client.delete("/api/agent3/skills/missing",
                             params={"project_id": pid}).status_code == 404
        assert client.get("/api/agent3/skills/missing/content",
                          params={"project_id": pid}).status_code == 404


def test_grant_list_and_revoke_remain_compatible():
    with _client() as client:
        pid = _project(client)
        store = client.app.state.agent.a3store
        grant = store.add_grant(pid, "thread", "workspace", "project")
        listed = client.get("/api/agent3/grants", params={"project_id": pid}).json()
        assert [item["id"] for item in listed] == [grant["id"]]
        assert client.delete(f"/api/agent3/grants/{grant['id']}").status_code == 200
        assert client.get("/api/agent3/grants", params={"project_id": pid}).json() == []
