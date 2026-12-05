"""Bridge typed tool registry calls to LangChain ToolNode."""
from __future__ import annotations
from typing import Any
from langchain_core.tools import StructuredTool
from app.agent3.models import ToolCall
from app.agent3.tools import exposed_name
from app.agent3.model_tools import resolve_call
from app.agent3.workspace_save_guard import SAVE_TOOL, WorkspaceSaveGuard
from app.agent3.run_audit import result_markers, tool_event


def _tool_from_spec(spec: Any, registry: Any, thread_id: str, lock: Any = None, active: Any = None,
                    save_guard: WorkspaceSaveGuard | None = None, image_block: Any = None, vision_enabled: bool | None = None,
                    permission: Any = None) -> StructuredTool:
    """Expose one registry tool to LangChain; the registry still enforces effects."""

    from app.agent3.tools import ToolError

    def dispatch(call: ToolCall) -> Any:
        if active is not None and not active():
            from app.compute.host import Cancelled
            raise Cancelled("Agent run no longer owns tool dispatch")
        if permission is not None and permission(call.name) == "deny":
            raise ToolError("该类操作已被项目权限策略禁止。", code="PERMISSION_DENIED")
        actual_spec = registry.get(call.name)
        if save_guard is not None and actual_spec.effect in {"write", "execute", "artifact", "network"}:
            blocked = save_guard.blocked_result(call.id)
            if blocked is not None:
                tool_event("dispatch_blocked", reason="workspace_save_unconfirmed")
                return blocked
        tool_event("registry_entered")
        result = registry.execute(call, thread_id)
        tool_event("registry_returned", ok=result.ok, **result_markers(result.data))
        if save_guard is not None and call.name == SAVE_TOOL and result.ok is False:
            save_guard.observe(result.data)
        return result

    def execute(call: ToolCall) -> Any:
        # Include artifact-producing tools: candidate creation can archive into
        # the workspace. Keep the evidence check under the same lock as dispatch.
        actual_spec = registry.get(call.name)
        if lock is not None and actual_spec.effect in {"write", "execute", "artifact", "network"}:
            with lock:
                return dispatch(call)
        return dispatch(call)

    if vision_enabled is None:
        from app.models.capabilities import capabilities
        vision_enabled = capabilities('')['vision']

    def run(**kwargs: Any) -> tuple[Any, dict[str, Any]]:
        from app.agent3.models import ToolResult
        call = ToolCall(name=spec.name, arguments=kwargs)
        try:
            call = resolve_call(registry, call)
            result = execute(call)
        except ToolError as error:
            result = ToolResult(call_id=call.id,ok=False,error=str(error),data=error.data)
        # The model must see the result, not only the summary: skill scripts and
        # parameter reads return their values in `data`. Keep it compact; the full
        # payload is still on the artifact for the UI and the audit trail.
        payload: dict[str, Any] = {"ok": result.ok, "summary": result.summary or result.error, "warnings": result.error}
        if result.data is not None:
            payload["data"] = result.data
        from app.agent3.tool_output import (MAX_CALCULATION_MESSAGE_BYTES, MAX_DOC_TOOL_MESSAGE_BYTES,
                                            MAX_TOOL_MESSAGE_BYTES, is_document_response, project_output)
        is_calculation = call.name == 'calculate' and result.ok
        if is_calculation:
            limit = MAX_CALCULATION_MESSAGE_BYTES
        elif is_document_response(call.name, call.arguments or {}):
            limit = MAX_DOC_TOOL_MESSAGE_BYTES
        else:
            limit = MAX_TOOL_MESSAGE_BYTES
        content, truncated = project_output(payload, limit=limit, calculation=is_calculation)
        artifact = {"tool": call.name, "call_id": call.id, "data": result.data,
                    "duration_ms": result.duration_ms, "evidence_id": result.evidence_id, "ok": result.ok,
                    "model_output_truncated": truncated}
        if spec.name == "vsp_render" and result.ok and image_block is not None and vision_enabled:
            # Vision remains opt-in; the authorized text model continues to get
            # attributable metadata when no vision capability was configured.
            data = result.data or {}
            image = image_block(data["view_image"])
            return [{"type": "text", "text": content}, image], artifact
        return content, artifact

    return StructuredTool.from_function(
        func=run,
        name=exposed_name(spec.name),
        description=spec.description,
        args_schema=spec.parameters or {"type": "object", "additionalProperties": False},
        response_format="content_and_artifact",
    )
