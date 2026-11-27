"""The comparison is persisted with the run and reachable without one."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings

REQUIREMENTS = {
    "aircraft": {
        "mtow": {"value": 10, "unit": "kg", "normalized_value": 10, "normalized_unit": "kg"},
        "layout": "conventional",
        "sizing_profile": "small_prop_fixed_wing_v1",
    },
    "mission": {
        "cruise_speed": {"value": 50, "unit": "km/h", "normalized_value": 13.8889,
                          "normalized_unit": "m/s"},
        "endurance": {"value": 2, "unit": "h", "normalized_value": 7200, "normalized_unit": "s"},
    },
    "propulsion": {"type": "electric"},
}


@pytest.fixture()
def client(tmp_path):
    from app.api.main import create_app

    with TestClient(create_app(Settings(tmp_path).ensure())) as test_client:
        yield test_client


def test_compare_endpoint_returns_three_sized_candidates(client):
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    project_id = project["id"]
    client.put(f"/api/projects/{project_id}/requirements", json=REQUIREMENTS)
    body = client.post(f"/api/projects/{project_id}/concepts/compare").json()
    assert len(body["candidates"]) == 3
    assert len(body["results"]) == 3
    assert body["recommended_id"] is None  # endurance has not been demonstrated
    first = body["results"][0]
    assert first["wing_area_m2"] > 0
    assert first["stall_speed_mps"] > 0
    assert body["candidates"][0]["layout"] == "conventional"


def test_compare_endpoint_needs_requirements(client):
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    response = client.post(f"/api/projects/{project['id']}/concepts/compare")
    assert response.status_code == 409


def test_run_stores_the_comparison_artifact(client):
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    project_id = project["id"]
    client.put(f"/api/projects/{project_id}/requirements", json=REQUIREMENTS)
    client.post(f"/api/projects/{project_id}/design/start")
    deadline = time.time() + 10
    state = None
    while time.time() < deadline:
        state = client.get(f"/api/projects/{project_id}").json()
        if state["pending_approval"]:
            break
        time.sleep(0.05)
    assert state["comparison"]["candidates"]
    assert len(state["comparison"]["results"]) == 3
    concepts = state["concepts"]
    assert concepts[0]["layout"] == "conventional"
    assert concepts[0]["screening"]["wing_area_m2"] > 0
