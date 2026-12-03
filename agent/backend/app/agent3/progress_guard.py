"""Stop an Agent from burning model turns after repeated no-progress tool batches."""
from __future__ import annotations

import ast
import json

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from .agent_context import append_runtime_context
from .malformed_calls import MALFORMED_TOOL_CALL


_BLOCKING_CODES = {"DUPLICATE_FAILURE", "DUPLICATE_CALL", "TOOL_BUDGET", "TASK_BUDGET",
                   "DUPLICATE_CANDIDATE", "NO_DESIGN_CHANGE", "INVALID_ARGUMENT", "INVALID_ACTION",
                   "CALCULATION_ERROR", "TASK_SCOPE_MISMATCH", MALFORMED_TOOL_CALL}
_BUILD_TOOLS = {"design_candidate_create", "design_component_edit", "vsp_python", "vsp_design"}
_GEOMETRY_SCOPE_ERRORS = {"CROSS_SECTION_NOT_FOUND", "GEOMETRY_NOT_FOUND"}
_ADVISORY_LIMIT = 2
_STOP_LIMIT = 4
_SOURCE_GUIDANCE = "Stop reading vspkit source code. Use the signatures in openvsp-native-modeling SKILL.md and build the model now."
_GEOMETRY_TOOLS = {"geometry_inspect", "design_candidate_inspect"}
_BUILD_FUNCTIONS = {"add_wing", "add_wing_panels", "add_fuselage", "add_prop", "add_pod",
                    "add_control_surface", "set_mass_props", "set_airfoil", "AddGeom",
                    "SetParmVal", "SetParmValUpdate"}
_SEMANTIC_FIELDS = ("dimensions", "drivers", "airfoils", "subsurfaces", "sets", "mass_properties")


def _recent_tool_calls(messages):
    """Pair completed tools with their originating call until this turn's boundary."""
    pending = {}
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, ToolMessage):
            pending[message.tool_call_id] = message
        elif isinstance(message, AIMessage):
            if not message.tool_calls:
                break
            for call in reversed(message.tool_calls):
                result = pending.pop(call["id"], None)
                if result is None:
                    return
                yield call, result


def _source_only(code):
    if not isinstance(code, str):
        return False
    try:
        tree = ast.parse(code)
    except (ValueError, SyntaxError, RecursionError):
        return False
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    names = {
        node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
        for node in calls if isinstance(node.func, (ast.Attribute, ast.Name))
    }
    full_help = any(
        isinstance(node.func, ast.Attribute) and node.func.attr == "help"
        and not node.args and not node.keywords
        for node in calls
    )
    native_catalogue = any(
        isinstance(node.func, ast.Name) and node.func.id in {"dir", "hasattr"}
        and node.args and isinstance(node.args[0], ast.Name)
        and node.args[0].id in {"vk", "vsp", "openvsp", "vspkit"}
        for node in calls
    )
    return ("getsource" in names or full_help or native_catalogue) and not names & _BUILD_FUNCTIONS


def repeated_source_reads(messages) -> int:
    count = 0
    for call, _ in _recent_tool_calls(messages):
        if call["name"] != "vsp_python" or not _source_only(call["args"].get("code")):
            break
        count += 1
        if count == 3:
            break
    return count


def repeated_geometry_reads(messages) -> tuple[int, set[str], str | None]:
    count = 0
    target = None
    scope = None
    fields: set[str] = set()
    for call, result in _recent_tool_calls(messages):
        artifact = result.artifact if isinstance(result.artifact, dict) else {}
        args = call["args"]
        name = artifact.get("tool") or result.name
        if name not in _GEOMETRY_TOOLS and not (
            call["name"] == "vsp_inspect" and args.get("action") in {"geometry", "candidate"}
        ):
            break
        if not args.get("geometry_id") or result.status == "error":
            break
        try:
            content = json.loads(result.content) if isinstance(result.content, str) else {}
        except ValueError:
            content = {}
        content = content if isinstance(content, dict) else {}
        if artifact.get("ok", content.get("ok")) is not True:
            break
        data = artifact.get("data") or content.get("data") or {}
        data = data if isinstance(data, dict) else {}
        current = (data.get("candidate_ref") or args.get("candidate_ref") or
                   data.get("model_ref") or args.get("model_ref"), args["geometry_id"])
        if target is not None and current != target:
            break
        target = current
        if scope is None:
            scope = "candidate" if name == "design_candidate_inspect" or args.get("action") == "candidate" else "live"
        semantic = data.get("semantic_summary")
        if isinstance(semantic, dict):
            fields.update(key for key in _SEMANTIC_FIELDS if key in semantic)
        count += 1
        if count == 5:
            break
    return count, fields, scope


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
    reasons = [_SOURCE_GUIDANCE] if repeated_source_reads(messages) >= 3 else []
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
            deterministic_preflight = (
                data.get("effect_state") == "no_change"
                and data.get("retryable") is not True
                and data.get("stage") in {"preflight", "sandbox_init", "compute_geometry"}
            )
            no_progress = (
                code in _BLOCKING_CODES
                or deterministic_preflight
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



def deterministic_preflight_failures(messages) -> list[str]:
    """Return consecutive verified no-effect preflight failures, newest first."""
    reasons = []
    for _, result in _recent_tool_calls(messages):
        artifact = result.artifact if isinstance(result.artifact, dict) else {}
        data = artifact.get("data") if isinstance(artifact.get("data"), dict) else {}
        if not data:
            try:
                content = json.loads(result.content) if isinstance(result.content, str) else {}
            except ValueError:
                content = {}
            data = content.get("data") if isinstance(content, dict) and isinstance(content.get("data"), dict) else content
        if not isinstance(data, dict) or data.get("effect_state") != "no_change" or data.get("retryable") is True:
            break
        if data.get("stage") not in {"preflight", "sandbox_init", "compute_geometry"}:
            break
        reasons.append(str(data.get("next_action") or data.get("previous_error") or data.get("code") or "")[:240])
        if len(reasons) == 4:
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

    def _stop(self, english_text, chinese_text, detail):
        task = self.owner.tasks.current(self.owner._thread_id)
        if task and task["status"] == "active":
            self.owner.tasks.update(task["id"], status="blocked", checkpoint={**(task.get("checkpoint") or {}),
                "no_progress": detail})
            self.owner.publish_task()
        self.owner._stopped_without_progress = True
        english = not any('\u3400' <= char <= '\u9fff' for char in getattr(self.owner, "_request_text", ""))
        return AIMessage(content=(english_text if english else chinese_text) + detail, response_metadata={
            "webvsp_runtime_notice": {"reason": "repeated_no_progress"},
        })

    def wrap_model_call(self, request, handler):
        messages = request.messages
        source_reads = repeated_source_reads(messages)
        geometry_reads, fields, scope = repeated_geometry_reads(messages)
        empty_reads = empty_catalogue_reads(messages)
        field_list = ", ".join(sorted(fields))
        if source_reads >= 3:
            return self._stop(
                "I stopped after three source-only Python calls. Next step: ",
                "连续三次 Python 调用只读取了源码，已停止。下一步：", _SOURCE_GUIDANCE,
            )
        if geometry_reads >= 5:
            return self._stop(
                "I stopped after five successful reads of the same geometry. Semantic fields obtained: ",
                "同一部件已读回五次，本轮已停止。已取得的语义字段：",
                field_list or "none / 无",
            )
        if empty_reads >= 6:
            return self._stop(
                "I stopped after six catalogue queries returned no fields. Next step: ",
                "连续六次参数查询没有返回字段，本轮已停止。下一步：",
                "Use section_semantics or exact parameter_names.",
            )
        reasons = stalled_observations(messages)
        if len(reasons) >= _STOP_LIMIT:
            return self._stop(
                "I stopped after repeated attempts produced no new evidence. Latest blocker: ",
                "连续尝试没有取得新证据，本轮已停止。最近阻塞：", reasons[0],
            )
        deterministic = deterministic_preflight_failures(messages)
        guidance = []
        if len(deterministic) >= 2:
            guidance.append(
                "Two consecutive deterministic preflight failures are cached for this frozen snapshot. "
                "Do not request a larger analysis/solver budget; apply this repair first: "
                + (deterministic[0] or "correct the named invalid input.")
            )
        if source_reads >= 2:
            guidance.append(_SOURCE_GUIDANCE)
        if geometry_reads >= 3:
            if field_list:
                guidance.append(f"You already have semantic_summary for this geometry ({field_list}).")
            guidance.append("Stop inspecting this geometry. Use vsp_base, vsp_design or workspace(save_candidate) as the task requires.")
        elif field_list:
            guidance.append(f"The geometry read includes {field_list}. Inspect only a requested field absent from semantic_summary.")
            if scope == "live":
                guidance.append("For a requested edit, freeze the base now and batch only the required changes.")
            else:
                guidance.append("If the values match the requested deliverable, call workspace(save_candidate) now without another read.")
        elif empty_reads >= 3 or repeated_catalogue_reads(messages) >= 3:
            guidance.append("Stop catalogue-only reads. Use the sections/section_semantics and existing evidence. "
                            "Proceed with the required edit, save or comparison.")
        if len(reasons) >= _ADVISORY_LIMIT:
            guidance.append("Repeated invalid work produced no evidence. Use a different repair grounded in the receipt "
                            "or report the blocker with existing evidence.")
        if guidance:
            request = append_runtime_context(request, "<progress_guidance>\n" + "\n".join(guidance) + "\n</progress_guidance>")
        return handler(request)
