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

from app.agent3.models import Run, Thread, ToolCall
from app.agent3.tools import Registry

SYSTEM = """You are the WebVSP engineering agent.
Answer with tools; never invent a model value.
"""


class Runtime:
    def __init__(self, state: Any, store: Any):
        self.state = state
        self.store = store
        self.registry = Registry()

    # ------------------------------------------------------------ cancellation

    def current_tool_timeout(self) -> float | None:
        return getattr(self, "_tool_timeout", None)

    def current_cancel(self):
        return getattr(self, "_active_token", None)

    def _cancel_token(self, run_id: str) -> threading.Event:
        tokens = getattr(self.state, "a3cancel", None)
        if tokens is None:
            tokens = {}
            self.state.a3cancel = tokens
        return tokens.setdefault(run_id, threading.Event())

    def _finish_cancelled(self, thread: Thread, run: Run) -> None:
        """Mark the run cancelled and stop the jobs it started."""
        cancelled_tasks = []
        for event in self.store.list_events(thread.id):
            if event.run_id != run.id or event.type != "tool_result":
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            data = payload.get("data")
            if isinstance(data, dict) and data.get("task_id"):
                try:
                    if self.state.runner.cancel(data["task_id"]) is not None:
                        cancelled_tasks.append(data["task_id"])
                except Exception:  # noqa: BLE001 - best effort
                    pass
        payload = {"status": "cancelled"}
        if cancelled_tasks:
            payload["cancelled_tasks"] = cancelled_tasks
        self.store.append_event(thread.id, "run_state", payload, run.id)
        self.store.finish_run(run.id, "cancelled", "用户停止")
        self.store.set_thread_status(thread.id, "paused")

    # -------------------------------------------------------------- context

    def _skills_block(self, thread: Thread) -> str:
        """Metadata-first skills: body/references load only through skill.load."""
        from app.agent3 import skills as skills_module

        try:
            items = [item for item in skills_module.list_skills(self.store, thread.project_id)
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
        lines = ["Available skills (metadata only; call skill.load before following instructions):"]
        for name, item in list(visible.items())[:12]:
            scripts = item.get("scripts") or []
            lines.append(f"- {name}@{item.get('version', 'local')} digest={item.get('digest')}: "
                         f"{item.get('description', '')[:300]}"
                         + (f" [scripts: {', '.join(scripts)}]" if scripts else ""))
        return "\n".join(lines)

    def _memory_block(self, project_id: str) -> str:
        """Approved memory feeds the model; rejected items are named so they are not re-suggested."""
        try:
            approved = self.store.list_memory(project_id, "approved")[:20]
            rejected = self.store.list_memory(project_id, "rejected")[:10]
        except Exception:  # noqa: BLE001 - memory is optional
            return ""
        if not approved and not rejected:
            return ""
        lines = ["Project memory (confirmed by the user):"]
        for item in approved:
            lines.append(f"- [{item.kind}] {item.text[:200]}")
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
            memory_block = self._memory_block(thread.project_id)
            if skill_block:
                system = f"{system}\n\n{skill_block}"
            if memory_block:
                system = f"{system}\n\n{memory_block}"
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for event in self.store.list_events(thread_id)[-limit:]:
            payload = event.payload or {}
            if event.type == "user_message":
                messages.append({"role": "user", "content": str(payload.get("text", ""))})
            elif event.type == "assistant_message":
                messages.append({"role": "assistant", "content": str(payload.get("content", ""))})
            elif event.type == "plan":
                steps = "; ".join(str(step) for step in payload.get("steps") or [])
                messages.append({"role": "user", "content": f"上一轮计划：{steps}"})
            elif event.type == "tool_result":
                outcome = payload.get("summary") or payload.get("error") or ""
                data = payload.get("data")
                detail = json.dumps(data, ensure_ascii=False)[:600] if data is not None else ""
                messages.append({"role": "user", "content": (
                    f"工具 {payload.get('tool')} 结果：{outcome} {detail}").strip()})
        return messages

    def _emit_result(self, thread: Thread, run_id: str, call: ToolCall, result: Any) -> None:
        self.store.append_event(thread.id, "tool_result", {
            "call_id": call.id, "tool": call.name, "ok": result.ok,
            "summary": result.summary, "data": result.data,
            "error": result.error, "duration_ms": result.duration_ms,
        }, run_id)

