"""Shared base context for the native v5 agent engine (`NativeRuntime` in `native_loop.py`).

Owns per-run cancellation tokens, draft reset, and owned background task cancellation.
"""
from __future__ import annotations

import threading
from typing import Any

from app.agent3.models import Run, Thread
from app.agent3.tools import Registry

_CANCEL_LOCK = threading.Lock()


class Runtime:
    MAX_CANCEL_TOKENS = 256

    def __init__(self, state: Any, store: Any):
        self.state = state
        self.store = store
        self.registry = Registry()

    def has_live_browser(self) -> bool:
        return bool(getattr(self, "_browser_binding", False))

    def has_isolated_engine(self) -> bool:
        return bool(getattr(self, "_browser_binding", False))

    # ------------------------------------------------------------ cancellation

    def current_cancel(self):
        return getattr(self, "_active_token", None)

    def _cancel_token(self, run_id: str) -> threading.Event:
        with _CANCEL_LOCK:
            tokens = getattr(self.state, "a3cancel", None)
            if tokens is None:
                tokens = self.state.a3cancel = {}
            token = tokens.setdefault(run_id, threading.Event())
            if len(tokens) > self.MAX_CANCEL_TOKENS:
                for candidate in list(tokens):
                    if len(tokens) <= self.MAX_CANCEL_TOKENS:
                        break
                    if candidate == run_id:
                        continue
                    run = self.store.get_run(candidate)
                    if run is None or run.status in {"done", "failed", "cancelled"}:
                        tokens.pop(candidate, None)
            return token

    def _release_cancel_token(self, run_id: str) -> None:
        with _CANCEL_LOCK:
            getattr(self.state, "a3cancel", {}).pop(run_id, None)

    def _signal_terminal_cancel(self, run_id: str) -> None:
        """The durable stop won already; signal existing workers without allocating a token."""
        with _CANCEL_LOCK:
            token = getattr(self.state, "a3cancel", {}).pop(run_id, None)
            if token is not None:
                token.set()

    def _reset_draft(self, thread: Thread, run: Run, reason: str) -> None:
        self.store.event_bus.publish_ephemeral(thread.id, "stream_reset", {
            "thread_id": thread.id, "run_id": run.id, "reason": reason,
        })

    def _finish_cancelled(self, thread: Thread, run: Run) -> None:
        """Mark the run cancelled and stop the jobs it started."""
        self._reset_draft(thread, run, "cancelled")
        cancelled_tasks = self.cancel_owned_jobs(thread, run)
        payload = {"status": "cancelled"}
        if cancelled_tasks:
            payload["cancelled_tasks"] = cancelled_tasks
        persisted = self.store.get_run(run.id)
        if persisted and persisted.status not in {"queued", "running", "waiting_approval"}:
            return  # The stop transaction already published its authoritative outcome.
        self.store.append_event(thread.id, "run_state", payload, run.id)
        self.store.finish_run(run.id, "cancelled", "Stopped by user")
        self.store.set_thread_status(thread.id, "paused")

    def cancel_owned_jobs(self, thread: Thread, run: Run) -> list[str]:
        """Cancel historical tasks by durable owner. Active browser calls observe the run cancel token."""
        from app.domain.schemas import TERMINAL_TASK_STATUSES

        database = getattr(self.state, "database", None)
        cancelled = []
        if database is not None:
            for task in database.list_tasks(thread.project_id):
                if task.status not in TERMINAL_TASK_STATUSES and task.payload.get("agent_run_id") == run.id:
                    try:
                        if self.state.runner.cancel(task.id) is not None:
                            cancelled.append(task.id)
                    except Exception:  # Other owned tasks must still be cancelled.
                        continue
        return cancelled
