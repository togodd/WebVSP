"""Reasoning tokens cost latency; the effort must be configurable, including off."""
from app.agent3 import langchain_engine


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
