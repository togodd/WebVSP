"""Phase 0 acceptance tests: the state, the artifacts, the task runner and the API."""
from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.artifacts.store import ArtifactStore
from app.config import Settings
from app.domain.schemas import Project, TaskType
from app.graph.workflow import build_design_graph, pending_interrupt
from app.store.sqlite_store import Database
from app.tasks.runner import TaskContext, TaskRunner


@pytest.fixture()
def settings(tmp_path):
    return Settings(tmp_path).ensure()


@pytest.fixture()
def database(settings):
    db = Database(settings.database_path)
    db.init()
    return db


REQUIREMENTS = {
    "aircraft": {
        "mtow": {"value": 10, "unit": "kg", "normalized_value": 10, "normalized_unit": "kg"},
        "layout": "conventional",
    },
    "mission": {
        "cruise_speed": {"value": 50, "unit": "km/h", "normalized_value": 13.8889,
                          "normalized_unit": "m/s"},
        "endurance": {"value": 2, "unit": "h", "normalized_value": 2, "normalized_unit": "h"},
    },
    "propulsion": {"type": "electric"},
}


# ------------------------------------------------------------------ store


def test_project_and_revision_roundtrip(database):
    project = Project(id="p1", name="10 kg UAV")
    database.save_project(project)
    assert database.get_project("p1").name == "10 kg UAV"

    database.save_requirements("p1", None, REQUIREMENTS)
    assert database.get_requirements("p1")["aircraft"]["layout"] == "conventional"

    from app.domain.schemas import DesignRevision

    revision = DesignRevision(id="r1", project_id="p1", reason="baseline", status="draft")
    database.save_revision(revision)
    assert database.get_revision("r1").reason == "baseline"
    assert [item.id for item in database.list_revisions("p1")] == ["r1"]


def test_events_are_newest_first(database):
    database.save_project(Project(id="p1", name="x"))
    database.add_event("p1", "requirements", "stage", "first")
    database.add_event("p1", "concepts", "stage", "second")
    events = database.list_events("p1")
    assert [event["message"] for event in events][:2] == ["second", "first"]


# --------------------------------------------------------------- artifacts


def test_artifact_bytes_are_content_addressed(settings):
    store = ArtifactStore(settings.artifacts_dir)
    first = store.create(artifact_id="a1", project_id="p1", artifact_type="requirements",
                         json_payload={"a": 1})
    second = store.create(artifact_id="a2", project_id="p1", artifact_type="requirements",
                          json_payload={"a": 1})
    assert first.content_hash == second.content_hash
    assert store.read_bytes(first.content_hash) == store.read_bytes(second.content_hash)
    assert first.size_bytes == second.size_bytes > 0


# ------------------------------------------------------------------ runner


def test_task_succeeds_and_records_events(database):
    runner = TaskRunner(database)

    def handler(context: TaskContext):
        context.progress(0.5, "half")
        context.log("working")
        return {"ok": True}

    runner.register(TaskType.requirement_analysis, handler)
    database.save_project(Project(id="p1", name="x"))
    task = runner.submit(project_id="p1", task_type=TaskType.requirement_analysis)
    finished = runner.wait(task.id, timeout=5)
    assert finished is not None
    assert finished.status.value == "succeeded"
    assert finished.progress == 0.5
    events = [event.event_type for event in database.list_task_events(task.id)]
    assert "started" in events and "succeeded" in events


def test_task_cancel_is_honoured(database):
    runner = TaskRunner(database)
    started = threading.Event()

    def handler(context: TaskContext):
        started.set()
        for _ in range(100):
            context.raise_if_cancelled()
            time.sleep(0.02)
        return {}

    runner.register(TaskType.requirement_analysis, handler)
    database.save_project(Project(id="p1", name="x"))
    task = runner.submit(project_id="p1", task_type=TaskType.requirement_analysis)
    assert started.wait(2)
    runner.cancel(task.id)
    finished = runner.wait(task.id, timeout=5)
    assert finished is not None
    assert finished.status.value == "cancelled"


def test_recover_marks_running_tasks_stale(database):
    database.save_project(Project(id="p1", name="x"))
    from app.domain.schemas import Task, TaskStatus

    database.save_task(Task(id="t1", project_id="p1", task_type=TaskType.vspaero,
                            status=TaskStatus.running))
    recovered = TaskRunner(database).recover()
    assert [task.id for task in recovered] == ["t1"]
    assert database.get_task("t1").status.value == "stale"


# ------------------------------------------------------------------- graph


def test_graph_interrupts_for_concept_approval():
    graph = build_design_graph()
    config = {"configurable": {"thread_id": "p1"}}
    result = graph.invoke({"project_id": "p1", "requirements": REQUIREMENTS}, config)
    payload = pending_interrupt(result)
    assert payload is not None
    assert payload["kind"] == "concept"
    assert payload["concepts"][0]["id"] == "concept-conventional"

    from langgraph.types import Command

    resumed = graph.invoke(Command(resume="concept-conventional"), config)
    assert resumed["approved_concept_id"] == "concept-conventional"
    assert resumed["stage"] == "sizing"


def test_missing_requirements_are_reported():
    graph = build_design_graph()
    result = graph.invoke(
        {"project_id": "p1", "requirements": {"propulsion": {"type": "unknown"}}},
        {"configurable": {"thread_id": "p2"}},
    )
    assert "aircraft.mtow" in result["missing_fields"]
    assert "mission.cruise_speed" in result["missing_fields"]


# --------------------------------------------------------------------- api


@pytest.fixture()
def client(settings):
    from app.api.main import create_app

    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_api_design_flow(client):
    project = client.post("/api/projects", json={"name": "10 kg UAV"}).json()
    project_id = project["id"]
    assert client.put(f"/api/projects/{project_id}/requirements", json=REQUIREMENTS).status_code == 200

    task = client.post(f"/api/projects/{project_id}/design/start").json()
    deadline = time.time() + 10
    state = None
    while time.time() < deadline:
        state = client.get(f"/api/projects/{project_id}").json()
        if state["pending_approval"]:
            break
        time.sleep(0.05)
    assert state is not None and state["pending_approval"] is not None
    assert state["concepts"][0]["layout"] == "conventional"
    assert state["project"]["status"] == "waiting_for_user"

    approval_id = state["pending_approval"]["id"]
    decision = client.post(
        f"/api/approvals/{approval_id}/decide",
        json={"decision": "approved", "concept_id": "concept-conventional"},
    ).json()
    assert decision["revision"]["status"] == "approved"

    final = client.get(f"/api/projects/{project_id}").json()
    assert final["project"]["stage"] == "sizing"
    assert len(final["revisions"]) == 1
    assert client.get(f"/api/projects/{project_id}/artifacts").json()
    assert client.get(f"/api/tasks/{task['id']}").status_code == 200


def test_api_rejects_unknown_project(client):
    assert client.get("/api/projects/nope").status_code == 404
    assert client.post("/api/projects/nope/design/start").status_code == 404
