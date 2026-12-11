"""Operational instrumentation for browser RPC bridge calls and active tool audit context."""
from __future__ import annotations

import contextvars
import time
from collections.abc import Callable
from typing import Any

from app.compute.bridge_metrics import bridge_measurement

active_tool_call: contextvars.ContextVar[tuple[str | None, str | None]] = contextvars.ContextVar(
    "webvsp_active_tool_call",
    default=(None, None),
)
active_audit_sink: contextvars.ContextVar[Callable[[str, dict[str, Any]], None] | None] = contextvars.ContextVar(
    "webvsp_active_audit_sink",
    default=None,
)


def audited_browser_call(
    call: Callable[[], Any],
    api: str,
    **extra: Any,
) -> Any:
    """Measure browser RPC bridge timing under `bridge_measurement` and record into active audit sink."""
    metrics: dict[str, Any] = {}
    token = bridge_measurement.set(metrics)
    t0 = time.perf_counter()
    sink = active_audit_sink.get()
    call_id, tool_name = active_tool_call.get()
    ok = False
    err_msg: str | None = None
    try:
        res = call()
        ok = True
        return res
    except Exception as exc:  # noqa: BLE001
        err_msg = str(exc)[:300]
        raise
    finally:
        bridge_measurement.reset(token)
        if sink is not None:
            try:
                sink(
                    "browser_rpc",
                    {
                        "api": api,
                        "call_id": call_id,
                        "tool": tool_name,
                        "ok": ok,
                        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                        **({"error": err_msg} if err_msg else {}),
                        **({"metrics": metrics} if metrics else {}),
                        **({k: v for k, v in extra.items() if v is not None}),
                    },
                )
            except Exception:  # noqa: BLE001
                pass
