"""Stopping a run aborts the model request instead of waiting for it."""
from __future__ import annotations

import threading
import time

import httpx
import pytest

from app.models.client import Cancelled, ChatClient, LLMConfig, LLMError


def _config() -> LLMConfig:
    return LLMConfig(base_url="http://llm.test/v1", api_key="oc_sk_test",
                     model="test-model", session="s1")


class SlowStream(httpx.SyncByteStream):
    """A response that trickles bytes so a cancel can arrive mid-stream."""

    def __init__(self) -> None:
        self.sent = 0

    def __iter__(self):
        for index in range(60):
            self.sent += 1
            time.sleep(0.01)
            yield b" " if index else b'{"choices": [{"message": {"content": "x"}}]}'

    def close(self) -> None:
        return None


def _client(handler) -> ChatClient:
    return ChatClient(_config(), transport=httpx.MockTransport(handler))


def test_cancel_during_stream_raises_and_stops_reading():
    stream = SlowStream()
    client = _client(lambda request: httpx.Response(200, stream=stream))
    cancel = threading.Event()
    threading.Timer(0.05, cancel.set).start()
    started = time.time()
    with pytest.raises(Cancelled):
        client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
    assert stream.sent < 60
    assert time.time() - started < 2


def test_already_cancelled_never_dispatches():
    calls = []
    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"choices": []})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        _client(handler).chat([{"role": "user", "content": "hi"}], cancel=cancel)
    assert calls == []


def test_http_error_is_reported_not_cancelled():
    client = _client(lambda request: httpx.Response(429, json={"error": "private upstream message"}))
    with pytest.raises(LLMError) as error:
        client.chat([{"role": "user", "content": "hi"}])
    assert error.value.failure.code == "PROVIDER_RATE_LIMITED"
    assert error.value.failure.provider_http_status == 429
    assert "private upstream message" not in str(error.value)
    assert not isinstance(error.value, Cancelled)


def test_normal_response_still_parses():
    payload = {"choices": [{"message": {"content": "ok", "reasoning_content": "r"},
                            "finish_reason": "stop"}], "usage": {"total_tokens": 3}}
    result = _client(lambda request: httpx.Response(200, json=payload)).chat(
        [{"role": "user", "content": "hi"}])
    assert result["content"] == "ok"
    assert result["reasoning"] == "r"


def test_stream_stops_yielding_once_the_token_is_set():
    from app.agent3.langchain_engine import _CancelStream
    from app.compute.host import Cancelled

    class Inner:
        def __init__(self):
            self.read = 0
        def __iter__(self):
            for index in range(100):
                self.read += 1
                yield b"x"
        def close(self):
            pass

    inner = Inner()
    token = threading.Event()
    stream = _CancelStream(inner, token)
    chunks = []
    with pytest.raises(Cancelled):
        for chunk in stream:
            chunks.append(chunk)
            if len(chunks) == 3:
                token.set()
    assert inner.read == 4  # it stopped instead of reading all 100 chunks
