"""The VSPAERO task runs the page's analysis API and keeps its evidence."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.compute.host import RecordingHost
from app.config import Settings
from app.domain.schemas import Project, TaskStatus


@pytest.fixture()
def client(tmp_path):
    from app.api.main import create_app

    with TestClient(create_app(Settings(tmp_path).ensure())) as test_client:
        yield test_client


def test_analysis_waits_for_the_page(client):
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    task = client.post(f"/api/projects/{project['id']}/analysis/run").json()
    assert task["status"] == "waiting_for_host"
    assert task["requires_host"] is True


def test_analysis_runs_through_the_page_api(client):
    state = client.app.state.agent
    state.hosts.connect(RecordingHost(results={
        "SetAnalysisInputDefaults": None,
        "SetIntAnalysisInput": None,
        "ExecAnalysis": "VSPAEROComputeGeometry_1",
        "FindResultsID": "result-1",
    }))
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    # The analysis now refuses to run without a built geometry.
    state.database.save_artifact(state.artifacts.create(
        artifact_id="geo-1", project_id=project["id"], artifact_type="geometry_vsp3",
        data=b"model", metadata={"checks": {"wing.span": True}},
    ))
    task = client.post(f"/api/projects/{project['id']}/analysis/run").json()

    deadline = time.time() + 10
    finished = None
    while time.time() < deadline:
        finished = client.get(f"/api/tasks/{task['id']}").json()["task"]
        if finished["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert finished["status"] == "succeeded", finished.get("error")

    project_state = client.get(f"/api/projects/{project['id']}").json()
    assert project_state["project"]["stage"] == "aerodynamics"
    aero = [item for item in client.get(f"/api/projects/{project['id']}/artifacts").json()
            if item["type"] == "aero_result"]
    assert aero and aero[0]["metadata"]["analysis"] == "VSPAEROComputeGeometry"
    executions = client.get(f"/api/projects/{project['id']}/tool-executions").json()
    assert {item["tool_name"] for item in executions} >= {"analysis_defaults", "execute_analysis"}


def test_analysis_failure_is_reported(client):
    class Failing(RecordingHost):
        def call(self, api, arguments):
            from app.compute.host import HostError

            raise HostError("page closed")

    state = client.app.state.agent
    state.hosts.connect(Failing())
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    task = client.post(f"/api/projects/{project['id']}/analysis/run").json()
    deadline = time.time() + 10
    finished = None
    while time.time() < deadline:
        finished = client.get(f"/api/tasks/{task['id']}").json()["task"]
        if finished["status"] in ("succeeded", "failed", "paused"):
            break
        time.sleep(0.05)
    # A host failure pauses the task rather than pretending the analysis ran.
    assert finished["status"] in ("paused", "failed")
