"""Minimal operational instrumentation for browser RPC bridge calls (zero LangChain)."""
from __future__ import annotations

import contextvars
from collections.abc import Callable
from typing import Any

from app.compute.bridge_metrics import bridge_measurement

active_tool_call: contextvars.ContextVar[tuple[str | None, str | None]] = contextvars.ContextVar(
    "webvsp_active_tool_call",
    default=(None, None),
)


def audited_browser_call(
    call: Callable[[], Any],
    api: str,
    **extra: Any,
) -> Any:
    """Measure browser RPC bridge timing under `bridge_measurement` contextvar."""
    metrics: dict[str, Any] = {}
    token = bridge_measurement.set(metrics)
    try:
        return call()
    finally:
        bridge_measurement.reset(token)
