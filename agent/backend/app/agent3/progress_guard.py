"""Stop an Agent from burning model turns after repeated no-progress tool batches."""
from __future__ import annotations

import json

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage


_BLOCKING_CODES = {"DUPLICATE_FAILURE", "DUPLICATE_CALL", "TOOL_BUDGET", "TASK_BUDGET",
                   "DUPLICATE_CANDIDATE", "NO_DESIGN_CHANGE", "INVALID_ARGUMENT", "INVALID_ACTION",
                   "CALCULATION_ERROR"}
_BUILD_TOOLS = {"design_candidate_create", "design_component_edit", "vsp_python", "vsp_design"}
_GEOMETRY_SCOPE_ERRORS = {"CROSS_SECTION_NOT_FOUND", "GEOMETRY_NOT_FOUND"}
_ADVISORY_LIMIT = 2
_STOP_LIMIT = 4


def stalled_observations(messages):
    """Return the recent consecutive tool batches that did not advance the objective."""
    batches: list[list[ToolMessage]] = []
    pending: list[ToolMessage] = []
    for message in reversed(messages):
        if isinstance(message, ToolMessage):
            pending.append(message)
        elif isinstance(message, AIMessage):
            if not pending and not getattr(message, "tool_calls", None):
                break  # A finished answer separates the current graph input from earlier batches.
            if pending:
                batches.append(pending)
                pending = []
        elif getattr(message, "type", None) == "human":
            break
    reasons = []
    for batch in batches:
        rejected = []
        for msg in batch:
            artifact = msg.artifact if isinstance(msg.artifact, dict) else {}
            try:
                content = json.loads(msg.content) if isinstance(msg.content, str) else {}
            except ValueError:
                content = {}
            if not isinstance(content, dict):
                content = {}
            data = artifact.get("data") or content.get("data") or {}
            data = data if isinstance(data, dict) else {}
            detail = data.get("error") or content.get("error")
            code = (data.get("code") or content.get("code")
                    or (detail.get("code") if isinstance(detail, dict) else None))
            tool = artifact.get("tool") or msg.name
            no_progress = (
                code in _BLOCKING_CODES
                or (tool == "geometry_inspect" and code in _GEOMETRY_SCOPE_ERRORS)
                or (tool in _BUILD_TOOLS and
                    (artifact.get("ok") is False or content.get("ok") is False or data.get("changed") is False))
            )
            if no_progress:
                rejected.append(str(content.get("summary") or data.get("previous_error") or code or tool)[:220])
        if not rejected or len(rejected) != len(batch):
            break
        reasons.extend(rejected)
        if len(reasons) >= _STOP_LIMIT:
            break
    return reasons



def repeated_catalogue_reads(messages) -> int:
    """Count trailing successful catalogue reads after a completed native analysis."""
    reads = 0
    for message in reversed(messages):
        if getattr(message, 'type', None) == 'human':
            break
        if not isinstance(message, ToolMessage):
            continue
        name = (getattr(message, 'artifact', None) or {}).get('tool') if isinstance(getattr(message, 'artifact', None), dict) else None
        name = name or message.name
        artifact = message.artifact if isinstance(message.artifact, dict) else {}
        ok = artifact.get('ok') is not False and getattr(message, 'status', None) != 'error'
        if name in {'design_candidate_inspect', 'model_inspect', 'geometry_inspect', 'vsp_inspect'}:
            if ok:
                reads += 1
            continue
        if name in {'vsp_analyze', 'vsp_trim', 'vsp_study', 'native_analysis'} and ok:
            return reads
    return 0


def empty_catalogue_reads(messages) -> int:
    """Count consecutive successful catalogue reads that returned no fields."""
    count = 0
    for message in reversed(messages):
        if getattr(message, 'type', None) == 'human':
            break
        if not isinstance(message, ToolMessage):
            continue
        artifact = message.artifact if isinstance(message.artifact, dict) else {}
        name = artifact.get('tool') or message.name
        if name not in {'geometry_inspect', 'vsp_inspect'}:
            continue
        data = artifact.get('data') or {}
        if artifact.get('ok') is False or not isinstance(data, dict):
            break
        if data.get('parameters_count') == 0:
            count += 1
        else:
            break
    return count

class ProgressGuard(AgentMiddleware):
    def __init__(self, owner):
        self.owner = owner

    def wrap_model_call(self, request, handler):
        empty_reads = empty_catalogue_reads(request.messages)
        if empty_reads >= 6:
            return AIMessage(content=(
                "I stopped after six consecutive catalogue queries returned no fields. "
                "Do not invent Active/Group parameter names; use the section semantics already returned "
                "and proceed with vsp_design or report the missing native field."
            ), response_metadata={'webvsp_runtime_notice': {'reason': 'empty_catalogue_loop'}})
        if empty_reads >= 3 or repeated_catalogue_reads(request.messages) >= 3:
            current = request.system_message
            blocks = list(current.content_blocks) if current is not None else []
            blocks.append({"type": "text", "text": (
                "\nStop catalogue-only reads. A query that returns parameters_count=0 means the name does not exist; "
                "never invent Active/Group parameter names. Use the sections/section_semantics already returned, "
                "proceed with vsp_design or the required save/compare action, and reuse existing evidence."
            )})
            message = current.model_copy(update={"content": blocks}) if current is not None else SystemMessage(content=blocks)
            return handler(request.override(system_message=message))
        reasons = stalled_observations(request.messages)
        if len(reasons) >= _STOP_LIMIT:
            task = self.owner.tasks.current(self.owner._thread_id)
            if task and task["status"] == "active":
                self.owner.tasks.update(task["id"], status="blocked", checkpoint={**(task.get("checkpoint") or {}),
                    "no_progress": reasons[0]})
                self.owner.publish_task()
            self.owner._stopped_without_progress = True
            english = not any('\u3400' <= char <= '\u9fff' for char in getattr(self.owner, "_request_text", ""))
            message = ("I stopped after repeated attempts produced no new evidence. No result was verified by those attempts. "
                       "Existing candidates and analysis records are unchanged. Latest blocker: " if english else
                       "连续尝试没有取得新证据，本轮已停止。已有候选和分析记录已保留；本轮未据此验证任何结论。最近阻塞：")
            return AIMessage(content=message + reasons[0], response_metadata={
                "webvsp_runtime_notice": {"reason": "repeated_no_progress"},
            })
        if len(reasons) >= _ADVISORY_LIMIT:
            current = request.system_message
            blocks = list(current.content_blocks) if current is not None else []
            guidance = ("\nRepeated identical or invalid work produced no evidence. Use a different, evidence-based repair "
                        "or report the blocker and existing evidence. Do not retry by changing labels or repeat the same inputs.")
            blocks.append({"type": "text", "text": guidance})
            message = current.model_copy(update={"content": blocks}) if current is not None else SystemMessage(content=blocks)
            return handler(request.override(system_message=message))
        return handler(request)
