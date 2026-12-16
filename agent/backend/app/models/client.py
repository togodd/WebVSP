"""OpenAI-compatible chat client, cancellable while streaming.

Supports private intranet OpenAI-compatible gateways (vLLM, SGLang, LiteLLM,
Ollama, corporate proxies) with optional API keys, custom headers, self-signed
TLS, and non-conflicting protocol-aware reasoning controls.

A caller may pass a `threading.Event`; when it is set the response stream is closed
and `Cancelled` is raised, so a stop request takes effect without waiting for the
model to finish.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import llm_env_values, llm_timeout_s_env, llm_verify_tls_env
from app.models.provider_failure import ProviderFailure, classify, http_failure
from app.models.proxy import proxy_for
from app.models.reasoning import (
    DEFAULT_TEMPERATURE,
    configured_reasoning_effort,
)
from app.primitives import Cancelled

USER_AGENT = "webvsp-agent/0.1"
VALID_THINKING_PROTOCOLS = frozenset({"auto", "openai", "deepseek", "qwen"})


class LLMError(RuntimeError):
    def __init__(self, message: str, *, failure: ProviderFailure | None = None):
        super().__init__(message)
        self.failure = failure


def normalize_thinking_protocol(value: str | None) -> str:
    raw = (value or "").strip().lower()
    return raw if raw in VALID_THINKING_PROTOCOLS else "auto"


def resolve_thinking_dialect(model_id: str, thinking_protocol: str = "auto") -> str:
    """Resolve effective reasoning protocol dialect for a model + gateway setting."""
    proto = normalize_thinking_protocol(thinking_protocol)
    if proto in {"openai", "deepseek", "qwen"}:
        return proto
    leaf = (model_id or "").strip().lower().rsplit("/", 1)[-1]
    if "qwen" in leaf or "qwq" in leaf:
        return "qwen"
    if "deepseek" in leaf:
        return "deepseek"
    return "openai"


def supported_reasoning_efforts(model_id: str, thinking_protocol: str = "auto") -> list[str]:
    """Return ONLY reasoning effort values that produce distinct valid behavior.

    Empty list means the model has no reasoning control and UI hides the selector.
    Never exposes a fake 'off' option when the protocol cannot reliably disable thinking.
    """
    from app.models.capabilities import infer_model_capabilities

    proto = normalize_thinking_protocol(thinking_protocol)
    leaf = (model_id or "").strip().lower().rsplit("/", 1)[-1]
    dialect = resolve_thinking_dialect(model_id, proto)
    if dialect == "qwen":
        if proto == "qwen" or any(tok in leaf for tok in ("qwen3", "qwq", "thinking", "reason")):
            return ["default", "off", "low", "medium"]
        return []
    if dialect == "deepseek":
        if proto == "deepseek" or any(tok in leaf for tok in ("deepseek-v4", "deepseek-r1", "reasoner", "r1")):
            return ["default", "off", "low", "medium"]
        return []
    # OpenAI-standard dialect
    if leaf.startswith(("gpt-5", "gpt-6")):
        return ["default", "off", "low", "medium"]
    if leaf.startswith(("o1", "o3", "o4")):
        return ["default", "low", "medium"]
    if "reasoning" in infer_model_capabilities(model_id):
        return ["default", "low", "medium"]
    return []


def clamp_reasoning_effort(
    effort: str | None,
    model_id: str,
    thinking_protocol: str = "auto",
) -> str:
    """Normalize and clamp a thread reasoning effort to what the target model actually supports."""
    raw = (effort or "").strip().lower()
    if not raw or raw == "default":
        return "default"
    if raw == "none":
        raw = "off"
    elif raw == "minimal":
        raw = "low"
    elif raw in {"high", "xhigh"}:
        raw = "medium"
    allowed = supported_reasoning_efforts(model_id, thinking_protocol=thinking_protocol)
    return raw if raw in allowed else "default"


def build_reasoning_request_options(
    base_url: str,
    *,
    model_id: str = "",
    thinking_protocol: str = "auto",
    reasoning_effort: str | None = None,
    legacy_thinking_mode: str = "auto",
) -> tuple[dict[str, Any], str | None]:
    """Single source of truth for non-conflicting reasoning parameters.

    Returns `(extra_body, reasoning_effort_field)`. Shared by production streaming
    execution, compaction summaries, and the settings probe.
    """
    del base_url  # Dialect is governed by gateway thinking_protocol + model_id, not host heuristics.
    raw_effort = (reasoning_effort or "").strip().lower()
    if raw_effort in {"", "default"}:
        effort = "off" if legacy_thinking_mode == "disabled" else "default"
    elif raw_effort in {"off", "none"}:
        effort = "off"
    else:
        effort = raw_effort

    if effort == "default":
        return {}, None

    allowed = supported_reasoning_efforts(model_id, thinking_protocol=thinking_protocol)
    if not allowed:
        return {}, None

    dialect = resolve_thinking_dialect(model_id, thinking_protocol)
    leaf = (model_id or "").strip().lower().rsplit("/", 1)[-1]

    if effort == "off":
        if "off" not in allowed:
            return {}, None
        if dialect == "qwen":
            return {
                "enable_thinking": False,
                "chat_template_kwargs": {"enable_thinking": False},
            }, None
        if dialect == "deepseek":
            return {"thinking": {"type": "disabled"}}, None
        if leaf.startswith(("gpt-5", "gpt-6")):
            return {}, "none"
        return {}, None

    normalized = "low" if effort == "minimal" else ("medium" if effort in {"high", "xhigh"} else effort)
    if normalized not in allowed:
        return {}, None

    # Active reasoning level supported by the model/protocol.
    if dialect == "qwen":
        return {
            "enable_thinking": True,
            "chat_template_kwargs": {"enable_thinking": True},
        }, normalized
    return {}, normalized


def thinking_request_options(
    base_url: str,
    *,
    model_id: str = "",
    thinking_mode: str = "auto",
    thinking_protocol: str = "auto",
) -> dict[str, Any]:
    """Compatibility wrapper returning extra_body for legacy callers."""
    extra, _ = build_reasoning_request_options(
        base_url,
        model_id=model_id,
        thinking_protocol=thinking_protocol,
        reasoning_effort="off" if thinking_mode == "disabled" else "default",
        legacy_thinking_mode=thinking_mode,
    )
    return extra


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    session: str
    timeout_s: float = 180.0
    verify_tls: bool = True
    extra_headers: tuple[tuple[str, str], ...] = ()
    allow_empty_key: bool = False
    thinking_mode: str = "auto"
    thinking_protocol: str = "auto"
    context_window: int = 131_072
    max_output_tokens: int | None = None
    vision: str = "auto"
    provider_id: str | None = None
    connection_uid: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model and (self.api_key or self.allow_empty_key))

    @property
    def vision_enabled(self) -> bool:
        from app.models.capabilities import capabilities

        if self.vision == "on":
            return True
        if self.vision == "off":
            return False
        return bool(capabilities(self.model, self.base_url).get("vision"))

    def public(self) -> dict[str, Any]:
        """Safe to return from an API: never includes the key."""
        return {
            "capabilities": {"vision": self.vision_enabled},
            "configured": self.configured,
            "base_url": self.base_url,
            "model": self.model,
            "session": self.session,
            "temperature": DEFAULT_TEMPERATURE,
            "reasoning_effort": configured_reasoning_effort() or "default",
            "verify_tls": self.verify_tls,
            "timeout_s": self.timeout_s,
            "extra_headers": dict(self.extra_headers),
            "thinking_mode": self.thinking_mode,
            "thinking_protocol": self.thinking_protocol,
            "context_window": self.context_window,
            "max_output_tokens": self.max_output_tokens,
            "vision": self.vision,
            "provider_id": self.provider_id,
            "supported_reasoning_efforts": (
                supported_reasoning_efforts(self.model, self.thinking_protocol)
                if self.model
                else []
            ),
        }


def load_llm_config() -> LLMConfig:
    """Read optional environment-specified LLM config; stays unconfigured when unset."""
    from app.config import context_window_limit

    base_url, api_key, model, session = llm_env_values()
    env_configured = bool(base_url and model)
    return LLMConfig(
        base_url=base_url,
        api_key=api_key,
        model=model,
        session=session if session is not None else f"webvsp-{uuid.uuid4().hex[:12]}",
        timeout_s=llm_timeout_s_env(),
        verify_tls=llm_verify_tls_env(),
        allow_empty_key=env_configured,
        context_window=context_window_limit(),
    )


class ChatClient:
    def __init__(self, config: LLMConfig, recorder=None, transport: httpx.BaseTransport | None = None):
        self.config = config
        self.recorder = recorder
        self.transport = transport

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = 800,
        kind: str = "chat",
        reasoning_effort: str | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        if not self.config.configured:
            raise LLMError("no model provider configured")
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        extra_body, effort_param = build_reasoning_request_options(
            self.config.base_url,
            model_id=self.config.model,
            thinking_protocol=self.config.thinking_protocol,
            reasoning_effort=reasoning_effort,
            legacy_thinking_mode=self.config.thinking_mode,
        )
        if extra_body:
            body.update(extra_body)
        if effort_param is not None:
            body["reasoning_effort"] = effort_param
        url = httpx.URL(f"{self.config.base_url}/chat/completions")
        headers: dict[str, str] = {
            "content-type": "application/json",
            "user-agent": USER_AGENT,
        }
        if self.config.api_key:
            headers["authorization"] = f"Bearer {self.config.api_key}"
        if url.host and "opencode.ai" in url.host.lower():
            headers["x-opencode-session"] = self.config.session
        for key, value in self.config.extra_headers:
            headers[key] = value
        started = time.perf_counter()
        if cancel is not None and cancel.is_set():
            raise Cancelled("cancelled before dispatch")
        try:
            chunks: list[bytes] = []
            proxy = None if self.transport is not None else proxy_for(url.host)
            client_kwargs: dict[str, Any] = {
                "timeout": self.config.timeout_s,
                "transport": self.transport,
                "trust_env": False,
                "proxy": proxy,
            }
            if not self.config.verify_tls:
                client_kwargs["verify"] = False
            with httpx.Client(**client_kwargs) as client:
                with client.stream("POST", str(url), json=body, headers=headers) as response:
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
            failure = classify(error) or ProviderFailure(
                "PROVIDER_INVALID_RESPONSE", "The model provider returned an unusable response."
            )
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

    def json_object(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 1500,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Ask for a JSON object and parse it."""
        result = self.chat(messages, temperature=DEFAULT_TEMPERATURE, max_tokens=max_tokens, cancel=cancel)
        if not result["content"].strip() and result.get("finish_reason") == "length":
            result = self.chat(
                messages,
                temperature=DEFAULT_TEMPERATURE,
                max_tokens=min(max_tokens * 3, 6000),
                cancel=cancel,
            )
        text = result["content"].strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text.split("\n", 1)[1] if "\n" in text else text
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise LLMError(f"model did not return JSON: {text[:200]}") from error
