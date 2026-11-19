"""Diagnosis maps failed constraints to a fixed list of repairs."""
from __future__ import annotations

from app.agent.diagnosis import diagnose


def _constraints(*names):
    return {"items": [{"name": name, "status": "violated"} for name in names],
            "blocking": [], "ready_to_freeze": False}


def test_no_failures_needs_no_repair():
    result = diagnose(None, None, {"items": [], "blocking": [], "ready_to_freeze": True})
    assert result.failed == []
    assert result.repairs == []
    assert "没有失败" in result.summary


def test_stall_failure_offers_area_and_payload():
    result = diagnose({"constraints": [{"name": "stall_speed", "status": "violated",
                                        "measured": 19.2, "limit": 18}]},
                      None, _constraints("stall_speed"))
    actions = {repair.action for repair in result.repairs}
    assert "increase_wing_area" in actions
    assert "reduce_payload_mass" in actions
    assert any("失速" in cause.text for cause in result.causes)
    assert result.source == "rules"


def test_endurance_failure_offers_battery_and_speed():
    result = diagnose(None, {"endurance_h": 1.2}, _constraints("endurance"))
    actions = {repair.action for repair in result.repairs}
    assert {"increase_battery_mass", "reduce_cruise_speed"} <= actions
    assert all(repair.requires_approval for repair in result.repairs)


def test_unconverged_sweep_offers_more_wake_iterations():
    result = diagnose(None, None, _constraints("sweep_converged", "cruise_cl_coverage"))
    actions = {repair.action for repair in result.repairs}
    assert {"increase_wake_iterations", "refine_polar"} <= actions


def test_llm_explains_but_cannot_add_repairs():
    class Fake:
        def json_object(self, messages, max_tokens=1200):
            return {
                "summary": "气动数据不足，先收敛再谈性能。",
                "cause_texts": ["扫描未收敛"],
                "repair_order": ["repair-wake", "not-a-real-repair"],
                "repair_notes": {"repair-wake": "更慢但更可信", "ghost": "ignored"},
            }

    result = diagnose(None, None, _constraints("sweep_converged"), Fake())
    assert result.source == "rules+llm"
    assert result.summary.startswith("气动数据不足")
    assert result.repairs[0].id == "repair-wake"
    assert "更慢但更可信" in result.repairs[0].expected_effect
    assert all(repair.id != "not-a-real-repair" for repair in result.repairs)


def test_llm_failure_keeps_the_rules():
    class Broken:
        def json_object(self, messages, max_tokens=1200):
            raise RuntimeError("offline")

    result = diagnose(None, None, _constraints("endurance"), Broken())
    assert result.source == "rules"
    assert result.repairs


def test_diagnose_endpoint_reads_project_constraints(tmp_path):
    from fastapi.testclient import TestClient

    from app.api.main import create_app
    from app.config import Settings
    from app.domain.schemas import Project

    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        state.database.save_project(Project(id="p1", name="failing"))
        state.database.save_sizing("p1", None, {
            "wing_area_m2": 1.4, "span_m": 3.0, "stall_speed_mps": 19.4,
            "constraints": [{"name": "stall_speed", "status": "violated",
                             "measured": 19.4, "limit": 18.0}],
        })
        response = client.post("/api/projects/p1/agent/diagnose", json={"use_llm": False})
        assert response.status_code == 200
        body = response.json()
        assert body["failed"] == ["stall_speed"]
        assert any(repair["action"] == "increase_wing_area" for repair in body["repairs"])
        assert body["source"] == "rules"
