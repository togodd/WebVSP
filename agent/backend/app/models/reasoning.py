"""One source of truth for deterministic sampling and reasoning effort."""
from __future__ import annotations

from typing import Literal

from app.config import output_token_limit_env, reasoning_effort_env

DEFAULT_TEMPERATURE = 0.2
DEFAULT_REASONING_EFFORT = "default"
VALID_REASONING_EFFORTS = frozenset({"default", "off", "none", "minimal", "low", "medium", "high", "xhigh"})
TurnReasoningEffort = Literal["default", "off", "none", "low", "medium"]
ThreadReasoningEffort = Literal["default", "off", "low", "medium"]
OutputTokenField = Literal["max_completion_tokens", "max_tokens"]


def configured_output_token_limit() -> tuple[int | None, OutputTokenField]:
    """Leave the provider default intact unless the operator sets a limit."""
    raw, field = output_token_limit_env()
    if not raw:
        return None, "max_completion_tokens"
    try:
        limit = int(raw)
    except ValueError:
        limit = 0
    if limit <= 0:
        raise ValueError("WEBVSP_AGENT_MAX_OUTPUT_TOKENS must be a positive integer")
    if field == "max_tokens":
        return limit, "max_tokens"
    if field == "max_completion_tokens":
        return limit, "max_completion_tokens"
    raise ValueError("WEBVSP_AGENT_OUTPUT_TOKEN_FIELD must be max_completion_tokens or max_tokens")


def configured_reasoning_effort() -> str | None:
    """Return the configured effort, with an explicit empty value meaning provider default."""
    configured = reasoning_effort_env()
    if configured is None:
        return DEFAULT_REASONING_EFFORT
    return normalize_reasoning_effort(configured, allow_empty=True)


def normalize_reasoning_effort(value: str | None, *, allow_empty: bool = False) -> str | None:
    """Normalize an effort and reject typos before a provider request is attempted."""
    if value is None:
        return None
    normalized = value.strip().lower()
    if not normalized:
        if allow_empty:
            return None
        raise ValueError("reasoning effort cannot be empty")
    if normalized not in VALID_REASONING_EFFORTS:
        choices = ", ".join(sorted(VALID_REASONING_EFFORTS))
        raise ValueError(f"invalid reasoning effort {normalized!r}; choose one of {choices}")
    return normalized
