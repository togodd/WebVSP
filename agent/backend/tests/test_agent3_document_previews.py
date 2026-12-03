"""Project-scoped, bounded and read-only document previews."""

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        yield client


def test_skill_reference_within_package_and_size_bound(client, tmp_path):
    package = tmp_path / "fixture-method"
    references = package / "references"
    references.mkdir(parents=True)
    (package / "SKILL.md").write_text(
        "---\nname: fixture-method\ndescription: Fixture method\nversion: 1.0.0\n---\n# Method\n",
        encoding="utf-8",
    )
    (references / "method.md").write_text("# Method reference", encoding="utf-8")
    (references / "oversize.md").write_bytes(b"a" * (32 * 1024 + 1))
    (package / "outside.md").write_text("Outside the reference directory", encoding="utf-8")
    (references / "link.md").symlink_to(package / "outside.md")
    registered = client.post("/api/agent3/skills/install", json={"project_id": "p1", "path": str(package)})
    assert registered.status_code == 200
    url = f"/api/agent3/skills/{registered.json()['id']}/reference"
    assert client.get(url, params={"project_id": "p1", "path": "method.md"}).json()["body"] == "# Method reference"
    for invalid in ("../outside.md", "link.md", str(references / "method.md"), "oversize.md"):
        assert client.get(url, params={"project_id": "p1", "path": invalid}).status_code == 422
    assert client.get(url, params={"project_id": "p2", "path": "method.md"}).status_code == 404


def test_knowledge_preview_scopes_active_text_and_bounds_utf8(client, tmp_path):
    fixtures = [
        ("public", "reference", "active", "public.md", b"# References"),
        ("private", "p1", "active", "private.markdown", b"x" * (64 * 1024 - 1) + "\u7ffc".encode()),
        ("archived", "p1", "removed", "removed.txt", b"historical"),
        ("pdf", "p1", "active", "manual.pdf", b"%PDF"),
        ("binary", "p1", "active", "wrong.txt", b"\x00\xFF\x00"),
    ]
    store = client.app.state.agent.a3store
    with store._connect() as connection:
        for source_id, project, status, filename, content in fixtures:
            file = tmp_path / filename
            file.write_bytes(content)
            connection.execute(
                "INSERT INTO a3_knowledge_sources(id,project_id,collection,path,status,created_at)"
                " VALUES(?,?,'default',?,?,datetime('now'))", (source_id, project, str(file), status),
            )

    def read(source, project="p1"):
        return client.get(f"/api/agent3/knowledge/sources/{source}/content", params={"project_id": project})

    assert read("public", "p2").json()["body"] == "# References"
    private = read("private").json()
    assert private["truncated"] and len(private["body"]) == 64 * 1024 - 1
    assert read("private", "p2").status_code == 404
    assert read("archived").status_code == 404
    assert read("pdf").status_code == read("binary").status_code == 415
