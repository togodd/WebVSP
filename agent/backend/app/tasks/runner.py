"""Durable task execution.

A task is a row in SQLite, not a coroutine. The runner owns a small thread pool,
writes progress and events as it goes, honours cancellation, and leaves enough on
disk that a restarted process can tell what was running.
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from app.compute.host import CallError, HostError
from app.compute.registry import HostRegistry
from app.domain.schemas import (
    TERMINAL_TASK_STATUSES,
    Task,
    TaskEvent,
    TaskStatus,
    TaskType,
    utcnow,
)
from app.store.sqlite_store import Database


def new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class TaskContext:
    """What a handler may do to its task."""

    task: Task
    database: Database
    _cancelled: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise TaskCancelled()

    def progress(self, value: float, node: str = "") -> None:
        with self._lock:
            self.task.progress = max(0.0, min(1.0, value))
            if node:
                self.task.current_node = node
            self.task.heartbeat_at = utcnow()
            self.database.save_task(self.task)
        self.emit("progress", {"progress": self.task.progress, "node": self.task.current_node})

    def log(self, message: str, **payload: Any) -> None:
        self.emit("log", {"message": message, **payload})

    def checkpoint(self, checkpoint_id: str) -> None:
        with self._lock:
            self.task.checkpoint_id = checkpoint_id
            self.task.heartbeat_at = utcnow()
            self.database.save_task(self.task)
        self.emit("checkpoint", {"checkpoint_id": checkpoint_id})

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        self.database.add_task_event(
            TaskEvent(id=new_id(), task_id=self.task.id, event_type=event_type, payload=payload)  # type: ignore[arg-type]
        )


class TaskCancelled(Exception):
    """Raised inside a handler when the task was cancelled."""


Handler = Callable[[TaskContext], dict[str, Any] | None]


class TaskRunner:
    def __init__(self, database: Database, workers: int = 2, hosts: HostRegistry | None = None):
        if not 1 <= workers <= 8:
            raise ValueError("TaskRunner workers must be within 1..8")
        self.database = database
        self.hosts = hosts or HostRegistry()
        self._handlers: dict[str, Handler] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._cancel_flags: dict[str, threading.Event] = {}
        self._slots = threading.Semaphore(workers)
        self._lock = threading.Lock()
        self._closing = False
        self.hosts.on_connect(lambda _host: self.resume_waiting())
        self.hosts.on_disconnect(self.pause_for_host_loss)

    # ------------------------------------------------------------- registry

    def register(self, task_type: TaskType, handler: Handler) -> None:
        self._handlers[task_type.value] = handler

    # --------------------------------------------------------------- submit

    def submit(
        self,
        *,
        project_id: str,
        task_type: TaskType,
        revision_id: str | None = None,
        payload: dict[str, Any] | None = None,
        requires_host: bool = False,
    ) -> Task:
        with self._lock:
            if self._closing:
                raise RuntimeError("Task runner is shutting down")
        task = Task(
            id=new_id(),
            project_id=project_id,
            revision_id=revision_id,
            task_type=task_type,
            payload=payload or {},
            requires_host=requires_host,
        )
        task.error = None
        if requires_host and not self.hosts.available:
            # Nothing to execute against: keep the row, wait for the page.
            task.status = TaskStatus.waiting_for_host
            self.database.save_task(task)
            self.database.add_task_event(
                TaskEvent(id=new_id(), task_id=task.id, event_type="log",
                          payload={"message": "waiting for the WebVSP host"})
            )
            return task
        self.database.save_task(task)
        self.database.add_task_event(
            TaskEvent(id=new_id(), task_id=task.id, event_type="log",
                      payload={"message": "queued", "payload": payload or {}})
        )
        thread = threading.Thread(target=self._run, args=(task.id, payload or {}), daemon=True,
                                  name=f"task-{task.id}")
        with self._lock:
            if self._closing:
                self._finish(task, TaskStatus.cancelled, {"message": "service shutting down"})
                return task
            self._threads[task.id] = thread
            self._cancel_flags[task.id] = threading.Event()
            thread.start()
        return task

    # ---------------------------------------------------------------- run

    def _run(self, task_id: str, payload: dict[str, Any]) -> None:
        try:
            self._execute(task_id, payload)
        finally:
            with self._lock:
                self._threads.pop(task_id, None)
                self._cancel_flags.pop(task_id, None)

    def _execute(self, task_id: str, payload: dict[str, Any]) -> None:
        with self._slots:
            task = self.database.get_task(task_id)
            if task is None or task.status in TERMINAL_TASK_STATUSES:
                return
            cancel = self._cancel_flags.get(task_id, threading.Event())
            if task.cancellation_requested or cancel.is_set():
                self._finish(task, TaskStatus.cancelled, {"message": "cancelled before execution"})
                return
            handler = self._handlers.get(task.task_type.value)
            if handler is None:
                self._finish(task, TaskStatus.failed, {"message": f"no handler for {task.task_type.value}"})
                return
            context = TaskContext(task=task, database=self.database, _cancelled=cancel)
            task.status = TaskStatus.running
            task.started_at = utcnow()
            task.worker_id = "local-1"
            self.database.save_task(task)
            context.emit("started", {"task_type": task.task_type.value})
            try:
                context.raise_if_cancelled()
                result = handler(context) or {}
                if cancel.is_set():
                    raise TaskCancelled()
                self._finish(task, TaskStatus.succeeded, result)
            except TaskCancelled:
                task.cancellation_requested = True
                self._finish(task, TaskStatus.cancelled, {"message": "cancelled"})
            except CallError as error:
                # The page answered but the tool call failed. This used to re-raise and
                # kill the worker thread, leaving the row "running" forever.
                self._finish(task, TaskStatus.failed, {"message": str(error)})
            except HostError as error:
                if cancel.is_set():
                    task.cancellation_requested = True
                    self._finish(task, TaskStatus.cancelled, {"message": "cancelled"})
                    return
                # The page went away mid-call: pause, keep the payload, wait for it.
                task.status = TaskStatus.paused
                task.heartbeat_at = utcnow()
                self.database.save_task(task)
                self.database.add_task_event(
                    TaskEvent(id=new_id(), task_id=task.id, event_type="log",
                              payload={"message": f"paused: {error}"})
                )
            except Exception as error:  # noqa: BLE001 - the row is the report
                self._finish(task, TaskStatus.failed, {
                    "message": str(error),
                    "traceback": traceback.format_exc(limit=8),
                })

    def _finish(self, task: Task, status: TaskStatus, payload: dict[str, Any]) -> None:
        task.status = status
        task.finished_at = utcnow()
        if status is TaskStatus.failed:
            task.error = payload
        self.database.save_task(task)
        self.database.add_task_event(
            TaskEvent(id=new_id(), task_id=task.id, event_type=status.value, payload=payload)  # type: ignore[arg-type]
        )

    def resume_waiting(self) -> list[Task]:
        """Dispatch the tasks that were waiting for a host."""
        if self._closing:
            return []
        resumed: list[Task] = []
        for task in self.database.list_tasks_by_status(TaskStatus.waiting_for_host):
            self._dispatch(task)
            resumed.append(task)
        for task in self.database.list_tasks_by_status(TaskStatus.paused):
            self._dispatch(task)
            resumed.append(task)
        return resumed

    def pause_for_host_loss(self) -> None:
        for task in self.database.list_tasks_by_status(TaskStatus.running):
            if not task.requires_host:
                continue
            task.status = TaskStatus.paused
            task.heartbeat_at = utcnow()
            self.database.save_task(task)
            self.database.add_task_event(
                TaskEvent(id=new_id(), task_id=task.id, event_type="log",
                          payload={"message": "paused: host disconnected"})
            )

    def _dispatch(self, task: Task) -> None:
        with self._lock:
            if self._closing:
                return
            current = self.database.get_task(task.id)
            prior = self._threads.get(task.id)
            if (current is None or current.status in TERMINAL_TASK_STATUSES or current.cancellation_requested
                    or prior is not None and prior.is_alive()):
                return
            current.status = TaskStatus.running
            current.started_at = utcnow()
            self.database.save_task(current)
            thread = threading.Thread(target=self._run, args=(current.id, current.payload), daemon=True,
                                      name=f"task-{current.id}")
            self._threads[current.id] = thread
            self._cancel_flags[current.id] = threading.Event()
            thread.start()

    # -------------------------------------------------------------- control

    def close(self, timeout: float = 5.0) -> bool:
        with self._lock:
            self._closing = True
            for flag in self._cancel_flags.values():
                flag.set()
            threads = list(self._threads.values())
        deadline = time.monotonic() + timeout
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(max(0, deadline - time.monotonic()))
        return all(not thread.is_alive() for thread in threads)

    def cancel(self, task_id: str) -> Task | None:
        with self._lock:
            task = self.database.get_task(task_id)
            if task is None or task.status in TERMINAL_TASK_STATUSES:
                return task
            flag = self._cancel_flags.get(task_id)
            if flag:
                flag.set()
            task.cancellation_requested = True
            worker = self._threads.get(task_id)
            if worker is None or not worker.is_alive():
                self._finish(task, TaskStatus.cancelled, {"message": "cancelled without an active worker"})
            else:
                self.database.save_task(task)
                self.database.add_task_event(
                    TaskEvent(id=new_id(), task_id=task_id, event_type="log", payload={"message": "cancel requested"})
                )
            return task

    def wait(self, task_id: str, timeout: float = 5.0) -> Task | None:
        thread = self._threads.get(task_id)
        if thread:
            thread.join(timeout)
        return self.database.get_task(task_id)

    def recover(self) -> list[Task]:
        """Anything that was running when the process died is not running now."""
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
