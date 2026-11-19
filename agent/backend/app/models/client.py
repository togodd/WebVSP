"""OpenCode Go chat client (OpenAI-compatible).

The Go endpoint is `https://opencode.ai/inference/go/v1`; it needs the API key, a
client user-agent and a stable `x-opencode-session` per conversation. Requests use
the chat-completions shape, and DeepSeek models return `reasoning_content` next to
`content`.

Nothing here is required for the agent to work: every caller treats the model as an
optional accelerator and falls back to the deterministic path.
"""
from __future__ import annotations

import json
import os
import time
import uuid
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

DEFAULT_BASE_URL = "https://opencode.ai/inference/go/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"
USER_AGENT = "webvsp-agent/0.1"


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
        return {
            "configured": self.configured,
            "base_url": self.base_url,
            "model": self.model,
            "session": self.session,
        }


def load_llm_config() -> LLMConfig:
    """Read the key from the environment (agent/.env is loaded by the server)."""
    return LLMConfig(
        base_url=os.environ.get("WEBVSP_AGENT_LLM_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
        api_key=os.environ.get("WEBVSP_AGENT_LLM_API_KEY", ""),
        model=os.environ.get("WEBVSP_AGENT_LLM_MODEL", DEFAULT_MODEL),
        session=os.environ.get("WEBVSP_AGENT_LLM_SESSION", f"webvsp-{uuid.uuid4().hex[:12]}"),
    )


class LLMError(RuntimeError):
    pass


class ChatClient:
    def __init__(self, config: LLMConfig, recorder=None):
        self.config = config
        self.recorder = recorder

    def chat(self, messages: list[dict[str, str]], *, temperature: float = 0.1,
             kind: str = "chat",
             max_tokens: int = 800,
             reasoning_effort: str | None = "low") -> dict[str, Any]:
        if not self.config.configured:
            raise LLMError("no API key configured")
        body = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if reasoning_effort:
            # DeepSeek flash spends reasoning tokens first; low keeps parsing cheap.
            body["reasoning_effort"] = reasoning_effort
        request = urllib.request.Request(
            f"{self.config.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "authorization": f"Bearer {self.config.api_key}",
                "content-type": "application/json",
                "user-agent": USER_AGENT,
                "x-opencode-session": self.config.session,
            },
            method="POST",
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_s) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:400]
            self._record(kind, started, None, f"HTTP {error.code}: {detail}")
            raise LLMError(f"HTTP {error.code}: {detail}") from error
        except Exception as error:  # noqa: BLE001 - network and decoding failures
            self._record(kind, started, None, str(error))
            raise LLMError(str(error)) from error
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

    def json_object(self, messages: list[dict[str, str]], *, max_tokens: int = 1500) -> dict[str, Any]:
        """Ask for a JSON object and parse it.

        DeepSeek flash can spend the whole budget on reasoning and return an empty
        answer (`finish_reason: length`), so an empty reply is retried once with a
        larger budget before giving up.
        """
        result = self.chat(messages, temperature=0.0, max_tokens=max_tokens)
        if not result["content"].strip() and result.get("finish_reason") == "length":
            result = self.chat(messages, temperature=0.0, max_tokens=min(max_tokens * 3, 6000))
        text = result["content"].strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text.split("\n", 1)[1] if "\n" in text else text
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise LLMError(f"model did not return JSON: {text[:200]}") from error
