"""Reasoning tokens cost latency; the effort must be configurable, including off."""
import os

from app.agent3 import langchain_engine


def _effort(monkeypatch, value):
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
    assert _effort(monkeypatch, "none")["model_kwargs"] == {"reasoning_effort": "none"}


def test_reasoning_effort_is_passed_through(monkeypatch):
    assert _effort(monkeypatch, "low")["model_kwargs"] == {"reasoning_effort": "low"}


def test_an_empty_value_sends_no_reasoning_field(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_REASONING_EFFORT", "")
    captured = _effort(monkeypatch, "")
    assert "model_kwargs" not in captured
