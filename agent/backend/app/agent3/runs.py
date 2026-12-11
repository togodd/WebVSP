"""Run execution in the background so HTTP requests never wait for the model.

A run is queued, claimed by one worker, and every step appends events.
Requests return 202 with the run id; clients follow the thread's SSE stream. When the
worker stops (including a process restart) the run is marked interrupted rather than
silently lost, and a paused run can be resumed from its durable state.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import weakref
from collections.abc import Callable
from datetime import UTC
from typing import Any

from app.config import agent_workers

logger = logging.getLogger(__name__)


class RunQueue:
    # One slow run must not hide every later turn: the page shows "nothing happened"
    # when a stuck run holds the only worker, so run several independently.
    WORKERS = 4

    def __init__(self, worker: Callable[[str, str], None], workers: int | None = None):
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._worker = worker
        self.workers = max(1, int(workers if workers is not None else self.WORKERS))
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if any(thread.is_alive() for thread in self._threads):
                return
            self._stop.clear()
            self._threads = [threading.Thread(target=self._loop, name=f"agent3-runner-{index}", daemon=True)
                             for index in range(self.workers)]
            for thread in self._threads:
                thread.start()

    def stop(self, timeout: float = 5.0) -> bool:
        self._stop.set()
        for _ in self._threads:
            self._queue.put(("", ""))
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(max(0, deadline - time.monotonic()))
        return all(not thread.is_alive() for thread in self._threads)

    def submit(self, thread_id: str, run_id: str) -> None:
        with self._lock:
            if self._stop.is_set():
                raise RuntimeError("Agent queue is shutting down")
            self._queue.put((thread_id, run_id))

    def busy(self) -> bool:
        return not self._queue.empty()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                thread_id, run_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if not thread_id or self._stop.is_set():
                continue
            try:
                self._worker(thread_id, run_id)
            except Exception:  # noqa: BLE001 - the worker reports through events
                logger.exception("[agent3] run %s failed", run_id)
                continue


class RunService:
    """Owns the queue and marks interrupted runs on startup."""

    _tracked: weakref.WeakSet[RunService] = weakref.WeakSet()
    _tracked_lock = threading.Lock()

    def __init__(self, runtime_factory: Callable[[], Any], store: Any, workers: int | None = None):
        self.store = store
        self.runtime_factory = runtime_factory
        # Serialize writers per thread ID until their active stream actually exits,
        # even if the durable run was already marked stopped.
        from weakref import WeakValueDictionary
        self._graph_locks = WeakValueDictionary()
        self._graph_locks_guard = threading.Lock()
        configured = workers
        if configured is None:
            configured = agent_workers()
        self.queue = RunQueue(self._execute, workers=configured)
        self.queue.start()
        self._approval_waiters: dict[str, tuple[threading.Event, dict[str, Any], str | None]] = {}
        self._approval_lock = threading.Lock()
        self._stop = threading.Event()
        self._watchdog = threading.Thread(target=self._watch, name="agent3-watchdog", daemon=True)
        self._watchdog.start()
        with self._tracked_lock:
            self._tracked.add(self)
        # Reaping belongs to process start, not to a request that may already own a
        # run; calling it here would mark the caller's own run as interrupted.

    def reap_interrupted(self) -> None:
        """Called once at startup: runs left behind by a previous process."""
        self._reap()

    def submit(self, thread_id: str, run_id: str) -> None:
        if self._stop.is_set():
            raise RuntimeError("Agent service is shutting down")
        self.queue.submit(thread_id, run_id)

    def submit_approval(
        self,
        approval: Any,
        approved: bool,
        *,
        reason: str | None = None,
    ) -> tuple[threading.Event, dict[str, Any]]:
        """Resume a claimed approval through the bounded run queue, not a raw thread."""
        if self._stop.is_set():
            raise RuntimeError("Agent service is shutting down")
        event = threading.Event()
        outcome: dict[str, Any] = {}
        with self._approval_lock:
            self._approval_waiters[approval.id] = (event, outcome, reason)
        self.queue.submit(approval.thread_id, f"approval:{approval.id}:{1 if approved else 0}")
        return event, outcome

    def close(self, state: Any, timeout: float = 5.0) -> bool:
        from app.agent3.provider_client import cancel_run

        self._stop.set()
        with self._approval_lock:
            for event, _, _ in self._approval_waiters.values():
                event.set()
        for run in self.store.list_runs_by_status("running"):
            thread = self.store.get_thread(run.thread_id)
            if thread and thread.status == "running":
                self.runtime_factory(run.thread_id)._signal_terminal_cancel(run.id)
                cancel_run(state, run.id)
        return self.stop(timeout)

    def stop(self, timeout: float = 5.0) -> bool:
        """Stop local workers without requiring an AppState or touching durable runs."""
        self._stop.set()
        stopped = self.queue.stop(timeout)
        self._watchdog.join(timeout=1)
        with self._tracked_lock:
            self._tracked.discard(self)
        return stopped and not self._watchdog.is_alive()

    @classmethod
    def live_instances(cls) -> list[RunService]:
        with cls._tracked_lock:
            return list(cls._tracked)

    def graph_lock(self, thread_id: str):
        with self._graph_locks_guard:
            lock = self._graph_locks.get(thread_id)
            if lock is None:
                lock = threading.RLock()
                self._graph_locks[thread_id] = lock
            return lock

    def _execute(self, thread_id: str, run_id: str) -> None:
        with self.graph_lock(thread_id):
            if run_id.startswith("approval:"):
                _, approval_id, approved = run_id.split(":", 2)
                with self._approval_lock:
                    event, outcome, reason = self._approval_waiters.pop(approval_id, (None, {}, None))
                try:
                    approval = self.store.get_approval(approval_id)
                    if approval is None:
                        outcome["error"] = LookupError("approval not found")
                    else:
                        outcome["resumed"] = self.runtime_factory(thread_id).resume(
                            approval, approved == "1", claimed=True, reason=reason
                        )
                except BaseException as error:  # noqa: BLE001 - route reports the failure
                    outcome["error"] = error
                finally:
                    if event is not None:
                        event.set()
                return
            if run_id.startswith("question:"):
                runtime = self.runtime_factory(thread_id)
                runtime.resume_question(run_id.removeprefix("question:"))
                return
            if not self.store.claim_queued_run(thread_id, run_id):
                return
            runtime = self.runtime_factory(thread_id)
            runtime.resume_run(thread_id, run_id)

    def _watch(self) -> None:
        """A run whose thread died must not block the queue or claim to be running."""
        while not self._stop.wait(120):
            try:
                self._reap_stale()
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Agent watchdog scan failed")

    def _reap_stale(self, now=None) -> None:
        from datetime import datetime

        from app.agent3.provider_client import cancel_run

        now = now or datetime.now(UTC)

        def aware(value):
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

        for run in self.store.list_runs_by_status("running"):
            thread = self.store.get_thread(run.thread_id)
            if not thread or thread.status != "running":
                continue  # Human waits are not stalled executions.
            started = aware(run.started_at)
            last_text = self.store.run_activity(thread.id, run.id)
            last = aware(datetime.fromisoformat(last_text)) if last_text else started
            idle_seconds = (now - max(started, last)).total_seconds()
            age_seconds = (now - started).total_seconds()
            if idle_seconds < 600 and age_seconds < 3600:
                continue
            reason = (
                "长时间没有进展；本轮已中断，检查点可继续。"
                if idle_seconds >= 600
                else "单轮运行已达最大时长上限（60 分钟）；本轮已暂停，检查点可继续。"
            )
            if self.store.finish_execution(thread.id, run.id, "failed", "paused", reason=reason, task_status="paused",
                                           expected_activity=(run.started_at.isoformat(), last_text)):
                runtime = self.runtime_factory(thread.id)
                runtime._signal_terminal_cancel(run.id)
                cancel_run(runtime.state, run.id)
                runtime.cancel_owned_jobs(thread, run)

    def _reap(self) -> None:
        """Runs left 'running' by a previous process are interrupted, not invisible."""
        from app.agent3.task_state import EngineeringTaskStore
        tasks = EngineeringTaskStore(self.store)
        # The queue lives in memory. If the previous process died before a worker
        # claimed a durable turn, leave the receipt intact and allow explicit resume.
        for run in self.store.list_runs_by_status("queued"):
            self.store.finish_queued_run(run.thread_id, "failed", "Interrupted before worker claim; click Resume to continue.",
                                         run_id=run.id)
        for run in self.store.list_runs_by_status("running"):
            thread = self.store.get_thread(run.thread_id)
            if thread and thread.status in {"waiting_question", "waiting_approval"}:
                continue  # Human interrupt is durably persisted in SQLite and resumable.
            self.store.finish_run(run.id, "failed", "Interrupted by server restart; checkpoint saved, click Resume to continue.")
            self.store.set_thread_status(run.thread_id, "paused")
            task = tasks.current(run.thread_id)
            if task and task["status"] == "active":
                task = tasks.update(task["id"], status="paused")
                self.store.append_event(run.thread_id, "task_progress", {"task":task}, run.id)
