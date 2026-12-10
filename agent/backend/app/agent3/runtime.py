"""Shared context for the agent engine.

The loop lives in `langchain_engine` (LangChain's `create_agent`); this class keeps the
pieces both the engine and the tests need: the compact conversation history, the enabled
skills block, confirmed memory, and the per-run cancellation/timeout state.

There is no fallback planner and no JSON action protocol: without a model there is
nothing to run, and the engine reports that instead of pretending to answer.
"""
from __future__ import annotations

import json
import threading
from typing import Any

from app.agent3.models import Run, Thread
from app.agent3.tools import Registry

SYSTEM = """You are the WebVSP engineering agent.
Answer with tools; never invent a model value.
"""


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

    # -------------------------------------------------------------- context

    def _skills_block(self, thread: Thread) -> str:
        """Metadata-first skills: body/references load only through skill.load."""
        from app.agent3 import skill_registry

        try:
            items = [item for item in skill_registry.list_skills(self.store, thread.project_id)
                     if item.get("enabled")]
        except Exception:  # noqa: BLE001 - skills are optional
            return ""
        pinned = getattr(self, "_skill_pins", None)
        if pinned is None:
            pinned = {}
            for item in sorted(items, key=lambda row: bool(row.get("shared"))):
                pinned.setdefault(item["name"], {"digest": item.get("digest"), "version": item.get("version"),
                                                 "description": item.get("description", ""),
                                                 "scripts": item.get("scripts") or []})
            self._skill_pins = pinned
        available = {(item["name"], item.get("digest")) for item in items}
        visible = {name: item for name, item in pinned.items() if (name, item["digest"]) in available}
        if not visible:
            return ""
        loader = 'knowledge(action="skill_load", name=...)'
        lines = [f"Available skills (metadata only; call {loader} for the body or section directory):"]
        for name, item in list(visible.items())[:12]:
            scripts = item.get("scripts") or []
            lines.append(f"- {name}@{item.get('version', 'local')} digest={item.get('digest')}: "
                         f"{item.get('description', '')[:300]}"
                         + (f" [scripts: {', '.join(scripts)}]" if scripts else ""))
        return "\n".join(lines)

    def _memory_block(self, project_id: str, thread_id: str | None = None) -> str:
        """Approved memory feeds the model; separate global preferences from prior-thread design notes."""
        try:
            approved = self.store.list_memory(project_id, "approved")[:20]
            rejected = self.store.list_memory(project_id, "rejected")[:10]
        except Exception:  # noqa: BLE001 - memory is optional
            return ""
        if not approved and not rejected:
            return ""
        global_kinds = {"preference", "units", "style", "workflow"}
        prefs: list[str] = []
        same_thread: list[str] = []
        other_thread: list[str] = []
        for item in approved:
            line = f"- [{item.kind}] {item.text[:200]}"
            src_tid = getattr(item, "source_thread", None)
            if str(item.kind or "").lower() in global_kinds or not thread_id or not src_tid:
                prefs.append(line)
            elif src_tid == thread_id:
                same_thread.append(line)
            else:
                other_thread.append(line)
        lines: list[str] = []
        if prefs or same_thread:
            lines.append("Project memory (confirmed by the user):")
            lines.extend(prefs)
            lines.extend(same_thread)
        if other_thread:
            lines.append("Prior notes from other conversations (do NOT assume for a new from-scratch aircraft unless confirmed):")
            lines.extend(other_thread[:6])
        if rejected:
            lines.append("Previously rejected — do not propose these again:")
            for item in rejected:
                lines.append(f"- {item.text[:160]}")
        return "\n".join(lines)

    def _history(self, thread: Thread | str, limit: int = 40) -> list[dict[str, Any]]:
        """Compact replay of the thread: what was asked, answered and observed."""
        if isinstance(thread, str):
            loaded = self.store.get_thread(thread)
            thread = loaded or Thread(id=thread, project_id="")
        thread_id = thread.id
        system = SYSTEM
        if thread.project_id:
            skill_block = self._skills_block(thread)
            memory_block = self._memory_block(thread.project_id, thread.id)
            if skill_block:
                system = f"{system}\n\n{skill_block}"
            if memory_block:
                system = f"{system}\n\n{memory_block}"
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        events = (
            self.store.tail_events(thread_id, limit)
            if hasattr(self.store, "tail_events")
            else self.store.list_events(thread_id)[-limit:]
        )
        for event in events:
            payload = event.payload or {}
            if event.type == "user_message":
                messages.append({"role": "user", "content": str(payload.get("text", ""))})
            elif event.type == "assistant_message":
                messages.append({"role": "assistant", "content": str(payload.get("content", ""))})
            elif event.type == "plan":
                steps = "; ".join(str(step) for step in payload.get("steps") or [])
                messages.append({"role": "user", "content": f"Previous plan: {steps}"})
            elif event.type == "tool_result":
                outcome = payload.get("summary") or payload.get("error") or ""
                data = payload.get("data")
                detail = json.dumps(data, ensure_ascii=False)[:600] if data is not None else ""
                messages.append({"role": "user", "content": (
                    f"Tool {payload.get('tool')} result: {outcome} {detail}").strip()})
        return messages
