"""OpenAI-compatible streaming, summary, and tool-probe requests for the Agent worker."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import wraps
from typing import Any

import httpx
from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    InternalServerError,
    RateLimitError,
)

from app.agent3.provider_config import resolve_context_budget
from app.compute.host import Cancelled
from app.models.client import LLMConfig, build_reasoning_request_options
from app.models.proxy import proxy_for
from app.models.reasoning import (
    DEFAULT_TEMPERATURE,
    configured_output_token_limit,
)

_CLIENTS_LOCK = threading.Lock()

_PROBE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "ping",
            "description": "Connectivity verification tool. Always call this tool with message='ok'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Short confirmation string, e.g. 'ok'."},
                },
                "required": ["message"],
            },
        },
    }
]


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
    def run(state, *args, token=None, run_id=None, timeout_s=None, **kwargs):
        async def requested():
            if token is not None and token.is_set():
                raise Cancelled("provider request cancelled before dispatch")
            loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            registration = (loop, task)
            if run_id:
                with _CLIENTS_LOCK:
                    state.__dict__.setdefault("a3clients", {})[run_id] = registration

            async def watch_stop():
                while not token.is_set():
                    await asyncio.sleep(0.05)
                if not task.cancelling():
                    task.cancel()

            watcher = asyncio.create_task(watch_stop()) if token is not None else None
            limit = timeout_s
            try:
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

        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(requested())
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    return run


def _build_openai_client(state: Any | None, config: LLMConfig | None = None) -> tuple[AsyncOpenAI, LLMConfig]:
    cfg = config if config is not None else state.llm.config
    target_url = httpx.URL(f"{cfg.base_url}/chat/completions")
    proxy = proxy_for(target_url.host)
    timeout_s = float(getattr(cfg, "timeout_s", None) or 180.0)
    timeout = httpx.Timeout(timeout_s, connect=min(15.0, timeout_s))
    extra_headers = dict(getattr(cfg, "extra_headers", ()) or ())
    has_custom_auth = any(k.lower() == "authorization" for k in extra_headers)

    async def _strip_placeholder_auth(request: httpx.Request) -> None:
        if not cfg.api_key and not has_custom_auth:
            request.headers.pop("authorization", None)

    http_kwargs: dict[str, Any] = {
        "timeout": timeout,
        "proxy": proxy,
        "trust_env": False,
    }
    if getattr(cfg, "verify_tls", True) is False:
        http_kwargs["verify"] = False
    if not cfg.api_key and not has_custom_auth:
        http_kwargs["event_hooks"] = {"request": [_strip_placeholder_auth]}
    http_client = httpx.AsyncClient(**http_kwargs)

    default_headers: dict[str, str] = {"user-agent": "webvsp-agent/0.5"}
    if target_url.host and "opencode.ai" in target_url.host.lower():
        default_headers["x-opencode-session"] = cfg.session
    default_headers.update(extra_headers)

    client = AsyncOpenAI(
        api_key=cfg.api_key or "not-required",
        base_url=cfg.base_url,
        http_client=http_client,
        max_retries=0,
        timeout=timeout,
        default_headers=default_headers,
    )
    return client, cfg


def build_chat_completion_kwargs(
    config: LLMConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str = "auto",
    reasoning_effort: str | None = None,
    stream: bool = True,
    output_limit: int | None = None,
    output_field: str = "max_completion_tokens",
    temperature: float | None = DEFAULT_TEMPERATURE,
) -> dict[str, Any]:
    """Unified Chat Completions request builder shared by agent runs and settings probe."""
    extra_body, effort_param = build_reasoning_request_options(
        config.base_url,
        model_id=config.model,
        thinking_protocol=getattr(config, "thinking_protocol", "auto"),
        reasoning_effort=reasoning_effort,
        legacy_thinking_mode=getattr(config, "thinking_mode", "auto"),
    )
    model_leaf = str(config.model or "").strip().lower().rsplit("/", 1)[-1]
    omit_temp = (
        model_leaf.startswith(("o1", "o3", "o4"))
        or (model_leaf.startswith(("gpt-5", "gpt-6")) and effort_param not in {None, "none"})
    )
    kwargs: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "stream": stream,
    }
    if stream:
        kwargs["stream_options"] = {"include_usage": True}
    if output_limit is not None:
        if output_field == "max_tokens":
            kwargs["max_tokens"] = output_limit
        else:
            kwargs["max_completion_tokens"] = output_limit
    if not omit_temp and temperature is not None:
        kwargs["temperature"] = temperature
    if extra_body:
        kwargs["extra_body"] = extra_body
    if effort_param is not None:
        kwargs["reasoning_effort"] = effort_param
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = tool_choice
    return kwargs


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


async def _consume_chat_stream(
    stream: Any,
    *,
    default_model: str,
    token: threading.Event | None = None,
    on_delta: Callable[[str, str], None] | None = None,
    progress: dict[str, Any] | None = None,
) -> tuple[ModelResponse, bool, bool, int]:
    """Shared SSE chunk consumer for both Agent turns and settings tool probe."""
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_buckets: dict[int, dict[str, Any]] = {}
    finish_reason: str | None = None
    usage: dict[str, int] = {}
    model_name = default_model
    state_ref = progress if progress is not None else {}
    state_ref.setdefault("yielded_any", False)
    state_ref.setdefault("streamed_draft", False)
    state_ref.setdefault("chunk_count", 0)

    async for chunk in stream:
        state_ref["chunk_count"] += 1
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
            state_ref["yielded_any"] = True
        if reason_piece:
            reasoning_parts.append(reason_piece)
            state_ref["yielded_any"] = True
        if (text_piece or reason_piece) and on_delta is not None:
            on_delta(text_piece, reason_piece)
            state_ref["streamed_draft"] = True

        raw_tcs = getattr(delta, "tool_calls", None) or []
        for tc in raw_tcs:
            state_ref["yielded_any"] = True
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

    response = ModelResponse(
        content="".join(content_parts),
        reasoning_content="".join(reasoning_parts),
        tool_calls=_assemble_tool_calls(tool_buckets),
        finish_reason=finish_reason,
        usage=usage,
        model=model_name,
    )
    return response, bool(state_ref["yielded_any"]), bool(state_ref["streamed_draft"]), int(state_ref["chunk_count"])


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


def probe_streaming_tool_call(
    config: LLMConfig,
    *,
    reasoning_effort: str | None = None,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    """Stage-2 settings probe reusing production streaming kwargs & SSE tool parser.

    Classifies into: `passed`, `tools_unverified`, `stream_error`, `tool_call_error`.
    """
    probe_cfg = replace(config, timeout_s=min(float(config.timeout_s or timeout_s), timeout_s))

    async def _run_probe() -> dict[str, Any]:
        client, cfg = _build_openai_client(None, probe_cfg)
        try:
            _, output_field = configured_output_token_limit()
            probe_limit = min(1024, resolve_context_budget(cfg.context_window, cfg.max_output_tokens).output_reserve)
            kwargs = build_chat_completion_kwargs(
                cfg,
                [{"role": "user", "content": "Call the ping tool with {\"message\": \"ok\"}."}],
                tools=_PROBE_TOOLS,
                tool_choice="auto",
                reasoning_effort=reasoning_effort,
                stream=True,
                output_limit=probe_limit,
                output_field=output_field,
                temperature=0.0,
            )
            stream = await client.chat.completions.create(**kwargs)
            resp, yielded_any, _, chunk_count = await _consume_chat_stream(
                stream,
                default_model=str(cfg.model or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "status": "stream_error",
                "tools_ok": False,
                "error_code": "STREAM_PROBE_FAILED",
                "detail": str(exc)[:300],
            }
        finally:
            await client.close()

        if chunk_count == 0 or (not yielded_any and not resp.tool_calls):
            return {
                "ok": False,
                "status": "stream_error",
                "tools_ok": False,
                "error_code": "EMPTY_STREAM",
                "detail": "流式接口未返回任何有效内容或工具调用分片（请确认网关支持 SSE stream=true）。",
            }

        if not resp.finish_reason:
            return {
                "ok": False,
                "status": "stream_error",
                "tools_ok": False,
                "error_code": "INCOMPLETE_STREAM",
                "detail": "流式响应未正常结束（缺少 finish_reason，连接可能提前中断）。",
            }

        if resp.tool_calls:
            valid_pings: list[dict[str, Any]] = []
            for call in resp.tool_calls:
                if call.get("parse_error"):
                    return {
                        "ok": False,
                        "status": "tool_call_error",
                        "tools_ok": False,
                        "error_code": "INVALID_TOOL_ARGUMENTS",
                        "detail": str(call["parse_error"]),
                    }
                call_name = str(call.get("name") or "").strip()
                if call_name != "ping":
                    names = ", ".join(c.get("name") or "<empty>" for c in resp.tool_calls)
                    return {
                        "ok": False,
                        "status": "tool_call_error",
                        "tools_ok": False,
                        "error_code": "UNEXPECTED_TOOL_CALL",
                        "detail": f"模型返回了异常工具调用: {names}",
                    }
                args = call.get("arguments")
                msg = args.get("message") if isinstance(args, dict) else None
                if not isinstance(msg, str) or not msg.strip():
                    return {
                        "ok": False,
                        "status": "tool_call_error",
                        "tools_ok": False,
                        "error_code": "INVALID_TOOL_ARGUMENTS",
                        "detail": f"ping 工具参数不符合 schema（缺少非空字符串字段 message）：{json.dumps(args, ensure_ascii=False)}",
                    }
                valid_pings.append(args)
            return {
                "ok": True,
                "status": "passed",
                "tools_ok": True,
                "error_code": None,
                "detail": f"流式对话与工具调用正常（ping: {json.dumps(valid_pings[0], ensure_ascii=False)}）",
            }

        # Valid streaming content returned, but the model answered in text without calling ping.
        return {
            "ok": True,
            "status": "tools_unverified",
            "tools_ok": False,
            "error_code": None,
            "detail": "基础对话与流式响应正常，但本次探测模型未触发工具调用（可重试或检查网关 tool-call 参数）。",
        }

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(asyncio.wait_for(_run_probe(), timeout=timeout_s + 2.0))
    except TimeoutError:
        return {
            "ok": False,
            "status": "stream_error",
            "tools_ok": False,
            "error_code": "STREAM_TIMEOUT",
            "detail": "流式工具探测超时。",
        }
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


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
    tool_choice: str = "auto",
    on_delta: Callable[[str, str], None] | None = None,
    max_retries: int | None = None,
    on_retry: Callable[[], None] | None = None,
    llm_config: LLMConfig | None = None,
) -> ModelResponse:
    """Execute one streaming chat completion turn with cancellation & retry safety."""
    if token is not None and token.is_set():
        raise Cancelled("cancelled before requesting the model")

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

    _, output_field = configured_output_token_limit()
    retries = _effective_max_retries(state, max_retries)

    attempt = 0
    while True:
        if token is not None and token.is_set():
            raise Cancelled("cancelled before model attempt")

        client, config = _build_openai_client(state, llm_config)
        budget = resolve_context_budget(
            getattr(config, "context_window", None),
            getattr(config, "max_output_tokens", None),
        )
        progress: dict[str, Any] = {"yielded_any": False, "streamed_draft": False, "chunk_count": 0}
        t0 = time.perf_counter()
        try:
            kwargs = build_chat_completion_kwargs(
                config,
                messages,
                tools=tools,
                tool_choice=tool_choice,
                reasoning_effort=reasoning_effort,
                stream=True,
                output_limit=budget.output_limit,
                output_field=output_field,
                temperature=DEFAULT_TEMPERATURE,
            )
            stream = await client.chat.completions.create(**kwargs)
            response, _, _, _ = await _consume_chat_stream(
                stream,
                default_model=str(config.model or ""),
                token=token,
                on_delta=on_delta,
                progress=progress,
            )
            _record_usage_call(
                state,
                project_id=project_id,
                kind="agent_v5",
                model=response.model,
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=True,
                usage=response.usage,
            )
            return response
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
            _record_usage_call(
                state,
                project_id=project_id,
                kind="agent_v5",
                model=config.model,
                latency_ms=(time.perf_counter() - t0) * 1000,
                ok=False,
                error=str(exc),
            )
            body_interrupted = isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError, httpx.ReadTimeout))
            streamed_draft = bool(progress["streamed_draft"])
            yielded_any = bool(progress["yielded_any"])
            retryable = (
                (body_interrupted and (not streamed_draft or on_retry is not None))
                or (not yielded_any and _retryable_error(exc, token))
            )
            if attempt < retries and retryable:
                if streamed_draft and on_retry is not None:
                    on_retry()
                attempt += 1
                await asyncio.sleep(min(4.0, 0.8 * (2 ** (attempt - 1))))
                continue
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
    llm_config: LLMConfig | None = None,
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

    retries = min(1, _effective_max_retries(state, None))
    attempt = 0
    while True:
        if token is not None and token.is_set():
            raise Cancelled("cancelled before compaction attempt")
        client, config = _build_openai_client(state, llm_config)
        t0 = time.perf_counter()
        try:
            _, output_field = configured_output_token_limit()
            budget = resolve_context_budget(
                getattr(config, "context_window", None),
                getattr(config, "max_output_tokens", None),
            )
            summary_limit = min(max_tokens, budget.output_limit or max_tokens, budget.output_reserve)
            model_leaf = str(config.model or "").strip().lower().rsplit("/", 1)[-1]
            # Minimize thinking during compaction so reasoning models emit summary text within budget.
            compact_effort = "low" if model_leaf.startswith(("o1", "o3", "o4")) else "off"
            kwargs = build_chat_completion_kwargs(
                config,
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                tools=None,
                reasoning_effort=compact_effort,
                stream=False,
                output_limit=summary_limit,
                output_field=output_field,
                temperature=0.0,
            )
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
