"""Tool registry: one contract for every action the agent can take."""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from app.agent3.models import Approval, ToolCall, ToolResult, ToolSpec

_NAME_SAFE = re.compile(r"[^A-Za-z0-9_-]")


def exposed_name(name: str) -> str:
    """Provider-safe function name: only letters, digits, `_` and `-` are allowed."""
    return _NAME_SAFE.sub("_", name)


class ToolError(RuntimeError):
    def __init__(self, message: str, *, code: str = "TOOL_ERROR", **data: Any):
        super().__init__(message)
        self.data = {"code": code, **data}


class Registry:
    def __init__(self, authorize: Callable[[ToolCall, str, Approval | None], None] | None = None) -> None:
        self._authorize = authorize
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, Callable[[dict[str, Any]], ToolResult]] = {}

    def register(self, spec: ToolSpec, handler: Callable[[dict[str, Any]], ToolResult]) -> None:
        self._specs[spec.name] = spec
        self._handlers[spec.name] = handler

    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def execute(self, call: ToolCall, thread_id: str, *, approval: Approval | None = None) -> ToolResult:
        spec = self._specs.get(call.name)
        if spec is None:
            return ToolResult(call_id=call.id, ok=False, error=f"unknown tool: {call.name}")
        handler = self._handlers[call.name]
        started = time.perf_counter()
        try:
            if self._authorize is not None:
                self._authorize(call, thread_id, approval)
            result = handler(call.arguments)
            result.call_id = call.id
            result.duration_ms = round((time.perf_counter() - started) * 1000, 1)
            return result
        except Exception as error:  # noqa: BLE001 - reported to the model as an observation
            return ToolResult(
                call_id=call.id,
                ok=False,
                error=str(error)[:2000],
                data=error.data if isinstance(error, ToolError) else None,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )


def approval_for(
    run_id: str,
    thread_id: str,
    call: ToolCall,
    reason: str,
    project_id: str = "",
) -> Approval:
    return Approval(
        thread_id=thread_id,
        run_id=run_id,
        call=call,
        reason=reason,
        project_id=project_id,
    )
