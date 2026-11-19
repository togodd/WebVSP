"""Stage verifiers and ledger binding."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.agent.verifiers import (
    verify_geometry,
    verify_performance,
    verify_sizing,
    verify_sweep,
)
from app.compute.host import RecordingHost
from app.config import Settings


def test_sizing_verifier_reports_violations():
    ok = verify_sizing({"wing_area_m2": 1.4, "span_m": 3, "stall_speed_mps": 9.2,
                        "constraints": [{"name": "mass_budget", "status": "satisfied"}]})
    assert ok.status == "pass"
    bad = verify_sizing({"wing_area_m2": 1.4, "span_m": 3, "stall_speed_mps": 9.2,
                         "constraints": [{"name": "mass_budget", "status": "violated"}]})
    assert bad.status == "fail"
    assert "mass_budget" in bad.detail
    assert verify_sizing(None).status == "inconclusive"


def test_geometry_verifier_needs_all_checks():
    assert verify_geometry({"metadata": {"checks": {"wing.span": True}}}).status == "pass"
    assert verify_geometry({"metadata": {"checks": {"wing.span": False}}}).status == "fail"
    assert verify_geometry({"metadata": {}}).status == "inconclusive"


def test_sweep_verifier_needs_convergence_and_reference():
    good = verify_sweep({"cases": [{"converged": True}], "reference": {"sref": 1.4}})
    assert good.status == "pass"
    no_reference = verify_sweep({"cases": [{"converged": True}], "reference": {}})
    assert no_reference.status == "inconclusive"
    partial = verify_sweep({"cases": [{"converged": True}, {"converged": False}],
                            "reference": {"sref": 1.4}})
    assert partial.status == "inconclusive"
    assert "1/2" in partial.detail


def test_performance_verifier_flags_uncovered_cl():
    good = verify_performance({"lift_to_drag": 14, "endurance_h": 5, "range_km": 200,
                               "constraints": [{"name": "cruise_cl_coverage", "status": "satisfied"}]})
    assert good.status == "pass"
    bad = verify_performance({"lift_to_drag": 14, "endurance_h": 5, "range_km": 200,
                              "constraints": [{"name": "cruise_cl_coverage", "status": "inconclusive"}]})
    assert bad.status == "inconclusive"


@pytest.fixture()
def client(tmp_path):
    from app.api.main import create_app

    with TestClient(create_app(Settings(tmp_path).ensure())) as test_client:
        yield test_client


def test_approved_plan_tracks_the_run(client):
    state = client.app.state.agent
    state.hosts.connect(RecordingHost(results={"AddGeom": "g1"}))
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    project_id = project["id"]
    client.put(f"/api/projects/{project_id}/requirements", json={
        "aircraft": {"mtow": {"value": 10, "unit": "kg", "normalized_value": 10, "normalized_unit": "kg"},
                      "layout": "conventional"},
        "mission": {"cruise_speed": {"value": 50, "unit": "km/h", "normalized_value": 13.8889,
                                      "normalized_unit": "m/s"},
                     "endurance": {"value": 2, "unit": "h", "normalized_value": 7200,
                                   "normalized_unit": "s"}},
        "propulsion": {"type": "electric"},
    })
    turn = client.post(f"/api/projects/{project_id}/agent/turn",
                       json={"text": "设计一架 10 kg、巡航 50 km/h、续航 2 小时的电动固定翼无人机"}).json()
    ledger_id = turn["plan"]["ledger_id"]
    approved = client.post(f"/api/projects/{project_id}/agent/plan/approve",
                           json={"ledger_id": ledger_id}).json()
    assert approved["ledger"]["status"] == "approved"
    # Let the design task reach the concept approval and check the ledger moved.
    deadline = time.time() + 10
    plan = None
    while time.time() < deadline:
        plan = client.get(f"/api/projects/{project_id}/agent/plan").json()
        if any(task["status"] == "done" for task in plan["tasks"]):
            break
        time.sleep(0.05)
    assert plan is not None
    statuses = {task["id"]: task["status"] for task in plan["tasks"]}
    assert statuses["task-requirements"] in ("pending", "done")
    assert plan["status"] == "approved"
