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


def test_langchain_transport_preserves_proxy_without_keepalive_warning(monkeypatch, caplog):
    from types import SimpleNamespace

    from app.agent3.langchain_engine import _to_langchain_model

    monkeypatch.setenv('HTTPS_PROXY', 'http://localhost:1234')
    monkeypatch.setenv('WEBVSP_AGENT_REASONING_EFFORT', 'low')
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    config = SimpleNamespace(model='test-model', base_url='https://provider.example/v1',
                             api_key='test-key', session='test-session')
    state = SimpleNamespace(llm=SimpleNamespace(config=config))
    caplog.set_level('WARNING')
    model = _to_langchain_model(state, run_id='proxy-test', reasoning_effort='medium')
    try:
        assert model.http_socket_options == ()
        assert model.reasoning_effort == 'medium'
        assert model.http_client is state.a3clients['proxy-test']
        messages = [record.getMessage() for record in caplog.records]
        assert not any('langchain-openai' in message and 'httpx transport' in message for message in messages)
    finally:
        model.http_client.close()
