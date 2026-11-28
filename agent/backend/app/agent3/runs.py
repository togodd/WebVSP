"""Run execution in the background so HTTP requests never wait for the model.

A run is queued, claimed by one worker, and every step appends events.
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
    # One slow run must not hide every later turn: the page shows "nothing happened"
    # when a stuck run holds the only worker, so run several independently.
    WORKERS = 4

    def __init__(self, worker: Callable[[str, str], None]):
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._worker = worker
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if any(thread.is_alive() for thread in self._threads):
                return
            self._stop.clear()
            self._threads = [threading.Thread(target=self._loop, name=f"agent3-runner-{index}", daemon=True)
                             for index in range(self.WORKERS)]
            for thread in self._threads:
                thread.start()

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

                print(f"[agent3] run {run_id} failed: {error!r}", file=sys.stderr, flush=True)
                continue


class RunService:
    """Owns the queue and marks interrupted runs on startup."""

    def __init__(self, runtime_factory: Callable[[], Any], store: Any):
        self.store = store
        self.runtime_factory = runtime_factory
        self.queue = RunQueue(self._execute)
        self.queue.start()
        threading.Thread(target=self._watch, name="agent3-watchdog", daemon=True).start()
        # Reaping belongs to process start, not to a request that may already own a
        # run; calling it here would mark the caller's own run as interrupted.

    def reap_interrupted(self) -> None:
        """Called once at startup: runs left behind by a previous process."""
        self._reap()

    def submit(self, thread_id: str, run_id: str) -> None:
        self.queue.submit(thread_id, run_id)

    def _execute(self, thread_id: str, run_id: str) -> None:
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
        import time

        while True:
            time.sleep(120)
            try:
                self._reap_stale()
            except Exception:  # noqa: BLE001 - the watchdog must keep running
                continue

    def _reap_stale(self) -> None:
        import time
        from datetime import datetime

        stale_after = 1800  # a legitimate long python_run stays well under this
        idle_after = 600  # no event for ten minutes: the turn is not progressing
        for run in self.store.list_runs_by_status("running"):
            started = run.started_at or ""
            try:
                age = time.time() - datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
            # A run that stopped producing events keeps a worker slot and starves the queue;
            # judge by inactivity as well as by total age.
            last = self.store.last_event_at(run.thread_id)
            idle = age
            if last:
                try:
                    idle = time.time() - datetime.fromisoformat(str(last).replace("Z", "+00:00")).timestamp()
                except ValueError:
                    idle = age
            if age < stale_after and idle < idle_after:
                continue
            thread = self.store.get_thread(run.thread_id)
            if thread and thread.status in {"waiting_question", "waiting_approval"}:
                continue
            self.store.finish_run(run.id, "failed", "长时间没有进展，已判定中断；检查点保留，可继续")
            self.store.set_thread_status(run.thread_id, "paused")
            self.store.append_event(run.thread_id, "error",
                                    {"message": "这一轮长时间没有进展，已停止。可以继续或重新提问。"}, run.id)
            self.store.append_event(run.thread_id, "run_state", {"status": "paused"}, run.id)

    def _reap(self) -> None:
        """Runs left 'running' by a previous process are interrupted, not invisible."""
        from app.agent3.task_state import EngineeringTaskStore
        tasks = EngineeringTaskStore(self.store)
        # The queue lives in memory. If the previous process died before a worker
        # claimed a durable turn, leave the receipt intact and allow explicit resume.
        for run in self.store.list_runs_by_status("queued"):
            self.store.finish_queued_run(run.thread_id, "failed", "进程重启前未领取；可继续",
                                         run_id=run.id)
        for run in self.store.list_runs_by_status("running"):
            thread = self.store.get_thread(run.thread_id)
            if thread and thread.status in {"waiting_question", "waiting_approval"}:
                continue  # LangChain persisted this human interrupt; it is resumable.
            self.store.finish_run(run.id, "failed", "进程重启前未完成；检查点已保存，可继续")
            self.store.set_thread_status(run.thread_id, "paused")
            task = tasks.current(run.thread_id)
            if task and task["status"] == "active":
                task = tasks.update(task["id"], status="paused")
                self.store.append_event(run.thread_id, "task_progress", {"task":task}, run.id)


def run_or_enqueue(store: Any, service: RunService, thread_id: str, text: str | None = None) -> Run:
    run, _, created = store.enqueue_run(thread_id, message={"text": text} if text is not None else None)
    if created:
        service.submit(thread_id, run.id)
    return run
