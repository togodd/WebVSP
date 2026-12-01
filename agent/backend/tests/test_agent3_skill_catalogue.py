"""Every bundled skill must be publishable, accurate and usable by the agent."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.agent3 import skills
from app.agent3.store import AgentStore

SKILL_DIR = Path(__file__).resolve().parents[2] / "skills"
PACKAGES = sorted(path for path in SKILL_DIR.iterdir() if (path / "SKILL.md").is_file())


def test_at_least_the_expected_packages_exist():
    names = {path.name for path in PACKAGES}
    assert names == {"aircraft-sizing", "openvsp-modeling", "aerodynamics-analysis",
                     "stability-and-trim", "aircraft-configurations", "engineering-verification"}


@pytest.mark.parametrize("package", PACKAGES, ids=lambda path: path.name)
def test_every_package_parses_and_grants_no_tools(package):
    manifest = skills.parse_skill(package / "SKILL.md")
    assert manifest["name"] == package.name
    assert manifest["allowed_tools"] == [], "built-in method skills cannot grant tools"
    assert 200 < len(manifest["body"].encode("utf-8")) < 2500
    assert manifest["description"]
    assert not re.search(r"[\u4e00-\u9fff]", manifest["body"])
    assert not re.search(r"\bC(?:[1-9]|1[0-2])\b", manifest["body"])
    references = skills.list_references(package)
    assert references
    for reference in references:
        assert not re.search(r"[\u4e00-\u9fff]", (package / "references" / reference).read_text(encoding="utf-8"))


@pytest.mark.parametrize("package", PACKAGES, ids=lambda path: path.name)
def test_every_package_is_seeded(package):
    import tempfile
    store = AgentStore(Path(tempfile.mkdtemp()) / "agent.db")
    skills.ensure_builtin_skills(store)
    published = {item["name"] for item in skills.list_skills(store, "reference")}
    assert package.name in published, f"{package.name} was never published"


@pytest.mark.parametrize("package", PACKAGES, ids=lambda path: path.name)
def test_python_snippets_compile(package):
    body = (package / "SKILL.md").read_text(encoding="utf-8")
    snippets = re.findall(r"```python\n(.*?)```", body, re.S)
    for snippet in snippets:
        ast.parse(snippet), "a python_run snippet in the skill does not compile"


@pytest.mark.parametrize("package", PACKAGES, ids=lambda path: path.name)
def test_referenced_scripts_exist(package):
    body = (package / "SKILL.md").read_text(encoding="utf-8")
    for relative in re.findall(r"`(scripts/[\w.-]+\.py)`", body):
        assert (package / relative).is_file(), f"{package.name} references missing {relative}"


def test_skills_name_real_tools():
    """A skill that tells the agent to call a tool must use its exposed name."""
    exposed = {"calculate", "python_run", "task_context", "task_update", "tail_sizing", "atmosphere",
               "design_new_base", "design_snapshot", "design_candidate_create", "design_component_edit",
               "design_candidate_inspect", "design_candidate_analyze", "design_candidate_preview",
               "design_candidate_apply", "design_candidate_list", "workspace_list", "workspace_mkdir",
               "workspace_save_candidate", "workspace_write_text", "analysis_get_run", "analysis_submit"}
    for package in PACKAGES:
        body = (package / "SKILL.md").read_text(encoding="utf-8")
        for dotted in re.findall(r"`([a-z_]+\.[a-z_]+)`", body):
            assert dotted not in exposed, f"{package.name} uses dotted tool name {dotted}"
