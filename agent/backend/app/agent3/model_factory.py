"""Provider configuration, cancellable HTTP transport and streaming format adapters."""
from __future__ import annotations
from typing import Any
import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_openai import ChatOpenAI
from app.agent3.malformed_calls import (
    _STREAM_ARGUMENTS, complete_model_tool_calls,
)
from app.models.reasoning import (
    DEFAULT_TEMPERATURE, OutputTokenField, configured_output_token_limit, configured_reasoning_effort,
)


class _CancelStream(httpx.SyncByteStream):
    """Yield the response body, refusing to continue once the run is stopped."""

    def __init__(self, inner: Any, token: Any):
        self._inner = inner
        self._token = token

    def __iter__(self):
        for chunk in self._inner:
            if self._token is not None and self._token.is_set():
                from app.compute.host import Cancelled

                raise Cancelled("cancelled mid-stream")
            yield chunk

    def close(self) -> None:
        self._inner.close()


class _CancelTransport(httpx.BaseTransport):
    """Wrap the real transport so every response checks the run's cancel token."""

    def __init__(self, inner: httpx.BaseTransport, token: Any):
        self._inner = inner
        self._token = token

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self._token is not None and self._token.is_set():
            from app.compute.host import Cancelled
            raise Cancelled("cancelled before requesting the model")
        response = self._inner.handle_request(request)
        response.stream = _CancelStream(response.stream, self._token)
        return response

    def close(self) -> None:
        self._inner.close()


class _CompatStreamingModel(ChatOpenAI):
    """Support compatible Chat Completions providers."""

    output_token_field: OutputTokenField = "max_completion_tokens"

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if self.output_token_field == "max_tokens" and "max_completion_tokens" in payload:
            payload["max_tokens"] = payload.pop("max_completion_tokens")
        return payload

    def _generate_with_cache(self, *args, **kwargs):
        result = super()._generate_with_cache(*args, **kwargs)
        for generation in result.generations:
            if isinstance(generation.message, AIMessage):
                generation.message = complete_model_tool_calls(generation.message)
        return result

    def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class, base_generation_info):
        generation = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        choices = chunk.get("choices") or chunk.get("chunk", {}).get("choices", [])
        if generation and isinstance(generation.message, AIMessageChunk) and choices:
            delta = choices[0].get("delta") or {}
            if raw_calls := delta.get("tool_calls"):
                generation.message.additional_kwargs[_STREAM_ARGUMENTS] = raw_calls
            reasoning = delta.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                generation.message.additional_kwargs["reasoning_content"] = reasoning
        return generation


def _draft_parts(message: AIMessageChunk) -> tuple[str, str]:
    reasoning = message.additional_kwargs.get("reasoning_content")
    reasoning = reasoning if isinstance(reasoning, str) else ""
    if isinstance(message.content, str):
        return message.content, reasoning
    text_parts, reasoning_parts = [], []
    for block in message.content:
        if isinstance(block, str):
            text_parts.append(block)
        elif block.get("type") == "text" and isinstance(block.get("text"), str):
            text_parts.append(block["text"])
        elif block.get("type") in {"reasoning", "reasoning_content", "thinking"}:
            value = block.get("reasoning") or block.get("thinking") or block.get("text")
            if isinstance(value, str):
                reasoning_parts.append(value)
    return "".join(text_parts), reasoning or "".join(reasoning_parts)


def _to_langchain_model(state: Any, token: Any = None, run_id: str | None = None,
                        *, reasoning_effort: str | None = None) -> BaseChatModel:
    """The provider as a real LangChain chat model, so tool schemas reach the model.

    The OpenCode Go endpoint is OpenAI-compatible and supports function calling, so
    `ChatOpenAI` can bind our tools natively. The hand-written JSON-action protocol is
    not used here; the engine relies on LangChain's tool calling.
    """
    import os

    override = getattr(state, "a3llm_override", None)
    if override is not None:
        return override
    config = state.llm.config
    output_limit, output_field = configured_output_token_limit()
    os.environ.setdefault("OPENAI_API_KEY", config.api_key)
    # trust_env=False and an explicit proxy: a bracketed IPv6 in no_proxy makes httpx fail.
    from app.models.client import _proxy_for

    # A stopped run must not hang forever: the request deadline bounds it even when
    # closing the client cannot interrupt the stream immediately.
    proxy = _proxy_for(httpx.URL(f"{config.base_url}/chat/completions").host)
    inner = httpx.HTTPTransport(proxy=proxy) if proxy else httpx.HTTPTransport()
    http_client = httpx.Client(
        timeout=httpx.Timeout(180.0, connect=10.0),
        transport=_CancelTransport(inner, token),
        trust_env=False,
    )
    _register_client(state, http_client, run_id)
    effort = reasoning_effort if reasoning_effort is not None else configured_reasoning_effort()
    return _CompatStreamingModel(
        model=config.model,
        base_url=config.base_url,
        api_key=config.api_key,
        http_client=http_client,
        timeout=180.0,
        # A single slow response must not end a long design run; one retry is cheap
        # next to losing the whole task.
        max_retries=0,
        default_headers={"x-opencode-session": config.session, "user-agent": "webvsp-agent/0.1"},
        temperature=DEFAULT_TEMPERATURE,
        max_completion_tokens=output_limit,
        output_token_field=output_field,
        streaming=True,
        stream_usage=True,
        reasoning_effort=effort,
        # Do not let langchain-openai replace our httpx transport just to apply
        # socket options; it disables proxy auto-detection and breaks OpenCode Go
        # deployments behind an HTTP proxy.
        http_socket_options=(),
    )


def _register_client(state: Any, client: Any, run_id: str | None) -> None:
    """Index by the executing run, never by another worker's current run."""
    if run_id:
        state.__dict__.setdefault("a3clients", {})[run_id] = client


def cancel_run(state: Any, run_id: str) -> bool:
    """Abort an in-flight model request by closing its HTTP client."""
    clients = getattr(state, "a3clients", None) or {}
    client = clients.pop(run_id, None)
    if client is None:
        return False
    try:
        client.close()
        return True
    except Exception:  # noqa: BLE001 - closing is best effort
        return False
