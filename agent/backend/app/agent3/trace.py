"""Project durable turn events into a step waterfall."""

from __future__ import annotations

from datetime import datetime

_SOLVERS = {"vsp_analyze"}
_TERMINAL = {"idle", "done", "completed", "failed", "paused", "cancelled", "stopped"}


def _number(value):
    return max(0, int(value)) if isinstance(value, (float, int)) else 0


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
        for step in turn["steps"]:
            summary["step_count"] += 1
            if step["kind"] == "llm":
                turn["llm_calls"] += 1
                summary["prompt_tokens"] += _number(step["context"].get("prompt_tokens"))
                summary["completion_tokens"] += _number(step["context"].get("completion_tokens"))
                summary["cached_tokens"] += _number(step["context"].get("cached_tokens"))
            elif step["kind"] == "solver":
                turn["solver_calls"] += 1
            elif step["kind"] == "tool":
                turn["tool_calls"] += 1
    if summary["prompt_tokens"] > 0:
        summary["cache_hit_rate"] = round(summary["cached_tokens"] / summary["prompt_tokens"], 3)
    return {"thread_id": thread_id, "summary": summary, "turns": turns}
