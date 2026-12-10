"""Regression tests for P2-D: skills references, vsp_render wire schema, python_limit budget & UiContextIn."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.agent3.routes.schemas import TaskBudgetIn, UiContextIn
from app.agent3.task_state import EngineeringTaskStore, RunBudget
from app.api.main import create_app
from app.config import Settings


def test_vsp_render_wire_schema_exposes_all_annotations_fields() -> None:
    # Regression guard: v5 RenderV5Input wire schema exposes every Annotations field with zero $defs/prefixItems
    import json

    from app.agent3.context_assembler import SYSTEM_PROMPT
    from app.agent3.design.render_tool import Annotations
    from app.agent3.toolset_v5 import RenderV5Input, _clean_json_schema

    assert "vsp_render" in SYSTEM_PROMPT
    assert "blueprint-overlay" in SYSTEM_PROMPT or "section-sheet" in SYSTEM_PROMPT

    schema = _clean_json_schema(RenderV5Input)
    wire_str = json.dumps(schema)
    assert "$defs" not in wire_str and "prefixItems" not in wire_str
    exposed = set(schema["properties"].keys()) - {"snapshot_ref"}
    assert set(Annotations.model_fields.keys()) <= exposed


def test_ui_context_accepts_active_view_and_blueprints_with_strict_bounds() -> None:
    ctx = UiContextIn.model_validate({
        "file_name": "aircraft.vsp3",
        "selected_geometries": [{"id": "g1", "name": "Fuselage", "type": "FUSELAGE"}],
        "active_view": {
            "name": "leftiso",
            "ortho": False,
            "dir": [0.577, -0.577, 0.577],
            "target": [5.0, 0.0, 0.0],
        },
        "blueprints": {
            "active": True,
            "views": ["top_ortho", "side_ortho", "front_ortho"],
            "length_unit": "m",
            "consistency_ok": True,
        },
    })
    assert ctx.active_view is not None and ctx.active_view.name == "leftiso"
    assert ctx.blueprints is not None and ctx.blueprints.active is True
    assert len(ctx.model_dump_json(exclude_none=True).encode("utf-8")) <= 3072

    with pytest.raises(ValidationError):
        UiContextIn.model_validate({"unknown_extra_key": 1})


def test_task_budget_optional_python_limit_and_default_preserved(tmp_path) -> None:
    assert RunBudget().python_limit == 120
    assert TaskBudgetIn(expected_version=1, analysis_limit=32, model_limit=96).python_limit is None
    assert TaskBudgetIn(expected_version=1, analysis_limit=32, model_limit=96, python_limit=180).python_limit == 180
    with pytest.raises(ValidationError):
        TaskBudgetIn(expected_version=1, analysis_limit=32, model_limit=96, python_limit=241)

    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "Budget Test", "unit_system": "si"}).json()["id"]
        tid = client.post("/api/agent3/threads", json={"project_id": pid, "title": "OML Thread"}).json()["id"]
        store = app.state.agent.a3store
        tasks = EngineeringTaskStore(store)
        task = tasks.ensure_task(tid, pid, "Detailed OML design")
        # Consume 10 python calls via the real atomic usage meter
        for idx in range(10):
            res = tasks.reserve_usage(task["id"], "python", call_key=f"py_{idx}")
            assert res["acquired"] is True
        task = tasks.current(tid)
        assert task is not None
        assert task["budget"]["python_used"] == 10

        # Adjusting python_limit to 160 succeeds
        ok_resp = client.patch(
            f"/api/agent3/threads/{tid}/engineering-task/budget",
            json={
                "expected_version": task["version"],
                "analysis_limit": 64,
                "model_limit": 160,
                "python_limit": 160,
            },
        )
        assert ok_resp.status_code == 200, ok_resp.text
        updated = ok_resp.json()["task"]
        assert updated["budget"]["python_limit"] == 160

        # Lowering python_limit below python_used (10) returns 422
        bad_resp = client.patch(
            f"/api/agent3/threads/{tid}/engineering-task/budget",
            json={
                "expected_version": updated["version"],
                "analysis_limit": 32,
                "model_limit": 96,
                "python_limit": 5,
            },
        )
        assert bad_resp.status_code == 422


def test_p2d_modeling_skill_and_references_present() -> None:
    skills_root = Path(__file__).resolve().parents[2] / "skills" / "openvsp-native-modeling"
    skill_md = (skills_root / "SKILL.md").read_text(encoding="utf-8")
    oml_ref = (skills_root / "references" / "detailed-oml-modeling.md").read_text(encoding="utf-8")
    bp_ref = (skills_root / "references" / "blueprint-alignment.md").read_text(encoding="utf-8")
    assert "detailed-oml-modeling.md" in skill_md and "blueprint-alignment.md" in skill_md
    assert "Packaging" in oml_ref and "External_OML" in oml_ref and "sears_haack" in oml_ref
    assert "blueprint_overlay" in bp_ref and "chamfer_p90_norm" in bp_ref
