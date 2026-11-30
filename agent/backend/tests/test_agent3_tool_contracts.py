"""The obsolete change-list tools must not be offered to the model at all."""
from __future__ import annotations

from types import SimpleNamespace

from app.agent3.skills import KNOWN_PERMISSIONS
from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.store.sqlite_store import Database


def _registry(tmp_path):
    db = Database(tmp_path / "a.db")
    db.init()
    runtime = SimpleNamespace(state=SimpleNamespace(database=db), store=AgentStore(tmp_path / "agent.db"),
                              _browser_session=None, _browser_binding=False)
    return build_registry(runtime, "p")


def test_legacy_change_list_tools_are_gone(tmp_path):
    names = {spec.name for spec in _registry(tmp_path).specs()}
    assert not {name for name in names if name.startswith("candidate.")}
    assert not {name for name in KNOWN_PERMISSIONS if name.startswith("candidate.")}


def test_skill_permissions_only_name_registered_tools(tmp_path):
    names = {spec.name for spec in _registry(tmp_path).specs()}
    shared = KNOWN_PERMISSIONS - names
    # Browser-bound design tools are registered by the engineering/design registrars,
    # not by this unbound registry; everything else must exist.
    browser_only = {
        "model_open", "model_inspect", "geometry_inspect", "analysis_submit",
        "analysis_get_run", "analysis_list", "analysis_cancel",
        "evidence_verify", "artifact_build_report", "artifact_get", "design_snapshot",
        "design_new_base", "design_candidate_create", "design_component_edit",
        "design_candidate_list", "design_candidate_compare", "design_candidate_inspect",
        "design_candidate_analyze", "design_candidate_preview", "design_candidate_apply",
        "workspace_save_candidate", "workspace_mkdir", "workspace_list", "workspace_read",
        "workspace_plan_change", "workspace_apply_change", "workspace_restore",
        "vsp_analyze", "vsp_design_study", "vsp_dynamic_modes", "vsp_python", "vsp_render_views", "vsp_trim_solve",
        "workspace_write_text", "operation_get_receipt", "capability_find", "context_get", "geometry_comp_mass", "tool_group_activate",
    }
    assert shared <= browser_only, f"Skill permissions mention unknown tools: {sorted(shared - browser_only)}"


def test_retired_task_submitters_are_not_exposed(tmp_path):
    names = {spec.name for spec in _registry(tmp_path).specs()}
    retired = {"analysis.submit", "geometry.build"}
    assert names.isdisjoint(retired)
    assert KNOWN_PERMISSIONS.isdisjoint(retired)
    # Keep the read tools for persisted evidence available.
    assert {"analysis.status", "performance.evaluate"} <= names
