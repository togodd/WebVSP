"""Skill lifecycle: install grants nothing; trial then enable; revoke is immediate."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def _client() -> TestClient:
    return TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))


def _skill(front: str, body: str = "Check convergence.\n") -> Path:
    directory = Path(tempfile.mkdtemp()) / "aero-review"
    directory.mkdir()
    (directory / "SKILL.md").write_text(f"---\n{front}---\n{body}", encoding="utf-8")
    return directory


def test_install_does_not_grant_permission():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "sk"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review results.\nallowed-tools: analysis.status\n")
        installed = client.post("/api/agent3/skills/install",
                                json={"project_id": pid, "path": str(path)}).json()
        assert installed["enabled"] is False
        assert installed["state"] == "installed"
        listed = client.get("/api/agent3/skills", params={"project_id": pid}).json()
        assert listed[0]["enabled"] == 0
        assert listed[0]["permissions"] == ["analysis.status"]


def test_installing_with_enable_is_refused_until_trialled():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "sk"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review results.\n")
        response = client.post("/api/agent3/skills/install",
                               json={"project_id": pid, "path": str(path), "enable": True})
        assert response.status_code == 422
        assert "试跑" in response.text


def test_unknown_tool_in_allowed_tools_is_rejected_at_install():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "sk"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review results.\nallowed-tools: nuclear.launch\n")
        response = client.post("/api/agent3/skills/install",
                               json={"project_id": pid, "path": str(path)})
        assert response.status_code == 422
        assert "unknown tools" in response.text


def test_trial_then_enable_and_revoke():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "sk"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review results.\nallowed-tools: analysis.status\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(path)})
        short = client.post("/api/agent3/skills/enable",
                            json={"project_id": pid, "name": "aero-review"})
        assert short.status_code == 409
        trial = client.post("/api/agent3/skills/trial",
                            json={"project_id": pid, "name": "aero-review"}).json()
        assert trial["passed"] is True
        assert len(trial["fixtures"]) == 4
        enabled = client.post("/api/agent3/skills/enable",
                              json={"project_id": pid, "name": "aero-review"}).json()
        assert enabled["enabled"] is True
        client.post("/api/agent3/skills/revoke", json={"project_id": pid, "name": "aero-review"})
        listed = client.get("/api/agent3/skills", params={"project_id": pid}).json()
        assert listed[0]["enabled"] == 0
        assert listed[0]["state"] == "revoked"


def test_diff_reports_new_permissions():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "sk"}).json()["id"]
        first = _skill("name: aero-review\ndescription: v1.\nallowed-tools: analysis.status\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(first)})
        client.post("/api/agent3/skills/trial", json={"project_id": pid, "name": "aero-review"})
        client.post("/api/agent3/skills/enable", json={"project_id": pid, "name": "aero-review"})
        second = _skill("name: aero-review\ndescription: v2.\nallowed-tools: analysis.status workspace.write\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(second)})
        compared = client.post("/api/agent3/skills/diff",
                               json={"project_id": pid, "name": "aero-review"}).json()
        assert compared["added_permissions"] == ["workspace.write"]
        assert compared["enabled"]["version"] == "local"


def test_standard_skill_with_block_scalar_description_imports():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "std"}).json()["id"]
        path = _skill("name: academy-guide\ndescription: >\n  First line of the description.\n  Second line.\n")
        installed = client.post("/api/agent3/skills/install",
                                json={"project_id": pid, "path": str(path)}).json()
        assert installed["description"] == "First line of the description. Second line."
        assert installed["description"] != ">"


def test_imported_skill_body_reaches_the_model_context():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "ctx"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review results.\n",
                      body="Always cite the sweep job id.\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(path)})
        client.post("/api/agent3/skills/trial", json={"project_id": pid, "name": "aero-review"})
        client.post("/api/agent3/skills/enable", json={"project_id": pid, "name": "aero-review"})
        thread = client.post("/api/agent3/threads", json={"project_id": pid}).json()
        from app.agent3.runtime import Runtime

        runtime = Runtime(client.app.state.agent, client.app.state.agent.a3store)
        system = runtime._history(thread["id"])[0]["content"]
        assert "aero-review" in system
        assert "Always cite the sweep job id" not in system
        loaded = client.post("/api/agent3/threads/%s/turns" % thread["id"],
                             json={"text": "载入 aero-review"})
        assert loaded.status_code == 202


def test_shell_scripts_are_rejected():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "sk"}).json()["id"]
        path = _skill("name: legacy-pack\ndescription: Old style.\n")
        (path / "scripts").mkdir()
        (path / "scripts" / "run.sh").write_text("#!/bin/bash\necho hi\n", encoding="utf-8")
        response = client.post("/api/agent3/skills/install",
                               json={"project_id": pid, "path": str(path)})
        assert response.status_code == 422
        assert "只能包含 Python 脚本" in response.text


def test_python_scripts_are_listed_after_install():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "sk"}).json()["id"]
        path = _skill("name: wing-check\ndescription: Wing check.\n")
        (path / "scripts").mkdir()
        (path / "scripts" / "check.py").write_text(
            "def run(payload):\n    return {'verdict': 'pass'}\n", encoding="utf-8")
        installed = client.post("/api/agent3/skills/install",
                                json={"project_id": pid, "path": str(path)}).json()
        assert installed["scripts"] == ["check.py"]
        listed = client.get("/api/agent3/skills", params={"project_id": pid}).json()
        assert listed[0]["scripts"] == ["check.py"]


def test_enabled_skill_history_is_metadata_only_until_skill_load():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "ctx"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review results.\n",
                      body="Private procedure detail: cite job id.\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(path)})
        client.post("/api/agent3/skills/trial", json={"project_id": pid, "name": "aero-review"})
        client.post("/api/agent3/skills/enable", json={"project_id": pid, "name": "aero-review"})
        thread = client.post("/api/agent3/threads", json={"project_id": pid}).json()
        from app.agent3.runtime import Runtime
        runtime = Runtime(client.app.state.agent, client.app.state.agent.a3store)
        system = runtime._history(thread["id"])[0]["content"]
        assert "aero-review" in system
        assert "Private procedure detail" not in system
        loaded = client.app.state.agent.a3store
        assert runtime._skills_block(runtime.store.get_thread(thread["id"]))
