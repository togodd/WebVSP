"""Project storage, artifacts and the durable task runner."""

from __future__ import annotations

import threading
import time

import pytest

from app.artifacts.store import ArtifactStore
from app.config import Settings
from app.domain.schemas import DesignRevision, Project, Task, TaskStatus, TaskType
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


# ------------------------------------------------------------------ store


def test_project_and_revision_roundtrip(database):
    project = Project(id="p1", name="10 kg UAV")
    database.save_project(project)
    assert database.get_project("p1").name == "10 kg UAV"

    database.save_requirements("p1", None, {"aircraft": {"layout": "conventional"}})
    assert database.get_requirements("p1")["aircraft"]["layout"] == "conventional"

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
    database.save_task(Task(id="t1", project_id="p1", task_type=TaskType.vspaero,
                            status=TaskStatus.running))
    recovered = TaskRunner(database).recover()
    assert [task.id for task in recovered] == ["t1"]
    assert database.get_task("t1").status.value == "stale"


# ------------------------------------------------------------------- domain


def test_missing_requirements_are_reported():
    from app.domain.schemas import Requirements

    requirements = Requirements.model_validate({"propulsion": {"type": "unknown"}})
    missing = requirements.missing_fields()
    assert "aircraft.mtow" in missing
    assert "mission.cruise_speed" in missing
