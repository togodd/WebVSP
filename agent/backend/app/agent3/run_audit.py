"""Opt-in, bounded operational audit; never records prompts, arguments or reply bodies.

The conversation is still the source for user-visible claims and tool receipts. This
separate stream records where execution reached, including attempts without a receipt.
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
import time
from collections.abc import Mapping
from contextlib import contextmanager
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage

from app.agent3.models import new_id
from app.agent3.observability import span, enabled, trace_origin, annotate
from app.compute.bridge_metrics import bridge_measurement

_VERSION = 1
_SAFE = re.compile(r"[A-Za-z0-9_.:-]{1,160}\Z")
_TOOL_CONTEXT = contextvars.ContextVar("webvsp_audit_tool", default=None)
_LOG = logging.getLogger(__name__)


def safe_id(value: Any) -> str | None:
    return value if isinstance(value, str) and _SAFE.fullmatch(value) else None


def count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def byte_count(value: Any) -> int:
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def audit_tool_name(tool: Any) -> str | None:
    if isinstance(tool, dict):
        return safe_id((tool.get("function") or {}).get("name") or tool.get("name"))
    return safe_id(getattr(tool, "name", None))


def result_markers(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    problem = data.get("error")
    code = data.get("code") or (problem.get("code") if isinstance(problem, dict) else None)
    return {"code": safe_id(code), "effect_state": safe_id(data.get("effect_state")),
            "durability_status": safe_id(data.get("durability_status"))}


def response_meta(message: Any) -> dict[str, Any]:
    metadata = getattr(message, "response_metadata", None) or {}
    usage = getattr(message, "usage_metadata", None) or {}
    return {"finish_reason": safe_id(metadata.get("finish_reason")),
            "input_tokens": count(usage.get("input_tokens")), "output_tokens": count(usage.get("output_tokens")),
            "total_tokens": count(usage.get("total_tokens")),
            "reasoning_tokens": count((usage.get("output_token_details") or {}).get("reasoning"))}


def _error(error: BaseException) -> dict[str, Any]:
    return {"error_type": safe_id(type(error).__name__), "http_status": count(getattr(error, "status_code", None))}


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


class RunAudit:
    def __init__(self, store, thread_id: str, run_id: str):
        self.store, self.thread_id, self.run_id = store, thread_id, run_id

    def emit(self, kind: str, **metadata: Any) -> None:
        try:
            self.store.append_audit(self.thread_id, self.run_id, kind, {"version": _VERSION, **metadata})
        except Exception:
            # Observability must never cause a tool to replay or invalidate a verified write.
            _LOG.warning("Agent audit recording failed for run %s", self.run_id)

    def tool_context(self, call_id: str | None, tool: str | None, attempt_id: str):
        return _TOOL_CONTEXT.set((self, call_id, tool, attempt_id))

    @contextmanager
    def bound_tool(self, call_id: str, tool: str | None, attempt_id: str):
        token = self.tool_context(call_id, tool, attempt_id)
        try:
            yield
        finally:
            _TOOL_CONTEXT.reset(token)


def tool_event(kind: str, **metadata: Any) -> None:
    active = _TOOL_CONTEXT.get()
    if active is not None:
        audit, call_id, tool, attempt_id = active
        audit.emit(kind, call_id=call_id, tool=tool, attempt_id=attempt_id, **metadata)


def solver_audit_origin() -> dict[str, str]:
    """Carry the submitting tool's identity across the task-queue boundary, only if audited."""
    active = _TOOL_CONTEXT.get()
    if active is None:
        return {"trace_origin": trace_origin()} if enabled() else {}
    _, call_id, tool, attempt_id = active
    if call_id is None:
        return {}
    return {"call_id": call_id, "tool": tool, "attempt_id": attempt_id, "trace_origin": trace_origin()}


def audited_browser_call(call, api: str, *, routed: bool):
    with span("browser.rpc", meta={"operation": safe_id(api), "target_connected": routed}) as active:
        return _browser_call(call, api, routed=routed, trace_run=active)


def _browser_call(call, api: str, *, routed: bool, trace_run=None):
    if _TOOL_CONTEXT.get() is None and trace_run is None:
        return call()
    id = new_id("rpc_")
    started = time.perf_counter()
    tool_event("browser_started", rpc_id=id, operation=safe_id(api), target_connected=routed)
    metrics: dict[str, int | float] = {}
    token = bridge_measurement.set(metrics)
    try:
        reply = call()
    except Exception as error:
        annotate(trace_run, meta={"rpc_id": id, "duration_ms": _ms(started), "ok": False,
                                 **_error(error), **result_markers(getattr(error, "data", None)), **metrics.copy()})
        tool_event("browser_finished", rpc_id=id, ok=False, duration_ms=_ms(started),
                   **_error(error), **result_markers(getattr(error, "data", None)), **metrics.copy())
        raise
    finally:
        bridge_measurement.reset(token)
    tool_event("browser_finished", rpc_id=id, ok=not isinstance(reply, dict) or reply.get("ok") is not False,
               duration_ms=_ms(started), **result_markers(reply), **metrics.copy())
    if trace_run:
        annotate(trace_run, meta={"rpc_id": id, "duration_ms": _ms(started),
                                 "ok": not isinstance(reply, dict) or reply.get("ok") is not False,
                                 **result_markers(reply), **metrics.copy()})
    return reply


class AuditMiddleware(AgentMiddleware):
    """Measures model invocations and native tool handler entries, not SDK wire retries."""

    def __init__(self, audit: RunAudit):
        self.audit = audit

    def wrap_model_call(self, request, handler):
        invocation = new_id("mdl_")
        started = time.perf_counter()
        typed = [item for item in request.messages if isinstance(item, ToolMessage)]
        self.audit.emit("model_started", invocation_id=invocation,
                        model=safe_id(getattr(request.model, "model_name", None)),
                        schema_count=len(request.tools), tool_names=[name for tool in request.tools[:64]
                            if (name := audit_tool_name(tool))], message_count=len(request.messages),
                        system_bytes=byte_count(request.system_prompt or ""),
                        observation_count=len(typed),
                        observation_ids=[id for item in typed[-64:] if (id := safe_id(item.tool_call_id))])
        try:
            response = handler(request)
        except Exception as error:
            self.audit.emit("model_finished", invocation_id=invocation, ok=False,
                            duration_ms=_ms(started), **_error(error))
            raise
        messages = [response] if isinstance(response, AIMessage) else getattr(
            getattr(response, "model_response", response), "result", [])
        last = next((msg for msg in reversed(messages) if isinstance(msg, AIMessage)), None)
        calls = last.tool_calls if last is not None else []
        invalid = last.invalid_tool_calls if last is not None else []
        self.audit.emit("model_finished", invocation_id=invocation, ok=True, duration_ms=_ms(started),
                        offered_call_count=len(calls), offered_call_ids=[id for call in calls[:64] if (id := safe_id(call.get("id")))],
                        invalid_call_count=len(invalid), **response_meta(last))
        return response

    def wrap_tool_call(self, request, handler):
        attempt = new_id("tool_")
        started = time.perf_counter()
        call = request.tool_call
        id = safe_id(call.get("id"))
        # Use the registry/tool object's name, not arbitrary text from an unknown model proposal.
        name = safe_id(getattr(request.tool, "name", None))
        token = self.audit.tool_context(id, name, attempt)
        try:
            tool_event("tool_entered", known_tool=request.tool is not None)
            result = handler(request)
            artifact = getattr(result, "artifact", None)
            artifact = artifact if isinstance(artifact, Mapping) else {}
            output = getattr(result, "content", None)
            tool_event("tool_returned", ok=getattr(result, "status", None) != "error" and artifact.get("ok") is not False,
                       duration_ms=_ms(started), message_bytes=byte_count(output) if output is not None else None,
                       truncated=artifact.get("model_output_truncated") is True,
                       **result_markers(artifact.get("data")))
            return result
        except Exception as error:
            tool_event("tool_raised", duration_ms=_ms(started), **_error(error))
            raise
        finally:
            _TOOL_CONTEXT.reset(token)
