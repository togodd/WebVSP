"""Skill lifecycle: install grants nothing; trial then enable; revoke is immediate."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent3 import skills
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
        path = _skill("name: aero-review\ndescription: Review results.\nallowed-tools: vsp_inspect\n")
        installed = client.post("/api/agent3/skills/install",
                                json={"project_id": pid, "path": str(path)}).json()
        assert installed["enabled"] is False
        assert installed["state"] == "installed"
        listed = client.get("/api/agent3/skills", params={"project_id": pid}).json()
        assert listed[0]["enabled"] == 0
        assert listed[0]["permissions"] == ["vsp_inspect"]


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
        path = _skill("name: aero-review\ndescription: Review results.\nallowed-tools: vsp_inspect\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(path)})
        short = client.post("/api/agent3/skills/enable",
                            json={"project_id": pid, "name": "aero-review"})
        assert short.status_code == 409
        trial = client.post("/api/agent3/skills/trial",
                            json={"project_id": pid, "name": "aero-review"}).json()
        assert trial["passed"] is True
        assert len(trial["checks"]) == 3
        assert trial["execution_performed"] is False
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
        first = _skill("name: aero-review\ndescription: v1.\nallowed-tools: vsp_inspect\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(first)})
        client.post("/api/agent3/skills/trial", json={"project_id": pid, "name": "aero-review"})
        client.post("/api/agent3/skills/enable", json={"project_id": pid, "name": "aero-review"})
        second = _skill("name: aero-review\ndescription: v2.\nallowed-tools: vsp_inspect workspace\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(second)})
        compared = client.post("/api/agent3/skills/diff",
                               json={"project_id": pid, "name": "aero-review"}).json()
        assert compared["added_permissions"] == ["workspace"]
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
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    with _client() as client:
        client.app.state.agent.a3llm_override = FakeListChatModel(responses=["OK"])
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
        assert runtime._skills_block(runtime.store.get_thread(thread["id"]))


def test_model_sections_preserve_body_and_ignore_headings_inside_code():
    body = (
        "Read the evidence before using this method.\n\n"
        "# Review ###\n\n"
        "````python\n# This is Python, not a skill section.\n```\n## Still code.\n````\n\n"
        "## 收敛校核\n\n"
        "~~~md\n# A Markdown sample\n~~~\n\n"
        "## 收敛校核\n\nCite the fine-mesh run ID."
    )
    full = skills.model_sections(body)
    assert full == {"body": body, "section": None, "sections": [
        {"index": 1, "heading": None, "level": 0},
        {"index": 2, "heading": "Review", "level": 1},
        {"index": 3, "heading": "收敛校核", "level": 2},
        {"index": 4, "heading": "收敛校核", "level": 2},
    ]}
    slices = [skills.model_sections(body, entry["index"]) for entry in full["sections"]]
    assert "".join(result["body"] for result in slices) == body
    assert "## Still code." in slices[1]["body"]
    assert slices[-1] == {
        "body": "## 收敛校核\n\nCite the fine-mesh run ID.",
        "section": 4, "sections": full["sections"],
    }


def test_model_sections_handles_a_skill_without_markdown_headings():
    body = "Cite the geometry snapshot ID."
    assert skills.model_sections(body, 1) == {
        "body": body, "section": 1, "sections": [{"index": 1, "heading": None, "level": 0}],
    }
    assert skills.model_sections("") == {"body": "", "section": None, "sections": []}


def test_model_sections_accepts_numeric_and_unambiguous_heading_selectors():
    body = "# Review\n\nCite the run ID.\n\n## 收敛校核\n\nUse the fine mesh.\n\n## 结果\n\nReport."
    assert skills.model_sections(body, "1")["section"] == 1
    assert skills.model_sections(body, "Review")["section"] == 1
    assert skills.model_sections(body, "结果")["body"] == "## 结果\n\nReport."
    with pytest.raises(ValueError, match="匹配多个分节"):
        skills.model_sections(body + "\n\n## 结果\n\nDuplicate.", "结果")
    with pytest.raises(ValueError, match="可用标题"):
        skills.model_sections(body, "missing")


def test_model_sections_fuzzy_matches_a_compound_native_topic():
    body = (
        "## Native SDK\n\nBuild with vspkit.\n\n"
        "## Single-panel wings resolve the station for you\n\nUse station 1.\n\n"
        "## Airfoils and controls\n\nLoad the .dat file.\n"
    )
    result = skills.model_sections(body, "native-airfoil-and-stations")
    assert result["matched_sections"] == [1, 2, 3]
    assert "vspkit" in result["body"]
    assert "station 1" in result["body"]
    assert ".dat" in result["body"]


@pytest.mark.parametrize("selector", [0, -1, 2, False, True, 1.0])
def test_model_sections_rejects_out_of_range_and_noninteger_selectors(selector):
    with pytest.raises(ValueError, match="可用分段数：1"):
        skills.model_sections("# Review\n\nCite the run ID.", selector)


def test_pinned_builtin_skill_reference_has_verified_digest(tmp_path):
    from app.agent3.store import AgentStore
    store = AgentStore(tmp_path / "skills.db")
    skills.ensure_builtin_skills(store)
    catalogue = skills.list_skills(store, "project")
    digest = next(s["digest"] for s in catalogue if s["name"] == "openvsp-native-modeling")
    loaded = skills.load(store, "project", "openvsp-native-modeling", digest=digest)
    assert loaded["digest"] == digest and "vk.help()" in loaded["body"]
    reference = skills.load_reference(Path(loaded["path"]), "parameters.md")
    assert reference["body"] and "parameters.md" in loaded["references"]



def test_every_declared_permission_names_a_registered_tool():
    from app.agent3.model_tools import ACTIONS, DIRECT
    assert skills.KNOWN_PERMISSIONS == set(ACTIONS) | set(DIRECT)



def test_trial_rejects_executable_packages_without_granting_permissions():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "methods"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review.\n")
        (path / "scripts").mkdir()
        (path / "scripts/check.py").write_text("raise RuntimeError('must not execute')")
        installed = client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(path)})
        assert installed.status_code == 200
        result = client.post("/api/agent3/skills/trial", json={"project_id": pid, "name": "aero-review"}).json()
        assert not result["passed"] and result["execution_performed"] is False
        assert client.post("/api/agent3/skills/enable", json={"project_id": pid, "name": "aero-review"}).status_code == 409


@pytest.mark.parametrize("change", ["manifest", "script"])
def test_enable_rechecks_package_after_successful_trial(change):
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "methods"}).json()["id"]
        path = _skill("name: aero-review\ndescription: Review.\n")
        client.post("/api/agent3/skills/install", json={"project_id": pid, "path": str(path)})
        assert client.post("/api/agent3/skills/trial", json={"project_id": pid, "name": "aero-review"}).json()["passed"]
        if change == "manifest":
            with (path / "SKILL.md").open("a") as stream:
                stream.write("\nChanged after validation.\n")
        else:
            (path / "scripts").mkdir()
            (path / "scripts/check.py").write_text("raise RuntimeError('must not execute')")
        assert client.post("/api/agent3/skills/enable", json={"project_id": pid, "name": "aero-review"}).status_code == 409


def test_retired_builtin_is_archived_and_digest_readable_without_executable_aliases(tmp_path):
    import json
    from app.agent3.store import AgentStore

    store = AgentStore(tmp_path / "agent.db")
    package = _skill("name: aero-review\ndescription: Historical.\nallowed-tools: design_candidate_analyze\n")
    manifest = skills.parse_skill(package / "SKILL.md", allow_retired=True)
    archived = tmp_path / "builtin-skills" / ("aero-review-" + manifest["digest"])
    archived.parent.mkdir()
    package.rename(archived)
    with store._connect() as connection:
        connection.execute("INSERT INTO a3_skills(id,project_id,name,version,path,enabled,digest,permissions,created_at,state) VALUES('old','reference','aero-review','old',?,1,?,?,'now','enabled')",
            (str(archived), manifest["digest"], json.dumps(["design_candidate_analyze"])))
    skills.ensure_builtin_skills(store)
    assert skills.load(store, "project", "aero-review") is None
    historical = skills.load(store, "project", "aero-review", digest=manifest["digest"])
    assert historical["allowed_tools"] == []
    assert historical["unavailable_tools"] == ["design_candidate_analyze"]
    assert archived.is_dir()
    assert "design_candidate_analyze" not in skills.KNOWN_PERMISSIONS



def test_builtin_skills_name_only_real_tools():
    """A skill that names a missing tool teaches the model a call that always fails."""
    import re
    from pathlib import Path

    from app.agent3.tools import exposed_name

    root = Path(__file__).resolve().parents[2] / "skills"
    from app.agent3.model_tools import ACTIONS, DIRECT
    tools = set(skills.KNOWN_PERMISSIONS) | set(ACTIONS) | set(DIRECT) | {exposed_name(name) for name in skills.KNOWN_PERMISSIONS}
    # Argument and identifier examples, not tool calls.
    fields = {"candidate_ref", "candidate_a", "candidate_b", "model_ref", "geometry_id", "geometry_ids",
              "base_ref", "task_id", "run_id", "thread_id", "project_id", "call_id", "evidence_refs",
              "skill_id", "snapshot_sha256", "parameter_ref", "section_index", "surface_index",
                  "design_binding", "candidate_label", "model_summary"}
    pattern = re.compile(r"\b(?:design|workspace|analysis|model|geometry|engineering|skill|kb|task|artifact|"
                         r"evidence|candidate|context|capability)_[a-z][a-z0-9_]*\b")
    seen = set()
    for path in sorted(root.glob("*/SKILL.md")):
        seen.update(pattern.findall(path.read_text(encoding="utf-8")))
    assert seen - fields - tools == set(), f"skills name unknown tools: {sorted(seen - fields - tools)}"

def test_every_executable_skill_recipe_matches_the_live_tool_contract(tmp_path):
    """Skill JSON stays pasteable: validate it through the same resolver the model uses."""
    import json
    import re
    from types import SimpleNamespace

    from app.agent3.model_tools import resolve_call
    from app.agent3.models import ToolCall
    from app.agent3.store import AgentStore
    from app.agent3.tool_output import project_output
    from app.agent3.tools_impl import build_registry
    from app.artifacts.store import ArtifactStore
    from app.domain.schemas import Project
    from app.store.sqlite_store import Database

    database = Database(tmp_path / "recipes.db")
    database.init()
    database.save_project(Project(id="project", name="Recipe validation"))
    runtime = SimpleNamespace(
        state=SimpleNamespace(database=database, artifacts=ArtifactStore(tmp_path / "artifacts")),
        store=AgentStore(tmp_path / "agents.db"),
        _browser_binding=True,
        _browser_session="session",
        browser_call=lambda *args, **kwargs: None,
    )
    registry = build_registry(runtime, "project")
    recipes = []
    skills_root = Path(__file__).resolve().parents[2] / "skills"
    skills.ensure_builtin_skills(runtime.store)
    for path in skills_root.glob("*/SKILL.md"):
        assert path.stat().st_size < 2800
        call = resolve_call(registry, ToolCall(name="knowledge", arguments={
            "action": "skill_load", "name": path.parent.name,
        }))
        loaded = registry.execute(call, "thread")
        assert loaded.ok and loaded.data.get("body"), loaded
        projected, truncated = project_output(loaded.model_dump())
        assert not truncated and json.loads(projected)["data"]["body"] == loaded.data["body"]
    for path in sorted([*skills_root.glob("*/SKILL.md"), *skills_root.glob("*/references/*.md")]):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r'Recipe: ([a-z_]+)(?:\(action="([a-z_]+)"\))?\n```json\n(.*?)\n```', text, re.S):
            recipes.append((path.parent.name, match.group(1), json.loads(match.group(3))))
    assert len(recipes) >= 9
    for skill, tool, payload in recipes:
        resolved = resolve_call(registry, ToolCall(name=tool, arguments=payload))
        assert resolved.name, skill
        if tool == "flight_mechanics":
            proof = registry.execute(resolved, "thread")
            assert proof.ok, proof



def test_agent_context_keeps_system_prompt_stable_and_appends_transient_state():
    from types import SimpleNamespace

    from langchain.agents.middleware.types import ModelRequest
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.agent3.agent_context import AGENT_PROMPT, AgentContextMiddleware

    task = {'status': 'active', 'objective': 'Design', 'budget': {'model_used': 1, 'model_limit': 20}}
    owner = SimpleNamespace(
        state=SimpleNamespace(hosts=None),
        tasks=SimpleNamespace(current=lambda _: task),
        _skills_block=lambda _: 'Stable skill metadata',
        _memory_block=lambda _: 'Approved memory',
    )
    middleware = AgentContextMiddleware(owner, SimpleNamespace(id='thread', project_id='project'))
    system = SystemMessage(content=middleware.system_prompt)
    messages = [HumanMessage(content='Design request')]
    request = ModelRequest(model=None, messages=messages, system_message=system)
    first = middleware.wrap_model_call(request, lambda current: current)
    task['budget']['model_used'] = 2
    second = middleware.wrap_model_call(request, lambda current: current)
    assert len(AGENT_PROMPT.encode()) < 2200
    assert first.system_message is second.system_message is system
    assert system.content.endswith('Stable skill metadata')
    assert first.messages[:-1] == second.messages[:-1] == messages
    assert '"model_used": 1' in first.messages[-1].content
    assert '"model_used": 2' in second.messages[-1].content
    assert 'Approved memory' in second.messages[-1].content
    assert len(request.messages) == 1


def test_native_modeling_skill_documents_current_core_signatures():
    import ast

    source = Path(__file__).resolve().parents[3] / 'web/frontend/src/python/python/vspkit.py'
    helpers = {node.name: node for node in ast.parse(source.read_text()).body if isinstance(node, ast.FunctionDef)}
    skill = Path(__file__).resolve().parents[2] / 'skills/openvsp-native-modeling/SKILL.md'
    text = skill.read_text()
    for name in ('add_wing', 'add_fuselage', 'add_control_surface', 'add_prop',
                 'set_mass_props', 'set_airfoil', 'configure_vspaero'):
        signature = next(line.removeprefix('vk.') for line in text.splitlines() if line.startswith(f'vk.{name}('))
        documented = ast.parse(f'def {signature}: ...').body[0]
        assert ast.dump(documented.args) == ast.dump(helpers[name].args)
