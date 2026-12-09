"""Tool registry: one contract for every action the agent can take.

A tool declares what it needs (parameters), where it runs, what kind of effect it
has, and whether it needs approval. The gateway enforces the policy, records a
receipt, and never lets the model call an unregistered name. Read tools run
immediately; write/execute tools stop at an approval event and resume later.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from app.agent3.models import Approval, Effect, ToolCall, ToolResult, ToolSpec

EFFECT_POLICY: dict[Effect, bool] = {
    "read": False,
    "model": False,
    "network": True,
    "write": True,
    "execute": True,
    "artifact": False,
}


_NAME_SAFE = re.compile(r"[^A-Za-z0-9_-]")


def exposed_name(name: str) -> str:
    """Provider-safe function name: only letters, digits, `_` and `-` are allowed."""
    return _NAME_SAFE.sub("_", name)


class ToolError(RuntimeError):
    def __init__(self, message: str, *, code: str = "TOOL_ERROR", **data: Any):
        super().__init__(message)
        self.data = {"code": code, **data}


class Registry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, Callable[[dict[str, Any]], ToolResult]] = {}
        self._validators: dict[str, Callable] = {}

    def register(self, spec: ToolSpec, handler: Callable[[dict[str, Any]], ToolResult], *, validator: Callable | None = None) -> None:
        self._specs[spec.name] = spec
        self._handlers[spec.name] = handler
        if validator is not None:
            self._validators[spec.name] = validator

    def has_validator(self, name: str) -> bool:
        return name in self._validators

    def validate(self, name: str, arguments: dict[str, Any]) -> None:
        """Run semantic validation without effects, before approval or reservation."""
        if validator := self._validators.get(name):
            validator(arguments)

    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def needs_approval(self, spec: ToolSpec, arguments: dict[str, Any] | None = None) -> bool:
        # These policies depend only on arguments, so checkpoint replay makes
        # exactly the same decision even when the filesystem has since changed.
        if arguments is not None:
            if spec.name == "workspace_save_candidate":
                return arguments.get("overwrite", False) is not False
            if spec.name == "workspace_write_text":
                return arguments.get("mode", "create") != "create"
        if spec.approval != "default":
            return spec.approval == "once"
        return spec.requires_approval or EFFECT_POLICY.get(spec.effect, True)

    def execute(self, call: ToolCall, thread_id: str) -> ToolResult:
        spec = self._specs.get(call.name)
        if spec is None:
            return ToolResult(call_id=call.id, ok=False, error=f"unknown tool: {call.name}")
        handler = self._handlers[call.name]
        started = time.perf_counter()
        try:
            result = handler(call.arguments)
            result.call_id = call.id
            result.duration_ms = round((time.perf_counter() - started) * 1000, 1)
            return result
        except Exception as error:  # noqa: BLE001 - reported to the model as an observation
            return ToolResult(call_id=call.id, ok=False, error=str(error)[:2000],
                              data=error.data if isinstance(error, ToolError) else None,
                              duration_ms=round((time.perf_counter() - started) * 1000, 1))


def approval_for(run_id: str, thread_id: str, call: ToolCall, reason: str,
                 project_id: str = "") -> Approval:
    return Approval(thread_id=thread_id, run_id=run_id, call=call, reason=reason,
                    project_id=project_id)
