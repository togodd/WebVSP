"""OpenAI-compatible streaming and summary requests for the synchronous Agent worker."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import wraps
from typing import Any

import httpx
from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)

from app.compute.host import Cancelled
from app.models.proxy import proxy_for
from app.models.reasoning import (
    DEFAULT_TEMPERATURE,
    configured_output_token_limit,
    configured_reasoning_effort,
)

_CLIENTS_LOCK = threading.Lock()


@dataclass
class ModelResponse:
    content: str = ""
    reasoning_content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""


def cancel_run(state: Any, run_id: str) -> bool:
    """Wake a provider operation from the thread that owns the stop request."""
    with _CLIENTS_LOCK:
        operation = getattr(state, "a3clients", {}).get(run_id)
    if operation is None:
        return False
    loop, task = operation
    def interrupt():
        if not task.cancelling():
            task.cancel()

    try:
        loop.call_soon_threadsafe(interrupt)
    except RuntimeError:  # The worker already closed its loop.
        return False
    return True


def _interruptible(operation):
    @wraps(operation)
    def run(state, *args, token=None, run_id=None, **kwargs):
        async def requested():
            if token is not None and token.is_set():
                raise Cancelled("provider request cancelled before dispatch")
            loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            registration = (loop, task)
            if run_id:
                with _CLIENTS_LOCK:
                    state.__dict__.setdefault("a3clients", {})[run_id] = registration

            stop = getattr(token, "parent", token)

            async def watch_stop():
                while not stop.is_set():
                    await asyncio.sleep(0.05)
                if not task.cancelling():
                    task.cancel()

            watcher = asyncio.create_task(watch_stop()) if stop is not None else None
            limit = token.remaining() if hasattr(token, "remaining") else None
            try:
                # The absolute window covers connect, headers, body, and retry delays.
                async with asyncio.timeout(limit):
                    result = await operation(state, *args, token=token, run_id=run_id, **kwargs)
                    if token is not None and token.is_set():
                        raise Cancelled("provider response arrived after cancellation")
                    return result
            except (asyncio.CancelledError, TimeoutError) as exc:
                raise Cancelled("provider operation interrupted") from exc
            finally:
                if run_id:
                    with _CLIENTS_LOCK:
                        if state.a3clients.get(run_id) is registration:
                            state.a3clients.pop(run_id, None)
                if watcher is not None:
                    watcher.cancel()
                    await asyncio.gather(watcher, return_exceptions=True)

        # The caller is a synchronous worker. Closing the loop after network cleanup
        # avoids waiting for an OS DNS lookup that may outlive the cancelled request.
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(requested())
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    return run


def _build_openai_client(state: Any) -> tuple[AsyncOpenAI, Any]:
    config = state.llm.config
    proxy = proxy_for(httpx.URL(f"{config.base_url}/chat/completions").host)
    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(180.0, connect=10.0),
        proxy=proxy,
        trust_env=False,
    )
    client = AsyncOpenAI(
        api_key=config.api_key or "not-required",
        base_url=config.base_url,
        http_client=http_client,
        max_retries=0,
        timeout=httpx.Timeout(180.0, connect=10.0),
        default_headers={
            "x-opencode-session": config.session,
            "user-agent": "webvsp-agent/0.5",
        },
    )
    return client, config


def _extract_usage(raw_usage: Any) -> dict[str, int]:
    if raw_usage is None:
        return {}
    if isinstance(raw_usage, dict):
        prompt = int(raw_usage.get("prompt_tokens") or raw_usage.get("input_tokens") or 0)
        completion = int(raw_usage.get("completion_tokens") or raw_usage.get("output_tokens") or 0)
        total = int(raw_usage.get("total_tokens") or (prompt + completion))
        p_details = raw_usage.get("prompt_tokens_details") or {}
        c_details = raw_usage.get("completion_tokens_details") or {}
        cached = int(p_details.get("cached_tokens") or raw_usage.get("prompt_cache_hit_tokens") or 0)
        reasoning = int(c_details.get("reasoning_tokens") or 0)
    else:
        prompt = int(getattr(raw_usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(raw_usage, "completion_tokens", 0) or 0)
        total = int(getattr(raw_usage, "total_tokens", 0) or (prompt + completion))
        p_details = getattr(raw_usage, "prompt_tokens_details", None)
        c_details = getattr(raw_usage, "completion_tokens_details", None)
        cached = int(
            (getattr(p_details, "cached_tokens", 0) if p_details is not None else 0)
            or getattr(raw_usage, "prompt_cache_hit_tokens", 0)
            or 0
        )
        reasoning = int(getattr(c_details, "reasoning_tokens", 0) if c_details is not None else 0)
    out = {"input_tokens": prompt, "output_tokens": completion, "total_tokens": total}
    if cached:
        out["cached_tokens"] = cached
    if reasoning:
        out["reasoning_tokens"] = reasoning
    return out


def _assemble_tool_calls(raw_buckets: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for idx in sorted(raw_buckets):
        entry = raw_buckets[idx]
        call_id = str(entry.get("id") or f"call_{idx}")
        name = str(entry.get("name") or "").strip()
        raw_args = "".join(entry.get("args_parts") or []).strip()
        parsed_args: dict[str, Any] = {}
        parse_error: str | None = None
        if raw_args:
            try:
                loaded = json.loads(raw_args)
                if isinstance(loaded, dict):
                    parsed_args = loaded
                else:
                    parse_error = f"Tool arguments must be a JSON object, got {type(loaded).__name__}."
            except ValueError as exc:
                parse_error = f"Malformed JSON tool arguments: {exc}"
        calls.append({
            "id": call_id,
            "name": name,
            "arguments": parsed_args,
            "raw_arguments": raw_args,
            "parse_error": parse_error,
        })
    return calls


def _retryable_error(error: BaseException, token: threading.Event | None) -> bool:
    if token is not None and token.is_set():
        return False
    if isinstance(error, Cancelled):
        return False
    if isinstance(error, (APIConnectionError, APITimeoutError, RateLimitError, InternalServerError)):
        return True
    status = getattr(error, "status_code", None)
    return isinstance(status, int) and status in {408, 429, 500, 502, 503, 504}


def _effective_max_retries(state: Any, explicit: int | None) -> int:
    if explicit is not None:
        return max(0, int(explicit))
    policy = str(getattr(state, "a3retry", "default") or "default").strip().lower()
    if policy == "never":
        return 0
    if policy == "always":
        return 3
    return 2


def _record_usage_call(
    state: Any,
    *,
    project_id: str | None,
    kind: str,
    model: str,
    latency_ms: float,
    ok: bool,
    usage: dict[str, int] | None = None,
    error: str | None = None,
) -> None:
    db = getattr(state, "database", None)
    if db is None or not hasattr(db, "save_model_call"):
        return
    u = usage or {}
    try:
        db.save_model_call(
            project_id,
            {
                "kind": kind,
                "model": model,
                "prompt_tokens": int(u.get("input_tokens") or 0),
                "completion_tokens": int(u.get("output_tokens") or 0),
                "cost_usd": 0.0,
                "latency_ms": round(latency_ms, 1),
                "ok": ok,
                "error": error[:400] if error else None,
            },
        )
    except Exception:  # noqa: BLE001 - telemetry must never break agent turns
        pass


@_interruptible
async def stream_chat_completion(
    state: Any,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    *,
    token: threading.Event | None = None,
    run_id: str | None = None,
    project_id: str | None = None,
    reasoning_effort: str | None = None,
    temperature_override: float | None = None,
    frequency_penalty: float | None = None,
    presence_penalty: float | None = None,
    tool_choice: str = "auto",
    on_delta: Callable[[str, str], None] | None = None,
    max_retries: int | None = None,
) -> ModelResponse:
    """Execute one streaming chat completion turn with cancellation & retry safety."""
    if token is not None and token.is_set():
        raise Cancelled("cancelled before requesting the model")

    # Test hook for deterministic provider-free replay/E2E tests.
    override = getattr(state, "a3native_client_override", None)
    if callable(override):
        t0 = time.perf_counter()
        res = override(messages=messages, tools=tools, on_delta=on_delta, token=token)
        _record_usage_call(
            state,
            project_id=project_id,
            kind="agent_v5",
            model=str(getattr(res, "model", "") or "mock"),
            latency_ms=(time.perf_counter() - t0) * 1000,
            ok=True,
            usage=getattr(res, "usage", None),
        )
        return res

    output_limit, output_field = configured_output_token_limit()
    effort = reasoning_effort if reasoning_effort is not None else configured_reasoning_effort()
    retries = _effective_max_retries(state, max_retries)

    attempt = 0
    allow_penalties = True
    while True:
        if token is not None and token.is_set():
            raise Cancelled("cancelled before model attempt")

        client, config = _build_openai_client(state)
        yielded_any = False
        t0 = time.perf_counter()
        try:
            model_leaf = str(config.model or "").strip().lower().rsplit("/", 1)[-1]
            omit_temp = (
                model_leaf.startswith(("o1", "o3", "o4"))
                or (model_leaf.startswith("gpt-5") and effort != "none")
            )
            supports_penalties = allow_penalties and not (
                omit_temp
                or model_leaf.startswith(("claude", "gpt-5", "o1", "o3", "o4", "gemini"))
            )
            kwargs: dict[str, Any] = {
                "model": config.model,
                "messages": messages,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if output_limit is not None:
                if output_field == "max_tokens":
                    kwargs["max_tokens"] = output_limit
                else:
                    kwargs["max_completion_tokens"] = output_limit
            if not omit_temp:
                kwargs["temperature"] = (
                    float(temperature_override) if temperature_override is not None else DEFAULT_TEMPERATURE
                )
            if supports_penalties:
                if frequency_penalty is not None:
                    kwargs["frequency_penalty"] = float(frequency_penalty)
                if presence_penalty is not None:
                    kwargs["presence_penalty"] = float(presence_penalty)
            if effort is not None:
                kwargs["reasoning_effort"] = effort
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = tool_choice

            content_parts: list[str] = []
            reasoning_parts: list[str] = []
            tool_buckets: dict[int, dict[str, Any]] = {}
            finish_reason: str | None = None
            usage: dict[str, int] = {}
            model_name = str(config.model or "")

            stream = await client.chat.completions.create(**kwargs)
            async for chunk in stream:
                if token is not None and token.is_set():
                    raise Cancelled("cancelled mid-stream")
                if getattr(chunk, "model", None):
                    model_name = str(chunk.model)
                if getattr(chunk, "usage", None) is not None:
                    usage = _extract_usage(chunk.usage)
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice = choices[0]
                if getattr(choice, "finish_reason", None):
                    finish_reason = str(choice.finish_reason)
                delta = getattr(choice, "delta", None)
                if delta is None:
                    continue

                text_piece = getattr(delta, "content", None) or ""
                reason_piece = getattr(delta, "reasoning_content", None) or ""
                if not reason_piece and hasattr(delta, "model_extra") and isinstance(delta.model_extra, dict):
                    rc = delta.model_extra.get("reasoning_content") or delta.model_extra.get("reasoning")
                    if isinstance(rc, str):
                        reason_piece = rc

                if text_piece:
                    content_parts.append(text_piece)
                    yielded_any = True
                if reason_piece:
                    reasoning_parts.append(reason_piece)
                    yielded_any = True
                if (text_piece or reason_piece) and on_delta is not None:
                    on_delta(text_piece, reason_piece)

                raw_tcs = getattr(delta, "tool_calls", None) or []
                for tc in raw_tcs:
                    yielded_any = True
                    raw_idx = getattr(tc, "index", None)
                    idx = int(raw_idx) if raw_idx is not None else (max(tool_buckets) if tool_buckets else 0)
                    tc_id = getattr(tc, "id", None)
                    existing = tool_buckets.get(idx)
                    if tc_id and existing is not None and existing.get("id") and existing["id"] != str(tc_id):
                        idx = max(tool_buckets) + 1
                    bucket = tool_buckets.setdefault(idx, {"id": "", "name": "", "args_parts": []})
                    if tc_id:
                        bucket["id"] = str(tc_id)
                    fn = getattr(tc, "function", None)
                    if fn is not None:
                        fn_name = getattr(fn, "name", None)
                        if fn_name:
                            bucket["name"] += str(fn_name)
                        fn_args = getattr(fn, "arguments", None)
                        if fn_args:
                            bucket["args_parts"].append(str(fn_args))

            _record_usage_call(
                state,
                project_id=project_id,
                kind="agent_v5",
                model=model_name,
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=True,
                usage=usage,
            )
            return ModelResponse(
                content="".join(content_parts),
                reasoning_content="".join(reasoning_parts),
                tool_calls=_assemble_tool_calls(tool_buckets),
                finish_reason=finish_reason,
                usage=usage,
                model=model_name,
            )
        except RuntimeError as exc:
            if "client has been closed" in str(exc) and token is not None and token.is_set():
                raise Cancelled("cancelled mid-stream") from exc
            _record_usage_call(
                state,
                project_id=project_id,
                kind="agent_v5",
                model=config.model,
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=False,
                error=str(exc),
            )
            raise
        except Exception as exc:  # noqa: BLE001
            if token is not None and token.is_set():
                raise Cancelled("cancelled during model call") from exc
            if (
                not yielded_any
                and allow_penalties
                and (frequency_penalty is not None or presence_penalty is not None)
                and isinstance(exc, BadRequestError)
                and any(k in str(exc).lower() for k in ("frequency_penalty", "presence_penalty"))
            ):
                allow_penalties = False
                continue
            if not yielded_any and attempt < retries and _retryable_error(exc, token):
                attempt += 1
                backoff = min(4.0, 0.8 * (2 ** (attempt - 1)))
                await asyncio.sleep(backoff)
                continue
            _record_usage_call(
                state,
                project_id=project_id,
                kind="agent_v5",
                model=config.model,
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=False,
                error=str(exc),
            )
            raise
        finally:
            await client.close()


@_interruptible
async def complete_text(
    state: Any,
    system_prompt: str,
    user_prompt: str,
    *,
    token: threading.Event | None = None,
    run_id: str | None = None,
    project_id: str | None = None,
    max_tokens: int = 1200,
) -> str:
    """Bounded non-tool completion for Level-2 history compaction summaries."""
    if token is not None and token.is_set():
        raise Cancelled("cancelled before compaction")
    override = getattr(state, "a3native_client_override", None)
    if callable(override):
        res = override(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            tools=None,
            on_delta=None,
            token=token,
        )
        return res.content

    effort = configured_reasoning_effort()
    retries = min(1, _effective_max_retries(state, None))
    attempt = 0
    while True:
        if token is not None and token.is_set():
            raise Cancelled("cancelled before compaction attempt")
        client, config = _build_openai_client(state)
        t0 = time.perf_counter()
        try:
            _, output_field = configured_output_token_limit()
            model_leaf = str(config.model or "").strip().lower().rsplit("/", 1)[-1]
            omit_temp = model_leaf.startswith(("o1", "o3", "o4", "gpt-5"))
            kwargs: dict[str, Any] = {
                "model": config.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "stream": False,
            }
            if not omit_temp:
                kwargs["temperature"] = 0.0
            # Minimize/disable reasoning on compaction summaries so reasoning models don't exhaust max_tokens before emitting text.
            if effort is not None:
                kwargs["reasoning_effort"] = (
                    "low" if model_leaf.startswith(("o1", "o3", "o4")) else "none"
                )
            if output_field == "max_tokens":
                kwargs["max_tokens"] = max_tokens
            else:
                kwargs["max_completion_tokens"] = max_tokens
            resp = await client.chat.completions.create(**kwargs)
            usage = _extract_usage(getattr(resp, "usage", None))
            _record_usage_call(
                state,
                project_id=project_id,
                kind="compaction",
                model=str(getattr(resp, "model", None) or config.model),
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=True,
                usage=usage,
            )
            choices = getattr(resp, "choices", None) or []
            if not choices:
                return ""
            msg = getattr(choices[0], "message", None)
            return str(getattr(msg, "content", "") or "")
        except RuntimeError as exc:
            if "client has been closed" in str(exc) and token is not None and token.is_set():
                raise Cancelled("cancelled during compaction") from exc
            _record_usage_call(
                state,
                project_id=project_id,
                kind="compaction",
                model=config.model,
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=False,
                error=str(exc),
            )
            raise
        except Exception as exc:  # noqa: BLE001
            if token is not None and token.is_set():
                raise Cancelled("cancelled during compaction") from exc
            if attempt < retries and _retryable_error(exc, token):
                attempt += 1
                await asyncio.sleep(1.0)
                continue
            _record_usage_call(
                state,
                project_id=project_id,
                kind="compaction",
                model=config.model,
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=False,
                error=str(exc),
            )
            raise
        finally:
            await client.close()
