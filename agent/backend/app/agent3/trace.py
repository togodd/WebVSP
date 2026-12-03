"""Project durable turn events into a step waterfall."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime

from langchain.agents.middleware import AgentMiddleware

_SOLVERS = {"vsp_analyze", "vsp_trim", "vsp_study", "analysis_run", "vspaero_run"}
_TERMINAL = {"idle", "done", "completed", "failed", "paused", "cancelled", "stopped"}


def _number(value):
    return max(0, int(value)) if isinstance(value, (float, int)) else 0


def usage_for(message):
    usage = getattr(message, "usage_metadata", None) or {}
    response = getattr(message, "response_metadata", None) or {}
    raw = response.get("token_usage") or response.get("usage") or {}
    return {
        "prompt_tokens": _number(usage.get("input_tokens") or raw.get("prompt_tokens")),
        "completion_tokens": _number(usage.get("output_tokens") or raw.get("completion_tokens")),
        "cached_tokens": _number((usage.get("input_token_details") or {}).get("cache_read")
                                 or (raw.get("prompt_tokens_details") or {}).get("cached_tokens")
                                 or raw.get("prompt_cache_hit_tokens")),
        "reasoning_tokens": _number((usage.get("output_token_details") or {}).get("reasoning")
                                    or (raw.get("completion_tokens_details") or {}).get("reasoning_tokens")),
    }


class TraceStepMiddleware(AgentMiddleware):
    def __init__(self, store, thread_id, run_id):
        self.store, self.thread_id, self.run_id = store, thread_id, run_id

    def wrap_model_call(self, request, handler):
        started = time.monotonic()
        payload = {"title": getattr(request.model, "model_name", None) or "LLM", "status": "error"}
        try:
            response = handler(request)
            payload["status"] = "ok"
            for message in getattr(response, "result", ()) or ():
                for key, value in usage_for(message).items():
                    payload[key] = payload.get(key, 0) + value
            return response
        finally:
            payload["duration_ms"] = round((time.monotonic() - started) * 1000)
            try:
                self.store.append_event(self.thread_id, "model_step", payload, self.run_id)
            except (OSError, ValueError, KeyError, sqlite3.Error):
                pass


def _elapsed(started: datetime, finished: datetime) -> int:
    return max(0, round((finished - started).total_seconds() * 1000))


def build_thread_trace(store, thread_id: str) -> dict:
    turns = []
    current = None
    pending: dict = {}
    cursor = 0
    while batch := store.list_events(thread_id, after=cursor, limit=250):
        for event in batch:
            payload = event.payload
            if event.type == "user_message":
                started_at = event.created_at
                current = {
                    "index": len(turns) + 1, "run_id": event.run_id, "user_text": payload.get("text", ""),
                    "started_at": started_at.isoformat(), "duration_ms": 0,
                    "llm_calls": 0, "tool_calls": 0, "solver_calls": 0, "steps": [],
                }
                turns.append(current)
                pending.clear()
                ended = False
            if current is None or event.type == "memory_proposed":
                continue
            if not ended:
                current["duration_ms"] = _elapsed(started_at, event.created_at)
                ended = event.type == "run_state" and payload.get("status") in _TERMINAL
            kind = {
                "model_step": "llm", "tool_call": "tool", "tool_result": "tool", "error": "error",
                "approval_requested": "guard", "approval_decided": "guard",
            }.get(event.type)
            if not kind:
                continue
            tool = payload.get("tool")
            if kind == "tool" and tool in _SOLVERS:
                kind = "solver"
            key = (event.run_id, payload.get("call_id"))
            step = {
                "id": f"{thread_id}:{event.seq}", "seq": event.seq, "kind": kind,
                "title": payload.get("title") or tool or event.type.replace("_", " "), "tool": tool,
                "status": payload.get("status") or ("error" if kind == "error" or payload.get("ok") is False
                           else "running" if event.type == "tool_call" else "ok"),
                "duration_ms": _number(payload.get("duration_ms")),
                "tokens": _number(payload.get("prompt_tokens")) + _number(payload.get("completion_tokens")),
                "cached_tokens": _number(payload.get("cached_tokens")),
                "input": payload.get("input", payload.get("args")),
                "output": payload.get("output", payload.get("data", payload.get("summary"))),
                "context": payload,
            }
            if key[1] and event.type == "tool_result" and key in pending:
                call, started = pending.pop(key)
                if payload.get("duration_ms") is None:
                    step["duration_ms"] = _elapsed(started, event.created_at)
                call.update({**step, "seq": call["seq"], "id": call["id"], "input": call["input"],
                             "context": {**call["context"], **payload, "result_seq": event.seq}})
            else:
                current["steps"].append(step)
                if key[1] and event.type == "tool_call":
                    pending[key] = (step, event.created_at)
        cursor = batch[-1].seq
    summary = {"total_duration_ms": 0, "turn_count": len(turns), "step_count": 0,
               "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "cache_hit_rate": 0.0}
    for turn in turns:
        summary["total_duration_ms"] += turn["duration_ms"]
        summary["step_count"] += len(turn["steps"])
        for step in turn["steps"]:
            kind = step["kind"]
            turn["llm_calls"] += kind == "llm"
            turn["tool_calls"] += kind in {"tool", "solver"}
            turn["solver_calls"] += kind == "solver"
            if kind == "llm":
                summary["prompt_tokens"] += _number(step["context"].get("prompt_tokens"))
                summary["completion_tokens"] += _number(step["context"].get("completion_tokens"))
                summary["cached_tokens"] += step["cached_tokens"]
    if summary["prompt_tokens"]:
        summary["cache_hit_rate"] = min(1, summary["cached_tokens"] / summary["prompt_tokens"])
    return {"thread_id": thread_id, "last_seq": cursor, "turns": turns, "summary": summary}
