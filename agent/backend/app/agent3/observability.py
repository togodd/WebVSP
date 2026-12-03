"""Bounded, optional LangSmith telemetry; never participates in effect decisions."""
from __future__ import annotations

import functools
import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langsmith import Client, get_current_run_tree, trace, tracing_context
from app.models.reasoning import configured_reasoning_effort

_LOG = logging.getLogger(__name__)
_CLIENT: Client | None = None
active_tool_call: ContextVar[tuple[str | None, str | None]] = ContextVar(
    "webvsp_active_tool_call", default=(None, None)
)
_PRIVATE = {"api_key", "authorization", "password", "token", "base64", "bytes", "meshes", "image_url", "data_url"}


def enabled() -> bool:
    # Explicit false wins, including over the historical LangChain alias.
    value = os.getenv("LANGSMITH_TRACING", os.getenv("LANGCHAIN_TRACING_V2", "false"))
    return value.strip().lower() in {"true", "1"}


def bounded(value: Any, depth: int = 0) -> Any:
    """Client-side transform: retain identifiers, scalar evidence and bounded samples."""
    if depth > 12:
        return "[depth limit]"
    if isinstance(value, dict):
        return {str(k): ("[redacted]" if (str(k).lower() in _PRIVATE or "base64" in str(k).lower()) else bounded(v, depth + 1))
                for k, v in list(value.items())[:100]}
    if isinstance(value, (list, tuple)):
        rows = [bounded(v, depth + 1) for v in value[:40]]
        if len(value) > 40:
            rows.append({"omitted_items": len(value) - 40})
        return rows
    if isinstance(value, str):
        if value.startswith("{\""):
            try:
                import json
                return bounded(json.loads(value), depth + 1)
            except ValueError:
                pass
        if value.startswith("data:"):
            return "[attachment omitted]"
        return value if len(value) <= 6000 else value[:6000] + " [text omitted]"
    if isinstance(value, (bytes, bytearray)):
        return {"byte_count": len(value)}
    return value


def client() -> Client:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = Client(hide_inputs=bounded, hide_outputs=bounded, timeout_ms=8000)
    return _CLIENT


def metadata(owner, thread, run) -> dict:
    config = getattr(getattr(owner.state, "llm", None), "config", None)
    variant = os.getenv("WEBVSP_AGENT_VARIANT", "platform-v4")
    effort = configured_reasoning_effort()
    return {"session_id": thread.id, "thread_id": thread.id, "project_id": thread.project_id,
            "webvsp_run_id": run.id, "prompt_version": variant, "toolset_version": variant,
            "model": getattr(config, "model", "unknown"),
            "reasoning_effort": effort or "provider_default",
            "case_id": os.getenv("WEBVSP_EVAL_CASE_ID", "") or (thread.title.split()[0] if os.getenv("WEBVSP_LANGSMITH_EVAL_RUN_ID") else ""),
            "eval_run_id": os.getenv("WEBVSP_LANGSMITH_EVAL_RUN_ID", "")}


@contextmanager
def span(name: str, *, meta: dict | None = None, parent: dict | None = None):
    """Do not let telemetry setup/flush failures replay or mask a native operation."""
    context = manager = active = None
    if enabled():
        try:
            context = tracing_context(client=client(), enabled=True, parent=parent) if parent else tracing_context(client=client(), enabled=True)
            context.__enter__()
            inherited = dict((get_current_run_tree().extra or {}).get("metadata", {})) if get_current_run_tree() else {}
            manager = trace(name, run_type="chain", inputs={}, metadata={**inherited, **(meta or {})})
            active = manager.__enter__()
        except Exception:
            _LOG.warning("LangSmith span initialization failed (%s)", name)
    try:
        yield active
    except BaseException as error:
        if active:
            try:
                active.end(error=type(error).__name__)
            except Exception:
                pass
        raise
    finally:
        for cm in (manager, context):
            if cm:
                try:
                    cm.__exit__(None, None, None)
                except Exception:
                    _LOG.warning("LangSmith span finalization failed (%s)", name)


def annotate(active, *, meta: dict | None = None, outputs: dict | None = None) -> None:
    if active is None:
        return
    try:
        if meta:
            active.add_metadata(bounded(meta))
        if outputs is not None:
            active.end(outputs=bounded(outputs))
    except Exception:
        _LOG.warning("LangSmith annotation failed")


def trace_origin() -> dict:
    if not enabled():
        return {}
    try:
        current = get_current_run_tree()
        return {"headers": current.to_headers()} if current else {}
    except Exception:
        return {}


def traced_turn(func):
    @functools.wraps(func)
    def wrapped(owner, agent, thread, run, inputs, config):
        meta = metadata(owner, thread, run)
        cfg = {**config, "run_name": "webvsp.agent3.batch", "metadata": {**config.get("metadata", {}), **meta},
               "tags": ["webvsp-agent3", "browser-bound" if getattr(owner, "_browser_binding", False) else "unbound",
                        f"variant:{meta['prompt_version']}", f"model:{meta['model']}"]}
        # Explicitly disable native automatic tracing when the deployment opted out.
        with tracing_context(enabled=enabled()):
            with span("webvsp.agent3.execution", meta=meta):
                return func(owner, agent, thread, run, inputs, cfg)
    return wrapped


@contextmanager
def _bind_tool_call(call):
    token = active_tool_call.set((call.get("id"), call.get("name")))
    try:
        yield
    finally:
        active_tool_call.reset(token)


class TraceMiddleware(AgentMiddleware):
    """Join native tool spans, browser RPCs and background solver collections."""

    def wrap_tool_call(self, request, handler):
        call = request.tool_call
        with _bind_tool_call(call), span("webvsp.tool.dispatch", meta={"call_id": call.get("id"), "tool": call.get("name"),
                                                "span_role": "tool_dispatch"}) as active:
            result = handler(request)
            artifact = getattr(result, "artifact", None) or {}
            actual_tool = artifact.get("tool") or call.get("name")
            data = artifact.get("data")
            if active:
                fields = {k: v for k, v in (data.items() if isinstance(data, dict) else [])
                          if k in {"name", "version", "section", "loaded_sections", "artifact_id", "run_id", "snapshot_sha256"}}
                fields.update(model_tool=call.get("name"),actual_tool=actual_tool)
                if actual_tool in {"kb_search","kb.search"} and isinstance(data, dict):
                    hits = data.get("results") or []
                    scores = [(h.get("metadata") or {}).get("score") for h in hits if isinstance(h, dict)]
                    scores = [n for n in scores if isinstance(n, (int, float))]
                    fields.update(retrieved_count=len(hits), retrieval_backend=os.getenv("WEBVSP_EMBED_PROVIDER", "configured"),
                                  min_score=min(scores) if scores else None, max_score=max(scores) if scores else None)
                if actual_tool in {"skill_load","skill.load"} and isinstance(data, dict):
                    fields.update(digest=data.get("digest"), section=data.get("section"), body_chars=len(data.get("body") or ""))
                annotate(active, meta=fields, outputs={"ok": artifact.get("ok")})
            return result
