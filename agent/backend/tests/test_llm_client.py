"""The OpenCode Go client: configuration, error handling and JSON parsing."""
from __future__ import annotations

import pytest

from app.models.client import ChatClient, LLMConfig, LLMError, load_llm_config


def _config(**overrides):
    base = dict(base_url="https://example.test/v1", api_key="oc_sk_test",
                model="deepseek-v4.1-flash", session="session-1")
    base.update(overrides)
    return LLMConfig(**base)


def test_config_never_exposes_the_key():
    public = _config().public()
    assert public["configured"] is True
    assert "api_key" not in public
    assert "oc_sk" not in str(public)


def test_client_without_a_key_raises():
    client = ChatClient(_config(api_key=""))
    with pytest.raises(LLMError, match="no API key"):
        client.chat([{"role": "user", "content": "hi"}])


def test_config_reads_the_environment(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_LLM_API_KEY", "oc_sk_env")
    monkeypatch.setenv("WEBVSP_AGENT_LLM_BASE_URL", "https://example.test/v1")
    config = load_llm_config()
    assert config.api_key == "oc_sk_env"
    assert config.base_url == "https://example.test/v1"
    assert config.configured is True
