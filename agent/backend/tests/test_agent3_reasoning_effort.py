"""Reasoning tokens cost latency; the effort must be configurable, including off."""
from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI

from app.agent3 import langchain_engine
from app.models.client import LLMConfig
from app.models.reasoning import configured_reasoning_effort


def _effort(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("WEBVSP_AGENT_REASONING_EFFORT", raising=False)
    else:
        monkeypatch.setenv("WEBVSP_AGENT_REASONING_EFFORT", value)
    captured = {}

    class FakeChat:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("langchain_openai.ChatOpenAI", FakeChat)
    state = type("S", (), {"llm": type("L", (), {"config": type("C", (), {
        "api_key": "k", "base_url": "https://api.deepseek.com", "model": "deepseek-flash",
        "session": "s"})()})()})()
    langchain_engine._to_langchain_model(state)
    return captured


def test_reasoning_can_be_turned_off(monkeypatch):
    assert _effort(monkeypatch, "none")["reasoning_effort"] == "none"


def test_reasoning_effort_is_passed_through(monkeypatch):
    assert _effort(monkeypatch, "low")["reasoning_effort"] == "low"


def test_an_unset_value_defaults_to_low(monkeypatch):
    captured = _effort(monkeypatch, None)
    assert captured["reasoning_effort"] == "low"
    assert captured["temperature"] == 0.0


def test_an_empty_value_sends_no_reasoning_field(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_REASONING_EFFORT", "")
    captured = _effort(monkeypatch, "")
    assert "reasoning_effort" in captured and captured["reasoning_effort"] is None


def test_public_config_reports_the_same_deterministic_defaults(monkeypatch):
    monkeypatch.delenv("WEBVSP_AGENT_REASONING_EFFORT", raising=False)
    public = LLMConfig("https://example.test/v1", "k", "model", "session").public()
    assert public["temperature"] == 0.0
    assert public["reasoning_effort"] == "low"
    assert configured_reasoning_effort() == "low"


def test_an_invalid_reasoning_effort_fails_before_provider_dispatch(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_REASONING_EFFORT", "law")
    try:
        configured_reasoning_effort()
    except ValueError as error:
        assert "invalid reasoning effort" in str(error)
    else:
        raise AssertionError("invalid effort must be rejected")


def test_openai_compatible_payload_carries_effective_reasoning_effort():
    model = ChatOpenAI(
        model="deepseek-flash",
        api_key="test-key",
        base_url="https://example.test/v1",
        reasoning_effort="low",
        temperature=0.0,
        max_retries=0,
    )
    payload = model._get_request_payload([HumanMessage(content="hello")])
    assert payload["reasoning_effort"] == "low"
    assert payload["temperature"] == 0.0
