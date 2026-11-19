"""The Go client and LLM routing fall back to rules when anything goes wrong."""
from __future__ import annotations

import pytest

from app.agent.router import route, route_with_llm
from app.models.client import ChatClient, LLMConfig, LLMError, load_llm_config


def _config(**overrides):
    base = dict(base_url="https://example.test/v1", api_key="oc_sk_test", model="deepseek-v4.1-flash",
                session="session-1")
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


def test_llm_route_uses_the_model():
    class Fake:
        def json_object(self, messages, max_tokens=400):
            assert "aircraft design agent" in messages[0]["content"]
            return {"mode": "design", "confidence": 0.91, "reason": "needs a configuration"}

    decision, source = route_with_llm(Fake(), "设计一架 10 kg 的无人机")
    assert decision.mode == "design"
    assert decision.confidence == pytest.approx(0.91)
    assert decision.requires_approval is True
    assert source == "llm"


def test_llm_route_falls_back_on_bad_output():
    class Broken:
        def json_object(self, messages, max_tokens=400):
            raise LLMError("not json")

    decision, source = route_with_llm(Broken(), "当前飞机重量是多少？")
    assert source == "rules"
    assert decision.mode == route("当前飞机重量是多少？").mode


def test_llm_route_rejects_unknown_modes():
    class Weird:
        def json_object(self, messages, max_tokens=400):
            return {"mode": "teleport", "confidence": 1.0}

    decision, source = route_with_llm(Weird(), "跑一次 VSPAERO 扫描")
    assert source == "rules"
    assert decision.mode == "analysis"


def test_config_reads_the_environment(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_LLM_API_KEY", "oc_sk_env")
    monkeypatch.setenv("WEBVSP_AGENT_LLM_BASE_URL", "https://example.test/v1")
    config = load_llm_config()
    assert config.api_key == "oc_sk_env"
    assert config.base_url == "https://example.test/v1"
    assert config.configured is True
