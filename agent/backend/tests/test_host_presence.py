"""Tasks that need the page wait for it instead of failing (page-bound compute)."""
from __future__ import annotations

import time

import pytest

from app.compute.host import HostError, RecordingHost
from app.compute.registry import HostRegistry
from app.domain.schemas import Project, TaskStatus, TaskType
from app.store.sqlite_store import Database
from app.tasks.runner import TaskContext, TaskRunner


@pytest.fixture()
def database(tmp_path):
    db = Database(tmp_path / "agent.db")
    db.init()
    db.save_project(Project(id="p1", name="x"))
    return db


def test_host_task_waits_when_the_page_is_closed(database):
    hosts = HostRegistry()
    runner = TaskRunner(database, hosts=hosts)
    runner.register(TaskType.geometry_build, lambda context: {"ok": True})

    task = runner.submit(project_id="p1", task_type=TaskType.geometry_build, requires_host=True)
    assert task.status is TaskStatus.waiting_for_host
    assert database.get_task(task.id).status is TaskStatus.waiting_for_host
    assert runner.wait(task.id, timeout=0.2) is not None


def test_connecting_the_host_runs_the_waiting_task(database):
    hosts = HostRegistry()
    runner = TaskRunner(database, hosts=hosts)
    ran: list[str] = []

    def handler(context: TaskContext):
        ran.append(context.task.id)
        return {"ok": True}

    runner.register(TaskType.geometry_build, handler)
    task = runner.submit(project_id="p1", task_type=TaskType.geometry_build, requires_host=True)
    assert ran == []

    hosts.connect(RecordingHost())
    deadline = time.time() + 5
    while time.time() < deadline and database.get_task(task.id).status is not TaskStatus.succeeded:
        time.sleep(0.02)
    assert ran == [task.id]
    assert database.get_task(task.id).status is TaskStatus.succeeded


def test_disconnecting_pauses_running_host_tasks(database):
    hosts = HostRegistry()
    runner = TaskRunner(database, hosts=hosts)
    hosts.connect(RecordingHost())

    import threading

    started = threading.Event()

    def handler(context: TaskContext):
        started.set()
        for _ in range(200):
            context.raise_if_cancelled()
            time.sleep(0.01)
        return {"ok": True}

    runner.register(TaskType.vspaero, handler)
    task = runner.submit(project_id="p1", task_type=TaskType.vspaero, requires_host=True)
    assert started.wait(2)
    hosts.disconnect()
    time.sleep(0.2)
    paused = database.get_task(task.id)
    assert paused.status is TaskStatus.paused
    assert paused.requires_host is True


def test_host_error_pauses_instead_of_failing(database):
    hosts = HostRegistry()
    runner = TaskRunner(database, hosts=hosts)
    hosts.connect(RecordingHost())

    def handler(context: TaskContext):
        raise HostError("page went away")

    runner.register(TaskType.vspaero, handler)
    task = runner.submit(project_id="p1", task_type=TaskType.vspaero, requires_host=True)
    deadline = time.time() + 5
    while time.time() < deadline:
        current = database.get_task(task.id)
        if current.status in (TaskStatus.paused, TaskStatus.failed):
            break
        time.sleep(0.02)
    assert database.get_task(task.id).status is TaskStatus.paused
    assert database.get_task(task.id).error is None


def test_pure_python_tasks_do_not_need_a_host(database):
    hosts = HostRegistry()
    runner = TaskRunner(database, hosts=hosts)
    runner.register(TaskType.requirement_analysis, lambda context: {"ok": True})
    task = runner.submit(project_id="p1", task_type=TaskType.requirement_analysis)
    assert task.status is TaskStatus.queued
    finished = runner.wait(task.id, timeout=5)
    assert finished is not None and finished.status is TaskStatus.succeeded
