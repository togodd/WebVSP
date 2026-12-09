"""Run lifecycle and terminal state transitions."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from app.agent3.event_projector import EventProjector
from app.agent3.graph_factory import build_agent
from app.agent3.interrupts import RunInterrupts
from app.agent3.model_factory import cancel_run
from app.agent3.persistence.checkpoints import prune_thread_checkpoints
from app.agent3.runtime import Runtime
from app.agent3.task_middleware import TaskBudgetExceeded, WaitingForBrowser
from app.agent3.task_state import EngineeringTaskStore
from app.agent3.turn_messages import TurnMessages


class RunCoordinator(EventProjector, RunInterrupts, TurnMessages, Runtime):
    _agent = build_agent

    def resume_run(self, thread_id: str, run_id: str) -> None:

        """The queue path: replay the queued user message through the LangChain agent."""
        thread = self.store.get_thread(thread_id)
        run = self.store.get_run(run_id)
        if thread is None or run is None:
            return
        self.tasks = EngineeringTaskStore(self.store)
        text = self.store.run_user_message(thread_id, run_id)
        if not text:
            text = "继续上一轮未完成的任务。先核对已有的操作回执和作业状态。"
        self.run_turn(thread, run, text, replay=True)

    @contextmanager
    def _run_lifetime(self, run_id: str):
        try:
            yield
        finally:
            cancel_run(self.state, run_id)
            run = self.store.get_run(run_id)
            if run is None or run.status in {"done", "failed", "cancelled"}:
                self._release_cancel_token(run_id)

    def run_turn(self, thread: Any, run: Any, text: str, replay: bool = False) -> None:
        with self._run_lifetime(run.id):
            self._run_turn(thread, run, text, replay)

    def _run_turn(self, thread: Any, run: Any, text: str, replay: bool) -> None:
        token = self._cancel_token(run.id)
        self._active_token = token
        if token.is_set():
            # Stopped before this run started: never spend a model call.
            self._finish_cancelled(thread, run)
            return
        self.store.append_event(thread.id, "run_state", {"engine": "langchain"}, run.id)
        if not replay:
            self.store.append_event(thread.id, "user_message", {"text": text}, run.id)
        if not self.store.mark_execution_phase(thread.id, run.id, "running"):
            return
        self._project_id = thread.project_id
        self._thread_id = thread.id
        self._run_id = run.id
        self._active_run = run
        self._request_text = text
        task_store = EngineeringTaskStore(self.store)
        previous = task_store.current(thread.id)
        if previous and previous["status"] in {"paused", "waiting_browser", "blocked"}:
            # An explicit resume and a new turn both activate the task only after
            # the queue worker has claimed the thread.
            task_store.update(previous["id"], status="active")
        self._previous_terminal_task_id = (
            previous["id"] if previous and previous["status"] in {"completed", "stopped"} else None
        )
        if replay or self.store.run_host(run.id) or self.has_isolated_engine():
            self.bind_browser(thread, run.id)
        config = {"configurable": {"thread_id": thread.id}}
        try:
            agent, _ = self._agent(thread, thread.project_id, token)
            inputs = self._resolve_pending_on_resume(agent, thread, run, text)
            self._stream_agent(agent, thread, run, inputs, config)
        except Exception as error:
            self._suspend_or_fail(thread, run, error)
            return
        self._finish_if_done(thread, run)

    def _suspend_or_fail(self, thread: Any, run: Any, error: Exception) -> None:
        if self.current_cancel() is not None and self.current_cancel().is_set():
            self._finish_cancelled(thread, run)
            return
        self._reset_draft(thread, run, "suspended")
        if isinstance(error, (WaitingForBrowser, TaskBudgetExceeded)):
            waiting = isinstance(error, WaitingForBrowser)
            status = "waiting_browser" if waiting else "paused"
            reason = str(error)
            code = "HOST_OFFLINE" if waiting else "TASK_BUDGET"
            if waiting and getattr(self, "_interrupted_run", None) == run.id:
                code = "ISOLATED_INTERRUPTED"
                reason = "Browser disconnected during isolated work. Completed artifacts remain available; rerun the unfinished job after reconnecting."
            self.store.finish_execution(thread.id, run.id, "cancelled", status, reason=reason,
                                        task_status=status, checkpoint={"suspension_reason": reason},
                                        failure_details={"code": code})
            return
        from app.models.provider_failure import classify

        failure = classify(error)
        reason = failure.message if failure else str(error)[:800]
        self.store.finish_execution(thread.id, run.id, "failed", "failed", reason=reason,
                                    task_status="paused", checkpoint={"summary": reason[:400]},
                                    failure_details=failure.public() if failure else None)

    def publish_task(self) -> None:
        task = self.tasks.current(self._thread_id)
        if task:
            self.store.append_event(self._thread_id, "task_progress", {"task": task}, self._run_id)

    def _finish_if_done(self, thread: Any, run: Any) -> None:
        self._reset_draft(thread, run, "finished")
        if not self.store.can_dispatch(thread.id, run.id):
            return
        status = self.store.get_thread(thread.id).status
        if status in ("waiting_approval", "waiting_question"):
            self.store.append_event(thread.id, "run_state", {"status": status}, run.id)
            return
        task = self.tasks.current(thread.id) if hasattr(self, "tasks") else None
        guard = getattr(self, "_workspace_save_guard", None)
        if guard is not None and guard.stopped:
            active_task = bool(task and task["status"] == "active")
            self._finish_completed(thread, run, "paused" if active_task else "idle",
                                   task_status="paused" if active_task else None)
            return
        if task and task["status"] in {"waiting_browser", "paused", "blocked"}:
            next_status = "waiting_browser" if task["status"] == "waiting_browser" else "paused"
            self.store.finish_execution(thread.id, run.id, "cancelled", next_status, reason="Task checkpoint suspended")
            return
        completed = bool(task and task["status"] == "active" and all(stage["status"] == "completed" for stage in task["stages"]))
        self._finish_completed(thread, run, "idle", task_status="completed" if completed else None)

    def _finish_completed(self, thread, run, status, *, task_status=None):
        if self.store.finish_execution(thread.id, run.id, "done", status, task_status=task_status):
            prune_thread_checkpoints(getattr(self.state, "a3checkpointer", None), thread.id)
            if status == "idle":
                from app.agent3.memory_extractor import schedule_auto_extract

                schedule_auto_extract(self.state, self.store, thread.id, run.id)
