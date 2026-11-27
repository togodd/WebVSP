"""Browser uploads for knowledge, Skills, geometry assets and thread attachments."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def _client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(Settings(tmp_path).ensure()))


def _project(client: TestClient) -> str:
    return client.post("/api/projects", json={"name": "uploads"}).json()["id"]


def _zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def test_knowledge_upload_keeps_the_original_filename(tmp_path):
    with _client(tmp_path) as client:
        pid = _project(client)
        response = client.post("/api/agent3/knowledge/upload", params={"project_id": pid},
                               files={"file": ("Sref Guide.md", b"# Sref\n\nReference area.\n", "text/markdown")})
        assert response.status_code == 200, response.text
        sources = client.get("/api/agent3/knowledge/sources", params={"project_id": pid}).json()
        assert sources[0]["path"].endswith("Sref Guide.md")
        assert sources[0]["status"] == "active"


def test_knowledge_upload_rejects_binary_types(tmp_path):
    with _client(tmp_path) as client:
        pid = _project(client)
        response = client.post("/api/agent3/knowledge/upload", params={"project_id": pid},
                               files={"file": ("scan.docx", b"x", "application/octet-stream")})
        assert response.status_code == 415


def test_skill_zip_install_and_empty_tool_list(tmp_path):
    with _client(tmp_path) as client:
        pid = _project(client)
        archive = _zip({
            "review-skill/SKILL.md": "---\nname: review-skill\ndescription: Review.\nallowed-tools: []\n---\n# Review\n",
            "review-skill/scripts/check.py": "def run(payload):\n    return {'ok': True}\n",
        })
        response = client.post("/api/agent3/skills/upload", params={"project_id": pid},
                               files={"file": ("review.zip", archive, "application/zip")})
        assert response.status_code == 200, response.text
        installed = client.get("/api/agent3/skills", params={"project_id": pid}).json()[0]
        assert installed["name"] == "review-skill"
        assert installed["permissions"] == []
        assert installed["scripts"] == ["check.py"]
        assert Path(installed["path"], "SKILL.md").is_file()


def test_skill_zip_rejects_traversal(tmp_path):
    with _client(tmp_path) as client:
        pid = _project(client)
        archive = _zip({"../evil/SKILL.md": "---\nname: evil\ndescription: x\n---\n"})
        response = client.post("/api/agent3/skills/upload", params={"project_id": pid},
                               files={"file": ("evil.zip", archive, "application/zip")})
        assert response.status_code == 422


def test_asset_upload_and_attachment(tmp_path):
    with _client(tmp_path) as client:
        pid = _project(client)
        asset = client.post("/api/agent3/assets/upload", params={"project_id": pid},
                            files={"file": ("trainer.vsp3", b"model-bytes", "application/octet-stream")})
        assert asset.status_code == 200
        assert asset.json()["revision"] == 1
        thread = client.post("/api/agent3/threads", json={"project_id": pid}).json()["id"]
        attached = client.post(f"/api/agent3/threads/{thread}/attachments",
                               files={"file": ("notes.txt", b"wing span 12.4", "text/plain")})
        assert attached.status_code == 200
        assert "wing span 12.4" in attached.json()["text"]
