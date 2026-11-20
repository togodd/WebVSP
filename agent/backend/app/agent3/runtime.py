"""The agent runtime: one turn becomes a stream of events.

The model is asked for one structured action at a time (answer, tool, plan). A tool
with a write/execute effect stops at an approval event; the approval stores the
conversation state so resuming continues where it stopped. Without a model the
runtime falls back to a rule planner, so the workbench still works offline.
"""
from __future__ import annotations

import json
import threading
from typing import Any

from app.agent3.models import Approval, Event, Run, Thread, ToolCall
from app.models.client import Cancelled
from app.agent3.tools import Registry, approval_for

MAX_STEPS = 6

SYSTEM = """You are the WebVSP engineering agent.
Answer questions about the current model with tools; never invent a value.
Reply with ONE JSON object:
{"action":"answer","content":"..."} |
{"action":"plan","steps":["..."]} |
{"action":"tool","tool":"<name>","args":{...},"reason":"..."}
Rules:
- Use model.inspect/model.read_params before claiming any model value.
- Use kb.search only for documentation; cite the returned source path.
- Never claim a write happened unless a tool result says so.
- If a request is ambiguous, ask one short question with action=answer.
- When an enabled skill has a script that answers the question, call skill.run with
  {"skill": "<name>", "script": "<file.py>", "args": {...}} instead of estimating.
- "verified" is a claim backed by verifier.run, never by your own reading of numbers.
  If a check is fail or inconclusive, say so; call report.build only to package what
  exists, never to fill gaps.
"""


class Runtime:
    def __init__(self, state: Any, store: Any):
        self.state = state
        self.store = store
        self.registry = Registry()

    def current_tool_timeout(self) -> float | None:
        return getattr(self, "_tool_timeout", None)

    def current_cancel(self):
        """The token for the run this worker is executing, if any."""
        return getattr(self, "_active_token", None)

    def _cancel_token(self, run_id: str):
        """One event per run; the stop endpoint sets it and the next chunk aborts."""
        tokens = getattr(self.state, "a3cancel", None)
        if tokens is None:
            tokens = {}
            self.state.a3cancel = tokens
        return tokens.setdefault(run_id, threading.Event())

    # ------------------------------------------------------------- execution

    def resume_run(self, thread_id: str, run_id: str) -> None:
        """Execute a queued run using the user message already in the event log."""
        thread = self.store.get_thread(thread_id)
        run = self.store.get_run(run_id)
        if thread is None or run is None:
            return
        self.store.set_thread_status(thread.id, "running")
        self._project_id = thread.project_id
        transcript = self._history(thread)
        self._loop(thread, run, transcript)

    def run_turn(self, thread: Thread, run: Run, text: str) -> None:
        # Rebuild the conversation from durable events so a follow-up ("刚才那一个")
        # still refers to the same model, revision and evidence.
        transcript = self._history(thread)
        self.store.append_event(thread.id, "user_message", {"text": text}, run.id)
        self.store.set_thread_status(thread.id, "running")
        transcript.append({"role": "user", "content": text})
        try:
            self._loop(thread, run, transcript)
        except Exception as error:  # noqa: BLE001 - a failed run is an event, not a crash
            self.store.append_event(thread.id, "error", {"message": str(error)[:800]}, run.id)
            self.store.finish_run(run.id, "failed", str(error)[:800])
            self.store.set_thread_status(thread.id, "failed")

    def resume(self, approval: Approval, approved: bool) -> bool:
        """Continue a paused run. Returns False when this approval was already used."""
        thread = self.store.get_thread(approval.thread_id)
        if thread is None:
            return False
        claimed = self.store.claim_approval(approval.id, approved)
        if claimed is None:
            return False
        self.store.append_event(thread.id, "approval_decided",
                                {"approval_id": approval.id, "approved": approved}, approval.run_id)
        transcript = self._history(thread)
        if not approved:
            transcript.append({"role": "user", "content": f"用户拒绝了工具 {approval.call.name}。换一种不需要该操作的方式继续。"})
            self.store.set_thread_status(thread.id, "running")
            self._loop(thread, Run(id=approval.run_id, thread_id=thread.id), transcript)
            return True
        call = approval.call
        result = self.registry.execute(call, thread.id)
        self._emit_result(thread, approval.run_id, call, result)
        transcript.append({"role": "user", "content": f"工具 {call.name} 结果: {json.dumps(result.data, ensure_ascii=False)[:2000] if result.ok else result.error}"})
        self.store.set_thread_status(thread.id, "running")
        self._loop(thread, Run(id=approval.run_id, thread_id=thread.id), transcript)
        return True

    def _loop(self, thread: Thread, run: Run, transcript: list[dict[str, Any]]) -> None:
        token = self._cancel_token(run.id)
        self._active_token = token
        for step in range(MAX_STEPS):
            if token.is_set():
                self._finish_cancelled(thread, run)
                return
            self._last_error = None
            # Attribute usage to the thread's project so costs are not anonymous.
            setter = getattr(self.state, "set_model_project", None)
            if setter is not None:
                setter(getattr(self, "_project_id", None))
            try:
                action = self._next_action(transcript, token)
            except Cancelled:
                self._finish_cancelled(thread, run)
                return
            if getattr(self, "_last_error", None):
                self.store.append_event(thread.id, "error", {
                    "message": f"模型调用失败，已回退到规则模式：{self._last_error}",
                }, run.id)
            if action["action"] == "answer":
                self.store.append_event(thread.id, "assistant_message",
                                        {"content": action.get("content", "")}, run.id)
                self.store.finish_run(run.id, "done")
                self.store.set_thread_status(thread.id, "idle")
                return
            if action["action"] == "plan":
                self.store.append_event(thread.id, "plan",
                                        {"steps": action.get("steps", [])}, run.id)
                transcript.append({"role": "user", "content": "计划已记录，继续。"})
                continue
            if token.is_set():
                self._finish_cancelled(thread, run)
                return
            if action["action"] == "tool":
                call = ToolCall(name=str(action.get("tool")), arguments=dict(action.get("args") or {}))
                spec = self.registry.get(call.name)
                self.store.append_event(thread.id, "tool_call", {
                    "call_id": call.id, "tool": call.name, "args": call.arguments,
                    "reason": action.get("reason", ""),
                    "effect": spec.effect if spec else "unknown",
                }, run.id)
                if spec is None or self.registry.needs_approval(spec):
                    approval = approval_for(run.id, thread.id, call,
                                            f"{call.name} 需要确认" if spec else "未知工具")
                    self.store.save_approval(approval)
                    self.store.append_event(thread.id, "approval_requested", {
                        "approval_id": approval.id, "call_id": call.id,
                        "tool": call.name, "args": action.get("args") or {},
                    }, run.id)
                    self.store.set_thread_status(thread.id, "waiting_approval")
                    return
                self._tool_timeout = spec.timeout_s
                try:
                    result = self.registry.execute(call, thread.id)
                finally:
                    self._tool_timeout = None
                self._emit_result(thread, run.id, call, result)
                transcript.append({"role": "user", "content": (
                    f"工具 {call.name} 结果: {json.dumps(result.data, ensure_ascii=False)[:2000]}"
                    if result.ok else f"工具 {call.name} 失败: {result.error}. 不要假设它成功了。")})
                continue
            self.store.append_event(thread.id, "error", {"message": "模型返回了未知动作"}, run.id)
            self.store.finish_run(run.id, "failed")
            self.store.set_thread_status(thread.id, "failed")
            return
        self.store.append_event(thread.id, "assistant_message",
                                {"content": "这一步的预算用完了。要继续吗？"}, run.id)
        self.store.finish_run(run.id, "done")
        self.store.set_thread_status(thread.id, "idle")

    def _skills_block(self, thread: Thread) -> str:
        """Enabled skills as progressive disclosure: names and descriptions first.

        A small skill's body is included so it is actually followed; large ones stay
        on demand through skill.load rather than flooding the context.
        """
        from app.agent3 import skills as skills_module

        try:
            items = [item for item in skills_module.list_skills(self.store, thread.project_id)
                     if item.get("enabled")]
        except Exception:  # noqa: BLE001 - skills are optional
            return ""
        if not items:
            return ""
        lines = ["Enabled skills (methods, not permissions):"]
        budget = 8000
        for item in items[:8]:
            scripts = item.get("scripts") or []
            lines.append(f"- {item['name']}: {item.get('description', '')[:300]}"
                         + (f" [scripts: {', '.join(scripts)}]" if scripts else ""))
            try:
                loaded = skills_module.load(self.store, thread.project_id, item["name"])
            except Exception:  # noqa: BLE001
                loaded = None
            body = (loaded or {}).get("body", "")
            if body and len(body) <= budget:
                lines.append(f"  procedure:\n{body}")
                budget -= len(body)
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
        skill_block = self._skills_block(thread) if thread.project_id else ""
        memory_block = self._memory_block(thread.project_id) if thread.project_id else ""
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

    # ---------------------------------------------------------------- model

    def _finish_cancelled(self, thread: Thread, run: Run) -> None:
        # Stop the jobs this run started so they do not keep burning compute.
        cancelled_tasks = []
        for event in self.store.list_events(thread.id):
            if event.run_id != run.id or event.type != "tool_result":
                continue
            task_id = (event.payload or {}).get("data", {}) if isinstance(event.payload, dict) else {}
            if isinstance(task_id, dict) and task_id.get("task_id"):
                try:
                    if self.state.runner.cancel(task_id["task_id"]) is not None:
                        cancelled_tasks.append(task_id["task_id"])
                except Exception:  # noqa: BLE001 - best effort
                    pass
        payload = {"status": "cancelled"}
        if cancelled_tasks:
            payload["cancelled_tasks"] = cancelled_tasks
        self.store.append_event(thread.id, "run_state", payload, run.id)
        self.store.finish_run(run.id, "cancelled", "用户停止")
        self.store.set_thread_status(thread.id, "paused")

    def _next_action(self, transcript: list[dict[str, Any]],
                     token: threading.Event | None = None) -> dict[str, Any]:
        llm = getattr(self.state, "llm", None)
        if llm is not None and getattr(llm.config, "configured", False):
            try:
                return self._llm_action(llm, transcript, token)
            except Cancelled:
                # A stop is not a model failure: never fall back to the rules here.
                raise
            except Exception as error:  # noqa: BLE001 - fall back to rules
                self._last_error = str(error)[:300]
        last = transcript[-1]["content"] if transcript else ""
        return self._rule_action(str(last))

    def _llm_action(self, llm: Any, transcript: list[dict[str, Any]],
                    token: threading.Event | None = None) -> dict[str, Any]:
        reply = llm.json_object(transcript, max_tokens=1200, cancel=token)
        if not isinstance(reply, dict):
            raise ValueError("model did not return an object")
        action = str(reply.get("action") or "").strip()
        if action not in ("answer", "plan", "tool"):
            raise ValueError(f"unknown action {action}")
        if action == "tool":
            self.registry.get(str(reply.get("tool")))  # validate name only; unknown -> approval/deny path
        return reply

    def _rule_action(self, text: str) -> dict[str, Any]:
        lowered = text.lower()
        if any(word in text for word in ("候选", "候选列表", "比较候选")):
            return {"action": "tool", "tool": "candidate.list", "args": {},
                    "reason": "查看候选及其状态"}
        if any(word in text for word in ("设计一架", "估算尺寸", "初步尺寸", "尺寸估算")):
            return {"action": "tool", "tool": "sizing.estimate", "args": {},
                    "reason": "按已确认需求做概念尺寸估算"}
        if any(word in text for word in ("构建几何", "生成几何", "建几何")):
            return {"action": "tool", "tool": "geometry.build", "args": {},
                    "reason": "提交几何构建作业"}
        if any(word in text for word in ("性能", "续航", "航程")):
            return {"action": "answer", "content": (
                "性能评估需要一个已完成的扫描作业编号；请先跑一次气动扫描，再把 task_id 给我。")}
        if any(word in text for word in ("翼展", "展长", "面积", "参数")):
            return {"action": "tool", "tool": "model.inspect", "args": {},
                    "reason": "先读取当前模型和参数"}
        if any(word in text for word in ("气动", "vspaero", "扫描", "升阻")):
            return {"action": "tool", "tool": "analysis.submit", "args": {"alpha_start": -2, "alpha_end": 10, "alpha_npts": 7},
                    "reason": "运行气动扫描"}
        if any(word in text for word in ("手册", "文档", "资料", "参考")):
            return {"action": "tool", "tool": "kb.search", "args": {"query": text[:60]},
                    "reason": "检索本地资料"}
        if any(word in text for word in ("记忆", "偏好")):
            return {"action": "tool", "tool": "memory.propose", "args": {"text": text[:200]},
                    "reason": "记录用户偏好"}
        if any(word in text for word in ("skill", "技能")):
            return {"action": "tool", "tool": "skill.list", "args": {}, "reason": "查看可用 Skills"}
        if any(word in text for word in ("退出", "结束")):
            return {"action": "answer", "content": "好的。"}
        return {"action": "answer", "content": (
            "当前没有连接模型，我只能用固定工具回应。可以试：查看翼展、跑一次气动扫描、"
            "检索资料、记录偏好。")}
