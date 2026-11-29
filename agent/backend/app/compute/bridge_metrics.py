"""Out-of-band, opt-in timings for a single browser RPC. No payloads are retained."""
from __future__ import annotations

import contextvars
import math
from typing import Any

bridge_measurement: contextvars.ContextVar[dict[str, int | float] | None] = contextvars.ContextVar(
    "webvsp_bridge_measurement", default=None,
)


def merge_page_metrics(target: dict[str, int | float], data: Any) -> None:
    if not isinstance(data, dict):
        return
    for field in ("browser_queue_ms", "browser_execute_ms", "native_wait_ms"):
        value = data.get(field)
        if type(value) in (int, float) and 0 <= value <= 86_400_000 and math.isfinite(value):
            target[field] = round(value, 2)
    jobs = data.get("native_jobs")
    if type(jobs) is int and 0 <= jobs <= 1_000_000:
        target["native_jobs"] = jobs
