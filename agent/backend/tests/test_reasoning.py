"""Reasoning defaults: fast interaction is no-thinking unless explicitly raised."""
from __future__ import annotations

import pytest

from app.models.reasoning import (
    DEFAULT_REASONING_EFFORT,
    configured_reasoning_effort,
    normalize_reasoning_effort,
    phase_reasoning_effort,
)


def test_default_is_no_thinking(monkeypatch):
    monkeypatch.delenv("WEBVSP_AGENT_REASONING_EFFORT", raising=False)
    assert DEFAULT_REASONING_EFFORT == "none"
    assert configured_reasoning_effort() == "none"


def test_explicit_global_and_phase_overrides_remain_available(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_REASONING_EFFORT", "none")
    monkeypatch.setenv("WEBVSP_AGENT_REASONING_DESIGN", "low")
    assert configured_reasoning_effort() == "none"
    assert phase_reasoning_effort("design") == "low"
    assert phase_reasoning_effort("analysis") is None


def test_empty_means_provider_default_and_invalid_values_fail_closed(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_REASONING_EFFORT", "")
    assert configured_reasoning_effort() is None
    with pytest.raises(ValueError, match="invalid reasoning effort"):
        normalize_reasoning_effort("max")
