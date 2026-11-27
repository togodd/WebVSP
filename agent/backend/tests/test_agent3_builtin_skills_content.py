"""Tracked generic engineering skills use the existing install/load lifecycle."""
from __future__ import annotations

from pathlib import Path

from app.agent3 import skills
from app.agent3.store import AgentStore

SKILL_DIR = Path(__file__).resolve().parents[2] / "skills"
GENERIC_SKILLS = ("engineering-methods", "capability-discovery",
                  "requirements-shaping", "evidence-validation")


def test_generic_reference_skills_install_trial_enable_and_load(tmp_path):
    store = AgentStore(tmp_path / "agent.db")
    for name in GENERIC_SKILLS:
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


def test_generic_skill_content_does_not_script_a_domain_specific_mission():
    all_text = "\n".join((SKILL_DIR / name / "SKILL.md").read_text(encoding="utf-8")
                         for name in GENERIC_SKILLS).lower()
    assert "dcm/dalpha" not in all_text
    assert "pitch_slope" not in all_text
    assert "vortex-lattice-method" not in all_text
    assert "capability" in all_text
    assert "evidence" in all_text


def test_vsp_parameter_reference_documents_drivers_and_computed_totals(tmp_path):
    """Parameter meaning is knowledge, so it ships as a loadable reference skill."""
    source = SKILL_DIR / "vsp-parameters"
    manifest = skills.parse_skill(source / "SKILL.md")
    assert manifest["name"] == "vsp-parameters" and manifest["allowed_tools"] == []
    body = (source / "SKILL.md").read_text(encoding="utf-8")
    for fact in ("Root_Chord", "Tip_Chord", "Taper", "TotalArea", "Abs_Or_Relitive_flag",
                 "ghost", "Sref", "Xcg", "Readback differs"):
        assert fact in body, fact
    store = AgentStore(tmp_path / "agent.db")
    skills.ensure_builtin_skills(store)
    names = {item["name"] for item in skills.list_skills(store, "reference")}
    assert "vsp-parameters" in names
    loaded = skills.load(store, "reference", "vsp-parameters")
    assert loaded is not None and "driver" in loaded["body"].lower()


def test_aircraft_layout_skill_covers_positions_and_verification(tmp_path):
    source = SKILL_DIR / "aircraft-layout"
    manifest = skills.parse_skill(source / "SKILL.md")
    assert manifest["name"] == "aircraft-layout" and manifest["allowed_tools"] == []
    body = (source / "SKILL.md").read_text(encoding="utf-8")
    for fact in ("X_Rel_Location", "Z_Rel_Location", "Abs_Or_Relitive_flag", "quarter chord",
                 "V_H", "V_V", "origin", "TotalArea"):
        assert fact in body, fact
    store = AgentStore(tmp_path / "agent.db")
    skills.ensure_builtin_skills(store)
    assert "aircraft-layout" in {item["name"] for item in skills.list_skills(store, "reference")}
    loaded = skills.load(store, "reference", "aircraft-layout")
    assert loaded is not None and "fuselage" in loaded["body"].lower()
