"""OpenCode Go chat client (OpenAI-compatible), cancellable while streaming.

The Go chat-completions endpoint is `https://opencode.ai/inference/go/openai/v1`; it needs the API key, a
client user-agent and a stable `x-opencode-session` per conversation. Requests use
the chat-completions shape, and DeepSeek models return `reasoning_content` next to
`content`.

A caller may pass a `threading.Event`; when it is set the response stream is closed
and `Cancelled` is raised, so a stop request takes effect without waiting for the
model to finish.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.models.provider_failure import ProviderFailure, classify, http_failure
from app.models.reasoning import DEFAULT_REASONING_EFFORT, DEFAULT_TEMPERATURE, configured_reasoning_effort

DEFAULT_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"
USER_AGENT = "webvsp-agent/0.1"


class LLMError(RuntimeError):
    def __init__(self, message: str, *, failure: ProviderFailure | None = None):
        super().__init__(message)
        self.failure = failure


from app.compute.host import Cancelled  # shared with host calls


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    session: str
    timeout_s: float = 60.0

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def public(self) -> dict[str, Any]:
        """Safe to return from an API: never includes the key."""
        from app.models.capabilities import capabilities
        return {
            "capabilities": capabilities(self.model, self.base_url),
            "configured": self.configured,
            "base_url": self.base_url,
            "model": self.model,
            "session": self.session,
            "temperature": DEFAULT_TEMPERATURE,
            "reasoning_effort": configured_reasoning_effort() or "provider_default",
        }


def load_llm_config() -> LLMConfig:
    """Read the key from the environment (agent/.env is loaded by the server)."""
    return LLMConfig(
        base_url=os.environ.get("WEBVSP_AGENT_LLM_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
        api_key=os.environ.get("WEBVSP_AGENT_LLM_API_KEY", ""),
        model=os.environ.get("WEBVSP_AGENT_LLM_MODEL", DEFAULT_MODEL),
        session=os.environ.get("WEBVSP_AGENT_LLM_SESSION", f"webvsp-{uuid.uuid4().hex[:12]}"),
    )


def _no_proxy_hosts() -> set[str]:
    """httpx chokes on bracketed IPv6 entries such as `[::1]`; strip them."""
    hosts: set[str] = set()
    for entry in re.split(r"[,\s]+", os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""):
        entry = entry.strip().lower()
        if not entry or entry == "*":
            continue
        hosts.add(entry.strip("[]"))
    return hosts


def _proxy_for(host: str) -> str | None:
    if host in _no_proxy_hosts():
        return None
    return (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
            or os.environ.get("ALL_PROXY") or os.environ.get("all_proxy"))


class ChatClient:
    def __init__(self, config: LLMConfig, recorder=None, transport: httpx.BaseTransport | None = None):
        self.config = config
        self.recorder = recorder
        self.transport = transport

    def chat(self, messages: list[dict[str, str]], *, temperature: float = DEFAULT_TEMPERATURE,
             max_tokens: int = 800, kind: str = "chat",
             reasoning_effort: str | None = DEFAULT_REASONING_EFFORT,
             cancel: threading.Event | None = None) -> dict[str, Any]:
        if not self.config.configured:
            raise LLMError("no API key configured")
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if reasoning_effort:
            # DeepSeek flash spends reasoning tokens first; low keeps parsing cheap.
            body["reasoning_effort"] = reasoning_effort
        headers = {
            "authorization": f"Bearer {self.config.api_key}",
            "content-type": "application/json",
            "user-agent": USER_AGENT,
            "x-opencode-session": self.config.session,
        }
        started = time.perf_counter()
        if cancel is not None and cancel.is_set():
            raise Cancelled("cancelled before dispatch")
        try:
            chunks: list[bytes] = []
            # trust_env=False so a malformed no_proxy cannot break the request;
            # the proxy (when configured) is resolved here instead.
            proxy = None if self.transport is not None else _proxy_for(httpx.URL(
                f"{self.config.base_url}/chat/completions").host)
            with httpx.Client(timeout=self.config.timeout_s, transport=self.transport,
                              trust_env=False, proxy=proxy) as client:
                with client.stream("POST", f"{self.config.base_url}/chat/completions",
                                   json=body, headers=headers) as response:
                    if response.status_code >= 400:
                        failure = http_failure(response.status_code)
                        raise LLMError(failure.message, failure=failure)
                    for chunk in response.iter_bytes():
                        if cancel is not None and cancel.is_set():
                            raise Cancelled("cancelled while streaming")
                        chunks.append(chunk)
            payload = json.loads(b"".join(chunks).decode("utf-8"))
        except Cancelled as error:
            self._record(kind, started, None, str(error))
            raise
        except LLMError as error:
            self._record(kind, started, None, str(error))
            raise
        except Exception as error:  # noqa: BLE001 - network and decoding failures
            failure = classify(error) or ProviderFailure("PROVIDER_INVALID_RESPONSE", "The model provider returned an unusable response.")
            self._record(kind, started, None, failure.message)
            raise LLMError(failure.message, failure=failure) from error
        self._record(kind, started, payload, None)

        choice = (payload.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        return {
            "content": message.get("content") or "",
            "reasoning": message.get("reasoning_content") or "",
            "finish_reason": choice.get("finish_reason"),
            "usage": payload.get("usage") or {},
            "model": payload.get("model"),
        }

    def _record(self, kind: str, started: float, payload: dict | None, error: str | None) -> None:
        if self.recorder is None:
            return
        usage = (payload or {}).get("usage") or {}
        opencode = (payload or {}).get("opencode") or {}
        cost = opencode.get("allowance") if opencode.get("allowance") is not None else opencode.get("list_cost")
        try:
            self.recorder({
                "kind": kind,
                "model": (payload or {}).get("model") or self.config.model,
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "cost_usd": cost,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "ok": error is None,
                "error": error,
            })
        except Exception:  # noqa: BLE001 - recording must never break a call
            pass

    def json_object(self, messages: list[dict[str, str]], *, max_tokens: int = 1500,
                    cancel: threading.Event | None = None) -> dict[str, Any]:
        """Ask for a JSON object and parse it.

        DeepSeek flash can spend the whole budget on reasoning and return an empty
        answer (`finish_reason: length`), so an empty reply is retried once with a
        larger budget before giving up.
        """
        result = self.chat(messages, temperature=DEFAULT_TEMPERATURE, max_tokens=max_tokens, cancel=cancel)
        if not result["content"].strip() and result.get("finish_reason") == "length":
            result = self.chat(messages, temperature=DEFAULT_TEMPERATURE,
                               max_tokens=min(max_tokens * 3, 6000), cancel=cancel)
        text = result["content"].strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text.split("\n", 1)[1] if "\n" in text else text
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise LLMError(f"model did not return JSON: {text[:200]}") from error
