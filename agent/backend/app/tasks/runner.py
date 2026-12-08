"""Lightweight task record cancellation and restart recovery.

Historical domain tasks are stored in SQLite; Agent3 runs have superseded the legacy
background thread-pool executor. This module preserves `/api/tasks/*` read/cancel and
startup stale-task recovery without spawning idle worker threads or host WS hooks.
"""
from __future__ import annotations

import threading
import uuid

from app.domain.schemas import (
    TERMINAL_TASK_STATUSES,
    Task,
    TaskEvent,
    TaskStatus,
    utcnow,
)
from app.store.sqlite_store import Database


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class TaskRunner:
    """Zero-thread controller for cancelling and recovering persisted domain tasks."""

    def __init__(self, database: Database):
        self.database = database
        self._lock = threading.Lock()

    def cancel(self, task_id: str) -> Task | None:
        with self._lock:
            task = self.database.get_task(task_id)
            if task is None or task.status in TERMINAL_TASK_STATUSES:
                return task
            task.cancellation_requested = True
            task.status = TaskStatus.cancelled
            task.finished_at = utcnow()
            self.database.save_task(task)
            self.database.add_task_event(
                TaskEvent(
                    id=new_id(),
                    task_id=task.id,
                    event_type="cancelled",
                    payload={"message": "cancelled without an active worker"},
                )
            )
            return task

    def recover(self) -> list[Task]:
        """Mark any historical task left in `running` state before restart as `stale`."""
        recovered: list[Task] = []
        for task in self.database.list_tasks_by_status(TaskStatus.running):
            task.status = TaskStatus.stale
            task.error = {"message": "process restarted while the task was running"}
            task.finished_at = utcnow()
            self.database.save_task(task)
            self.database.add_task_event(
                TaskEvent(id=new_id(), task_id=task.id, event_type="failed", payload=task.error)
            )
            recovered.append(task)
        return recovered

    def close(self, timeout: float = 5.0) -> bool:
        return True
