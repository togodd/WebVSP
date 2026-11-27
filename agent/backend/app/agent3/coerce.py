"""Tolerant scalar parsing for tool arguments.

Models often stringify numbers and booleans inside tool calls (`{"limit": "50"}`,
`{"recursive": "true"}`). Pydantic's strict mode rejects those before any handler runs,
which surfaces as a confusing validation error for a perfectly reasonable request. These
wrappers accept the JSON-ish spellings while keeping the same bounds and types.
"""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator


def _int(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text and (text.lstrip("+-").isdigit()):
            return int(text)
    return value


def _bool(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "yes", "on", "1"}:
            return True
        if text in {"false", "no", "off", "0"}:
            return False
    return value


FlexInt = Annotated[int, BeforeValidator(_int)]
FlexBool = Annotated[bool, BeforeValidator(_bool)]
