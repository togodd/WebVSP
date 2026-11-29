"""Task runner failure paths: a failed page call must finish the row, not kill the worker."""
from __future__ import annotations

import time

from app.compute.host import CallError
from app.domain.schemas import Project, TaskStatus, TaskType
from app.store.sqlite_store import Database
from app.tasks.runner import TaskRunner


def test_call_error_marks_the_task_failed(tmp_path):
    database = Database(tmp_path / "agent.db")
    database.init()
    database.save_project(Project(id="p1", name="UAV"))
    runner = TaskRunner(database)

    def handler(_context):
        raise CallError("tool failed")

    runner.register(TaskType.vspaero, handler)
    task = runner.submit(project_id="p1", task_type=TaskType.vspaero)
    deadline = time.time() + 5
    finished = None
    while time.time() < deadline:
        finished = database.get_task(task.id)
        if finished and finished.status in (TaskStatus.succeeded, TaskStatus.failed):
            break
        time.sleep(0.02)
    assert finished is not None
    assert finished.status is TaskStatus.failed
    assert "tool failed" in str(finished.error)
