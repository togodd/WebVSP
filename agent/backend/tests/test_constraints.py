"""Project constraints can display historical evidence."""
from __future__ import annotations

from app.agent3.evidence import _LEGACY_SWEEP_TYPE
from app.api.main import AppState
from app.config import Settings
from app.domain.schemas import Project


def _state(tmp_path):
    state = AppState(Settings(tmp_path).ensure())
    state.database.save_project(Project(id="p1", name="x"))
    return state


def _sizing(state, statuses):
    state.database.save_sizing("p1", None, {
        "constraints": [
            {"name": "stall_speed", "expression": "V_stall <= 18", "status": statuses[0],
             "measured": 14.0, "limit": 18.0, "unit": "m/s"},
            {"name": "mass_budget", "expression": "budget", "status": statuses[1],
             "measured": 2.0, "limit": 3.0, "unit": "kg"},
        ]
    })


def _artifact(state, artifact_type, payload):
    artifact = state.artifacts.create(
        artifact_id=f"{artifact_type}-1", project_id="p1",
        artifact_type=artifact_type, json_payload=payload,
    )
    state.database.save_artifact(artifact)
    return artifact


def test_constraints_merge_sizing_aero_and_performance(tmp_path):
    state = _state(tmp_path)
    _sizing(state, ["satisfied", "satisfied"])
    _artifact(state, _LEGACY_SWEEP_TYPE, {"mode": "sweep", "cases": [
        {"alpha": 0, "cl": 0.1, "cd": 0.01, "converged": True},
        {"alpha": 2, "cl": 0.2, "cd": 0.02, "converged": True},
    ]})
    _artifact(state, "performance", {
        "endurance_h": 2.5,
        "constraints": [
            {"name": "endurance", "expression": "endurance >= 2", "status": "satisfied",
             "measured": 2.5, "limit": 2.0, "unit": "h"},
            {"name": "stall_speed", "expression": "V_stall <= 18", "status": "satisfied",
             "measured": 14.1, "limit": 18.0, "unit": "m/s"},
        ],
    })
    summary = state.constraint_summary("p1")
    assert {item["source"] for item in summary["items"]} == {"sizing", "aero", "performance"}
    assert summary["blocking"] == []
    assert summary["ready_to_freeze"] is False  # partial, unlinked evidence is not a freeze gate


def test_unconverged_sweep_blocks_the_freeze(tmp_path):
    state = _state(tmp_path)
    _sizing(state, ["satisfied", "satisfied"])
    _artifact(state, _LEGACY_SWEEP_TYPE, {"mode": "sweep", "cases": [
        {"alpha": 0, "cl": 0.1, "cd": 0.01, "converged": True},
        {"alpha": 2, "cl": 0.2, "cd": 0.02, "converged": False},
    ]})
    summary = state.constraint_summary("p1")
    blocking = {item["name"]: item for item in summary["blocking"]}
    assert "sweep_converged" in blocking
    assert blocking["sweep_converged"]["measured"] == 1
    assert summary["ready_to_freeze"] is False


def test_violated_performance_blocks_the_freeze(tmp_path):
    state = _state(tmp_path)
    _sizing(state, ["satisfied", "satisfied"])
    _artifact(state, _LEGACY_SWEEP_TYPE, {"mode": "sweep", "cases": [
        {"alpha": 0, "cl": 0.1, "cd": 0.01, "converged": True},
    ]})
    _artifact(state, "performance", {"constraints": [
        {"name": "endurance", "expression": "endurance >= 2", "status": "violated",
         "measured": 1.4, "limit": 2.0, "unit": "h"},
    ]})
    summary = state.constraint_summary("p1")
    assert [item["name"] for item in summary["blocking"]] == ["endurance"]
    assert summary["ready_to_freeze"] is False


def test_soft_and_inapplicable_rows_do_not_block_but_unknown_hard_rows_do(tmp_path):
    state = _state(tmp_path)
    state.database.save_sizing("p1", None, {"constraints": [
        {"name": "advice", "severity": "soft", "status": "violated"},
        {"name": "unused", "severity": "hard", "status": "not_applicable"},
        {"name": "uncertain", "severity": "hard", "status": "inconclusive"},
    ]})
    summary = state.constraint_summary("p1")
    assert [row["name"] for row in summary["blocking"]] == ["uncertain"]
    assert summary["ready_to_freeze"] is False


def test_empty_project_is_not_ready(tmp_path):
    state = _state(tmp_path)
    summary = state.constraint_summary("p1")
    assert summary["items"] == []
    assert summary["ready_to_freeze"] is False
