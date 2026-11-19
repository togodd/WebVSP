"""The report reads artifacts; the model may only write numbers it was given."""
from __future__ import annotations

from app.agent.report import collect, deterministic_summary, llm_summary, render_html
from app.domain.schemas import Project

SIZING = {
    "wing_area_m2": 1.4009, "span_m": 3.0, "aspect_ratio": 6.424,
    "stall_speed_mps": 9.201, "cruise_power_w": 118.9,
    "mass": {"energy_storage_kg": 1.689},
    "constraints": [],
}
SWEEP = {"cases": [
    {"alpha": 0, "cl": 0.0, "cd": 0.0089, "ld": None, "converged": True},
    {"alpha": 2, "cl": 0.1355, "cd": 0.00958, "ld": 14.17, "converged": True},
], "reference": {"sref": 1.4009}}
PERF = {"required_cl": 0.4179, "matched_alpha_deg": 6, "lift_to_drag": 14.17,
        "cruise_power_w": 45.5, "endurance_h": 5.19, "range_km": 261.6,
        "stall_speed_mps": 10.94, "constraints": []}
CONSTRAINTS = {"items": [{"source": "sizing", "name": "stall_speed", "status": "satisfied",
                          "measured": 9.201, "limit": 18.0}],
               "blocking": [], "ready_to_freeze": True}


def _data():
    return collect({"id": "p1", "name": "10 kg UAV", "stage": "performance"},
                   None, None, SIZING, {"metadata": {"checks": {"wing.span": True}}},
                   SWEEP, PERF, CONSTRAINTS, [], [])


def test_summary_and_html_carry_the_measured_values():
    data = _data()
    assert "1.4009" in data.summary
    assert "14.17" in data.summary
    html = render_html(data)
    assert "1.4009" in html
    assert "14.17" in html
    assert "wing.span" in html
    assert "<table>" in html


def test_report_without_optional_stages_still_renders():
    data = collect({"id": "p1", "name": "empty", "stage": "requirements"},
                   None, None, None, None, None, None,
                   {"items": [], "blocking": [], "ready_to_freeze": False}, [], [])
    html = render_html(data)
    assert "empty" in html
    assert "摘要" in html
    assert deterministic_summary(None, None, None, {"blocking": []})


def test_llm_summary_is_accepted_when_numbers_exist_in_the_facts():
    class Good:
        config = type("Config", (), {"configured": True})()

        def chat(self, messages, **kwargs):
            return {"content": "设计在 1.4009 m² 机翼面积下满足约束。"}

    data = _data()
    summary = llm_summary(Good(), data)
    assert summary is not None
    assert "1.4009" in summary


def test_llm_summary_with_invented_numbers_is_rejected():
    class Inventing:
        config = type("Config", (), {"configured": True})()

        def chat(self, messages, **kwargs):
            return {"content": "机翼面积 9.8765 m²，续航 12.5 小时。"}

    data = _data()
    assert llm_summary(Inventing(), data) is None


def test_llm_failure_keeps_the_deterministic_summary():
    class Broken:
        config = type("Config", (), {"configured": True})()

        def chat(self, messages, **kwargs):
            raise RuntimeError("offline")

    data = _data()
    assert llm_summary(Broken(), data) is None
    assert data.summary


def test_report_endpoint_writes_an_html_artifact(tmp_path):
    from fastapi.testclient import TestClient

    from app.api.main import create_app
    from app.config import Settings

    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        state.database.save_project(Project(id="p1", name="UAV"))
        state.database.save_sizing("p1", None, SIZING)
        response = client.post("/api/projects/p1/agent/report", json={"use_llm": False})
        assert response.status_code == 200
        body = response.json()
        assert body["summary_source"] == "rules"
        assert body["size_bytes"] > 0
        raw = client.get(f"/api/artifacts/{body['artifact_id']}/raw")
        assert raw.status_code == 200
        assert "text/html" in raw.headers["content-type"]
        assert "1.4009" in raw.text
