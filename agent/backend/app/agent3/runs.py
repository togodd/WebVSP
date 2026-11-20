"""Run execution in the background so HTTP requests never wait for the model.

A run is queued, picked up by a single worker thread, and every step appends events.
Requests return 202 with the run id; clients follow the thread's SSE stream. When the
worker stops (including a process restart) the run is marked interrupted rather than
silently lost, and a paused run can be resumed from its durable state.
"""
from __future__ import annotations

import queue
import threading
from typing import Any, Callable

from app.agent3.models import Run


class RunQueue:
    def __init__(self, worker: Callable[[str, str], None]):
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._worker = worker
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="agent3-runner", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(("", ""))  # wake the loop

    def submit(self, thread_id: str, run_id: str) -> None:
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
            except Exception as error:  # noqa: BLE001 - the worker reports through events
                import sys

                import sys

                print(f"[agent3] run {run_id} failed: {error!r}", file=sys.stderr, flush=True)
                continue


class RunService:
    """Owns the queue and marks interrupted runs on startup."""

    def __init__(self, runtime_factory: Callable[[], Any], store: Any):
        self.store = store
        self.runtime_factory = runtime_factory
        self.queue = RunQueue(self._execute)
        self.queue.start()
        # Reaping belongs to process start, not to a request that may already own a
        # run; calling it here would mark the caller's own run as interrupted.

    def reap_interrupted(self) -> None:
        """Called once at startup: runs left behind by a previous process."""
        self._reap()

    def submit(self, thread_id: str, run_id: str) -> None:
        self.queue.submit(thread_id, run_id)

    def _execute(self, thread_id: str, run_id: str) -> None:
        run = self.store.get_run(run_id)
        if run is None:
            return
        runtime = self.runtime_factory(thread_id)
        runtime.resume_run(thread_id, run_id)

    def _reap(self) -> None:
        """Runs left 'running' by a previous process are interrupted, not invisible."""
        for run in self.store.list_runs_by_status("running"):
            self.store.finish_run(run.id, "failed", "进程重启前未完成；可从事件流查看进度并重试")


def run_or_enqueue(store: Any, service: RunService, thread_id: str, text: str | None = None) -> Run:
    run = store.create_run(thread_id)
    if text is not None:
        store.append_event(thread_id, "user_message", {"text": text}, run.id)
    service.submit(thread_id, run.id)
    return run
