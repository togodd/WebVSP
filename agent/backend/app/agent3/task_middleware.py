"""Project persistence around LangChain's agent loop, not a second planner.

LangChain owns the plan tool, turns and human interrupts. This middleware attaches
project receipts and a shared task budget to actual model/tool execution.
"""
from __future__ import annotations

import json
import time
from typing import Any
from uuid import uuid4

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage

from app.agent3.task_state import EngineeringTaskStore, UsageLimitError


class TaskBudgetExceeded(RuntimeError):
    pass


class WaitingForBrowser(RuntimeError):
    pass


# First use of a design/analysis tool in a thread must load the matching method.
# This is a precondition, not a permission grant: the tools remain available.
_REQUIRED_SKILLS = {
    "design_candidate_create": "vsp-parameters",
    "design_component_edit": "vsp-parameters",
    "design_candidate_analyze": "vspaero-result-audit",
    "analysis_submit": "vspaero-result-audit",
}

# Until the matching method is loaded, omit the high-impact action from the
# model's tool list. The skill catalogue and prompt tell it how to reveal them;
# the wrap_tool_call gate still protects a direct/replayed call.
_PHASE_TOOLS = {
    "design_candidate_create": "vsp-parameters",
    "design_component_edit": "vsp-parameters",
    "design_candidate_apply": "vsp-parameters",
    "design_candidate_analyze": "vspaero-result-audit",
    "analysis_submit": "vspaero-result-audit",
}


class EngineeringContextMiddleware(AgentMiddleware):
    def __init__(self, owner: Any):
        self.owner = owner
        self.tasks = EngineeringTaskStore(owner.store)

    @staticmethod
    def _unique_tool_call_ids(request, response):
        """Keep provider-reused IDs from colliding with an earlier turn's ToolMessage.

        OpenAI-compatible providers may reuse a call ID across turns. LangGraph then
        sees two observations with the same identity and can replay a stale result.
        Preserve every novel ID; rewrite only a collision before ToolNode runs.
        """
        if request is None or response is None or not hasattr(response, "result"):
            return
        existing = {message.tool_call_id for message in (getattr(request, "messages", None) or [])
                    if isinstance(message, ToolMessage)}
        for message in response.result or []:
            if not isinstance(message, AIMessage):
                continue
            for call in getattr(message, "tool_calls", None) or []:
                call_id = call.get("id") if isinstance(call, dict) else getattr(call, "id", None)
                if not call_id or call_id in existing:
                    call_id = f"call_{uuid4().hex[:24]}"
                    if isinstance(call, dict):
                        call["id"] = call_id
                    else:
                        call.id = call_id
                existing.add(call_id)

    def _phase_request(self, request):
        if not getattr(self.owner, "_browser_binding", False):
            return request
        state = getattr(request, "state", None)
        loaded = self._successful_skills(state)
        blocked = {name for name, skill in _PHASE_TOOLS.items() if skill not in loaded}
        tools = getattr(request, "tools", None)
        if not blocked or not tools:
            return request
        kept = [tool for tool in tools if getattr(tool, "name", None) not in blocked]
        if len(kept) == len(tools):
            return request
        return request.override(tools=kept)

    def wrap_model_call(self, request, handler):
        request = self._phase_request(request)
        started = time.perf_counter()
        def record(response=None, error=None):
            database = getattr(getattr(self.owner, "state", None), "database", None)
            if database is None:
                return
            result = getattr(response, "result", None) or []
            usage = getattr(result[-1], "usage_metadata", None) if result else None
            usage = usage or {}
            database.save_model_call(self.owner._project_id, {"kind":"agent", "model":getattr(request.model, "model_name", "override"),
                "prompt_tokens":usage.get("input_tokens"), "completion_tokens":usage.get("output_tokens"),
                "latency_ms":round((time.perf_counter()-started)*1000,1), "ok":error is None, "error":str(error)[:300] if error else None})
        task = self.tasks.current(self.owner._thread_id)
        if task and task["status"] == "waiting_browser":
            raise WaitingForBrowser("Browser connection required. Completed evidence and the native checkpoint are preserved.")
        if task and task["status"] == "active":
            try:
                reservation = self.tasks.reserve_usage(task["id"], "model")
            except UsageLimitError as error:
                raise TaskBudgetExceeded("Task model budget exhausted; checkpoint saved. Adjust the task budget to continue.") from error
            try:
                result = handler(request)
            except BaseException as error:
                self.tasks.finalize_usage(task["id"], "model", reservation["call_key"], "unknown")
                record(error=error)
                raise
            self.tasks.finalize_usage(task["id"], "model", reservation["call_key"], "succeeded")
            self._unique_tool_call_ids(request, result)
            record(result)
            return result
        try:
            result = handler(request)
        except BaseException as error:
            record(error=error)
            raise
        self._unique_tool_call_ids(request, result)
        record(result)
        return result

    @staticmethod
    def _loaded_skill_names(state: Any) -> set[str]:
        messages = state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)
        loaded: set[str] = set()
        for message in messages or []:
            if not isinstance(message, ToolMessage) or message.name != "skill_load" or getattr(message, "status", None) == "error":
                continue
            candidates: list[Any] = []
            artifact = getattr(message, "artifact", None)
            if isinstance(artifact, dict) and artifact.get("ok") is False:
                continue
            if isinstance(artifact, dict):
                candidates.append(artifact.get("data"))
            try:
                content = json.loads(message.content) if isinstance(message.content, str) else None
            except (TypeError, ValueError):
                content = None
            if isinstance(content, dict) and content.get("ok") is not False:
                candidates.append(content.get("data"))
            for data in candidates:
                name = data.get("name") if isinstance(data, dict) else None
                if isinstance(name, str) and name:
                    loaded.add(name)
        return loaded

    def _successful_skills(self, state: Any) -> set[str]:
        # Summarization can remove ToolMessages. A completed method load is a
        # durable thread fact, not a permission, and must survive compaction/resume.
        loaded = getattr(self.owner, '_successful_skill_names', None)
        if loaded is None:
            loaded=set()
            store=getattr(self.owner,'store',None)
            thread=getattr(self.owner,'_thread_id',None)
            if store is not None and thread:
                loaded.update(store.successful_skill_names(thread))
            self.owner._successful_skill_names=loaded
        loaded.update(self._loaded_skill_names(state))
        return loaded

    def wrap_tool_call(self, request, handler):
        name = request.tool_call["name"]
        required = _REQUIRED_SKILLS.get(name)
        if required and required not in self._successful_skills(getattr(request, "state", None)):
            return ToolMessage(
                content=json.dumps({"ok": False, "code": "SKILL_REQUIRED", "skill": required,
                                    "message": f"Load the {required} skill with skill_load before the first {name}; "
                                               "then retry the same engineering action. This is a method precondition, not a permission."}),
                tool_call_id=request.tool_call["id"], name=name, status="error",
                artifact={"ok": False, "code": "SKILL_REQUIRED", "skill": required})
        task = self.tasks.current(self.owner._thread_id)
        if name not in {"analysis_submit", "design_candidate_analyze"}:
            return handler(request)
        if task is None:
            task = self.tasks.ensure_task(self.owner._thread_id, self.owner._project_id, self.owner._request_text)
        # A completed task must not block a later independent user query in the
        # same conversation. Old pending tools still keep the original run ID.
        if task["status"] in {"completed", "stopped"} and task["id"] == getattr(self.owner, "_previous_terminal_task_id", None):
            task = self.tasks.ensure_task(self.owner._thread_id, self.owner._project_id, self.owner._request_text)
        if task["status"] != "active":
            return ToolMessage(content=json.dumps({"ok": False, "code": "TASK_NOT_ACTIVE",
                "task_status": task["status"],
                "message": "Analysis requires an active task. Resolve the pending question, reconnect the browser, or explicitly resume the task before submitting work."}),
                tool_call_id=request.tool_call["id"], name=name, status="error", artifact={"ok": False})
        args = request.tool_call.get("args") or {}
        # A delivery replay and a new request are different: only the same run +
        # model tool-call ID can replay a submission receipt. The tools themselves
        # check snapshot/configuration and job state for new requests.
        call_key = f"{self.owner._run_id}:{request.tool_call['id']}"
        receipt = self.tasks.find_receipt(task["id"], name, args, call_key)
        if receipt:
            content = receipt["result_summary"]
            try:
                saved = json.loads(content)
            except (ValueError, TypeError):
                saved = None
            # Receipts from the first implementation contained only model text.
            # New receipts also retain artifact handles that may be omitted from
            # the model's bounded content preview.
            if isinstance(saved, dict) and saved.get("receipt_format") == "tool_message_v1":
                return ToolMessage(content=saved["content"], artifact=saved.get("artifact"),
                                   status=saved.get("status", "success"),
                                   tool_call_id=request.tool_call["id"], name=name)
            data = saved.get("data") if isinstance(saved, dict) else None
            return ToolMessage(content=content, artifact={"ok": True, "tool": name, "data": data},
                               tool_call_id=request.tool_call["id"], name=name)
        try:
            reservation = self.tasks.reserve_usage(task["id"], "analysis", call_key=call_key)
        except UsageLimitError:
            return ToolMessage(content=json.dumps({"ok":False,"code":"TASK_BUDGET",
                "message":"Task analysis budget exhausted. Summarize completed evidence; use task_budget only with user approval to increase it."}),
                tool_call_id=request.tool_call["id"], name=name, status="error", artifact={"ok": False})
        if not reservation["acquired"]:
            return ToolMessage(content=json.dumps({"ok":False,"code":"OUTCOME_UNKNOWN",
                "message":"This call was already reserved. Read existing run receipts before resubmitting."}),
                tool_call_id=request.tool_call["id"], name=name, status="error", artifact={"ok": False})
        try:
            result = handler(request)
        except BaseException:
            self.tasks.finalize_usage(task["id"], "analysis", reservation["call_key"], "unknown")
            raise
        artifact = getattr(result, "artifact", None)
        ok = artifact.get("ok") is True if isinstance(artifact, dict) else getattr(result, "status", "success") != "error"
        data = artifact.get("data") if isinstance(artifact, dict) else None
        if ok and isinstance(data, dict) and data.get("reused") is True:
            self.tasks.release_usage(task["id"], "analysis", reservation["call_key"])
        else:
            self.tasks.finalize_usage(task["id"], "analysis", reservation["call_key"], "succeeded" if ok else "failed")
        if ok:
            saved = json.dumps({"receipt_format": "tool_message_v1", "content": result.content,
                                "artifact": artifact, "status": getattr(result, "status", "success")},
                               ensure_ascii=False)
            self.tasks.record_receipt(task["id"], name, args, saved, self.owner._run_id, call_key)
            if isinstance(data, dict) and data.get("run_id"):
                current = self.tasks.get(task["id"])
                evidence = list(dict.fromkeys([*current["evidence_refs"], data["run_id"]]))
                self.tasks.update(task["id"], evidence_refs=evidence)
        self.owner.publish_task()
        return result
