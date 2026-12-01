"""The six English built-in methods use the existing install/load lifecycle."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.agent3 import skills
from app.agent3.store import AgentStore

SKILL_DIR = Path(__file__).resolve().parents[2] / "skills"
PACKAGES = ("aircraft-sizing", "openvsp-modeling", "aerodynamics-analysis",
            "stability-and-trim", "aircraft-configurations", "engineering-verification")


def test_generic_reference_skills_install_trial_enable_and_load(tmp_path):
    store = AgentStore(tmp_path / "agent.db")
    for name in PACKAGES:
        source = SKILL_DIR / name
        manifest = skills.parse_skill(source / "SKILL.md")
        assert manifest["name"] == name
        assert manifest["allowed_tools"] == []
        installed = skills.install(store, "reference", source)
        assert installed["enabled"] is False
        assert skills.trial(store, "reference", name)["passed"] is True
        assert skills.enable(store, "reference", name)["enabled"] is True
        loaded = skills.load(store, "some-project", name)
        assert loaded is not None
        assert loaded["name"] == name
        assert loaded["body"].strip()
        assert loaded["allowed_tools"] == []
        assert loaded["references"]


def test_generic_skill_content_does_not_script_a_domain_specific_mission():
    all_text = "\n".join((SKILL_DIR / name / "SKILL.md").read_text(encoding="utf-8")
                         for name in PACKAGES).lower()
    assert "dcm/dalpha" not in all_text
    assert "pitch_slope" not in all_text
    assert "vortex-lattice-method" not in all_text
    assert "evidence" in all_text
    assert "reference" in all_text
    assert "c1" not in all_text and "c12" not in all_text


def test_openvsp_parameter_reference_documents_drivers_and_computed_totals(tmp_path):
    """Parameter meaning is knowledge, so it ships as a loadable reference skill."""
    source = SKILL_DIR / "openvsp-modeling"
    manifest = skills.parse_skill(source / "SKILL.md")
    assert manifest["name"] == "openvsp-modeling" and manifest["allowed_tools"] == []
    body = (source / "references" / "parameters.md").read_text(encoding="utf-8")
    for fact in ("Root_Chord", "Tip_Chord", "Taper", "TotalArea", "XForm",
                 "ghost-panel", "Sref", "Xcg", "Write Diagnostics"):
        assert fact in body, fact
    store = AgentStore(tmp_path / "agent.db")
    skills.ensure_builtin_skills(store)
    names = {item["name"] for item in skills.list_skills(store, "reference")}
    assert "openvsp-modeling" in names
    loaded = skills.load(store, "reference", "openvsp-modeling")
    assert loaded is not None and "driver" in loaded["body"].lower()
    reference = skills.load_reference(Path(loaded["path"]), "parameters.md")
    assert "Write Diagnostics" in reference["body"]
    with pytest.raises(ValueError, match="inside references"):
        skills.load_reference(Path(loaded["path"]), "../SKILL.md")


def test_configuration_skill_routes_to_progressive_layout_references(tmp_path):
    source = SKILL_DIR / "aircraft-configurations"
    manifest = skills.parse_skill(source / "SKILL.md")
    assert manifest["name"] == "aircraft-configurations" and manifest["allowed_tools"] == []
    body = (source / "SKILL.md").read_text(encoding="utf-8")
    for fact in ("Conventional Layout", "Flying Wing and BWB", "Canard and Twin Boom",
                 "Supersonic", "eVTOL and Rotorcraft", "Existing Model Redesign"):
        assert fact in body, fact
    store = AgentStore(tmp_path / "agent.db")
    skills.ensure_builtin_skills(store)
    loaded = skills.load(store, "reference", "aircraft-configurations")
    assert loaded is not None
    assert "flying-wing-bwb.md" in loaded["references"]
    alias = skills.load(store, "reference", "conventional-aircraft")
    assert alias is not None and alias["name"] == "aircraft-configurations"
