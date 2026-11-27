"""The shared reference library: standards searchable from every project."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.agent3 import knowledge, skills
from app.api.main import create_app
from app.config import Settings


def _client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(Settings(tmp_path).ensure()))


def _project(client: TestClient, name: str) -> str:
    return client.post("/api/projects", json={"name": name}).json()["id"]


def test_reference_documents_are_searchable_from_any_project(tmp_path):
    with _client(tmp_path) as client:
        project = _project(client, "design")
        uploaded = client.post("/api/agent3/knowledge/upload", params={"project_id": "reference"},
                               files={"file": ("CG Handbook.md", b"# Balance\n\nEmpty weight centre of gravity.\n",
                                               "text/markdown")})
        assert uploaded.status_code == 200, uploaded.text
        result = client.post("/api/agent3/knowledge/search",
                             json={"project_id": project, "query": "centre of gravity", "limit": 3})
        assert result.status_code == 200
        citations = result.json()["citations"]
        assert any(citation["source_path"].endswith("CG Handbook.md") for citation in citations)
        sources = client.get("/api/agent3/knowledge/sources",
                             params={"project_id": project, "include_reference": True}).json()
        assert any(source["project_id"] == "reference" for source in sources)


def test_a_skill_in_reference_is_visible_to_every_project(tmp_path):
    with _client(tmp_path) as client:
        project = _project(client, "design")
        package = tmp_path / "shared-skill"
        package.mkdir()
        (package / "SKILL.md").write_text(
            "---\nname: shared-skill\ndescription: Shared method.\nallowed-tools: []\n---\n# Method\n",
            encoding="utf-8")
        installed = client.post("/api/agent3/skills/install",
                                json={"project_id": "reference", "path": str(package)})
        assert installed.status_code == 200, installed.text
        name = installed.json()["name"]
        client.post("/api/agent3/skills/trial", json={"project_id": "reference", "name": name})
        client.post("/api/agent3/skills/enable", json={"project_id": "reference", "name": name})
        listed = client.get("/api/agent3/skills", params={"project_id": project}).json()
        shared = next(item for item in listed if item["name"] == name)
        assert shared["shared"] is True and shared["enabled"] == 1
        loaded = skills.load(client.app.state.agent.a3store, project, name)
        assert loaded and "Method" in loaded["body"]


def test_reference_scope_is_used_by_the_retriever(tmp_path):
    with _client(tmp_path) as client:
        project = _project(client, "design")
        client.post("/api/agent3/knowledge/upload", params={"project_id": "reference"},
                    files={"file": ("Loads.md", b"# Loads\n\nLimit load factor 3.8.\n", "text/markdown")})
        chunks = knowledge.search(client.app.state.agent.a3store, project, "limit load factor", 3)
        assert chunks
        assert all(chunk.source_path.endswith("Loads.md") for chunk in chunks)
