"""Resume and record LangGraph approval and user-question interrupts."""
from __future__ import annotations

import json
from typing import Any

from langgraph.types import Command

from app.agent3.model_tools import ACTIONS, resolve_call
from app.agent3.models import Run, ToolCall
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs


class RunInterrupts:
    def _resolve_pending_on_resume(self, agent: Any, thread: Any, run: Any, text: str) -> Any:
        """Resume native interrupts with their decisions, not a new orphan turn."""
        snapshot = agent.get_state({"configurable":{"thread_id":thread.id}})
        interrupts = [item for task in snapshot.tasks for item in getattr(task, "interrupts", ())]
        if not interrupts:
            return {"messages": [self.user_message(thread, run, text)]}
        decisions = {}
        for item in interrupts:
            if isinstance(item.value, dict) and item.value.get("name") == "ask_user":
                decisions[item.id] = {"type":"respond", "message":json.dumps({"selected":[],"custom":"先前提问已停止，请按新指令继续：" + text}, ensure_ascii=False)}
            else:
                decisions[item.id] = {"type":"reject","message":"The earlier call was stopped. Do not execute it. Inspect receipts and follow the current instruction: " + text}
        return Command(resume=decisions)

    def record_question(self, thread: Any, run: Any, interrupt_id: str | None, args: dict) -> None:
        if getattr(self, "_terminal_task", False):
            return
        parsed = QuestionArgs.model_validate(args).model_dump(mode="json")
        task = self.tasks.ensure_task(thread.id, thread.project_id, getattr(self, "_request_text", thread.title))
        if task["status"] != "waiting_question":
            task = self.tasks.update(task["id"], status="waiting_question")
        question = self.tasks.create_question(thread.id, run.id, interrupt_id or "batched", parsed)
        self.store.append_event(thread.id, "question_requested", {**question, "question_id": question["id"]}, run.id)
        self.store.mark_execution_phase(thread.id, run.id, "waiting_question")
        self.publish_task()

    def resume_question(self, question_id: str) -> None:
        self.tasks = EngineeringTaskStore(self.store)
        question = self.tasks.get_question(question_id)
        if question is None:
            return
        with self._run_lifetime(question["run_id"]):
            self._resume_question(question)

    def _resume_question(self, question: dict) -> None:
        token = self._cancel_token(question["run_id"])
        if token.is_set() or not self.store.can_dispatch(question["thread_id"], question["run_id"]):
            return
        questions = self.tasks.claim_answers(question["run_id"])
        if not questions:
            return
        question = questions[0]
        thread = self.store.get_thread(question["thread_id"])
        run = self.store.get_run(question["run_id"])
        if not thread or not run:
            return
        self._thread_id, self._run_id, self._active_run = thread.id, run.id, run
        self._project_id = thread.project_id
        self._request_text = self.store.run_user_message(thread.id, run.id) or thread.title
        self._active_token = token
        if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
            return
        self.bind_browser(thread, run.id)
        if not self.store.mark_execution_phase(thread.id, run.id, "running", renew=True):
            return
        self.tasks.update(question["task_id"], status="active")
        self.store.append_event(thread.id, "run_state", {"status":"resumed"}, run.id)
        try:
            agent, _ = self._agent(thread, thread.project_id, token)
            decisions = {item["interrupt_id"]: {"type":"respond", "message":json.dumps(item["answer"], ensure_ascii=False)} for item in questions}
            self._stream_agent(agent, thread, run, Command(resume=decisions),
                               {"configurable":{"thread_id":thread.id}})
        except Exception as error:
            self._suspend_or_fail(thread, run, error)
            return
        self._finish_if_done(thread, run)

    def _approval_from_interrupt(self, thread: Any, run: Any, value: Any, interrupt_id: str | None = None) -> None:
        """Turn a HITL interrupt into our approval row so the UI can decide it."""
        from app.agent3.tools import approval_for

        tool, args = "tool", {}
        requests = value.get("action_requests") if isinstance(value, dict) else None
        if isinstance(value, dict) and value.get("type") == "tool_approval":
            requests = [{"name": value["name"], "args": value.get("args") or {}}]
        if requests:
            first = requests[0] or {}
            raw_tool = str(first.get("name") or first.get("action") or "tool")
            tool = getattr(self, "_display_names", {}).get(raw_tool, raw_tool)
            args = first.get("args") or {}
        if tool in ACTIONS:
            resolved = resolve_call(self.registry, ToolCall(name=tool,arguments=args))
            tool,args = resolved.name,resolved.arguments
        native_call_id = value.get("tool_call_id") if isinstance(value, dict) else None
        if isinstance(value, dict) and value.get("pinned_conflicts") and "pinned_conflicts" not in args:
            args = {**args, "pinned_conflicts": value["pinned_conflicts"]}
        reason = (
            str(value["reason"]).strip()
            if isinstance(value, dict) and isinstance(value.get("reason"), str) and value["reason"].strip()
            else f"{tool} 需要确认（LangChain 中断）"
        )
        call = ToolCall(id=native_call_id, name=tool, arguments=args) if isinstance(native_call_id, str) else ToolCall(name=tool, arguments=args)
        approval = approval_for(run.id, thread.id, call,
                                reason,
                                project_id=thread.project_id)
        approval.interrupt_id = interrupt_id
        self.store.publish_approval(approval)

    def resume(self, approval: Any, approved: bool, *, claimed: bool = False, reason: str | None = None) -> bool:
        with self._run_lifetime(approval.run_id):
            return self._resume_approval(approval, approved, claimed=claimed, reason=reason)

    def _resume_approval(self, approval: Any, approved: bool, *, claimed: bool, reason: str | None = None) -> bool:
        token = self._cancel_token(approval.run_id)
        if token.is_set() or not self.store.can_dispatch(approval.thread_id, approval.run_id):
            return False
        if not claimed:
            approval = self.store.claim_approval(approval.id, approved)
            if approval is None:
                return False
        thread = self.store.get_thread(approval.thread_id)
        if thread is None:
            return False
        event_payload: dict[str, Any] = {
            "approval_id": approval.id,
            "call_id": approval.call.id,
            "approved": approved,
        }
        if reason:
            event_payload["reason"] = reason
        self.store.append_event(thread.id, "approval_decided", event_payload, approval.run_id)
        self._active_token = token
        if token.is_set() or not self.store.can_dispatch(thread.id, approval.run_id):
            return False
        self._thread_id, self._run_id, self._active_run = thread.id, approval.run_id, Run(id=approval.run_id, thread_id=thread.id)
        self._project_id = thread.project_id
        self._request_text = self.store.run_user_message(thread.id, approval.run_id) or thread.title
        self.bind_browser(thread, approval.run_id)
        config = {"configurable": {"thread_id": thread.id}}
        run = Run(id=approval.run_id, thread_id=thread.id)
        decision: dict[str, Any] = {"type": "approve" if approved else "reject"}
        if not approved and reason:
            decision["message"] = reason
        if not self.store.mark_execution_phase(thread.id, run.id, "running", renew=True):
            return False
        try:
            agent, _ = self._agent(thread, thread.project_id, token)
            response = {approval.interrupt_id: decision} if approval.interrupt_id else {"decisions": [decision]}
            self._stream_agent(agent, thread, run, Command(resume=response), config)
        except Exception as error:
            self._suspend_or_fail(thread, run, error)
            return True
        self._finish_if_done(thread, run)
        return True
