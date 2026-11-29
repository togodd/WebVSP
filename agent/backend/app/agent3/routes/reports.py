"""Agent reports endpoints."""

from __future__ import annotations
from typing import Any
from fastapi import APIRouter, HTTPException, Request

from app.agent3.routes.context import ctx


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/usage")
    def usage(project_id: str, request: Request) -> dict[str, Any]:
        """What the model cost: counts, tokens, latency percentiles, failures."""
        state, _ = ctx(request)
        calls = state.database.list_model_calls(project_id)
        latencies = sorted(
            call["latency_ms"] for call in calls if call.get("latency_ms")
        )
        by_kind: dict[str, dict[str, Any]] = {}
        for call in calls:
            kind = call.get("kind") or "chat"
            bucket = by_kind.setdefault(
                kind,
                {"calls": 0, "prompt": 0, "completion": 0, "errors": 0, "cost": 0.0},
            )
            bucket["calls"] += 1
            bucket["prompt"] += call.get("prompt_tokens") or 0
            bucket["completion"] += call.get("completion_tokens") or 0
            bucket["errors"] += 0 if call.get("ok") else 1
            bucket["cost"] += call.get("cost_usd") or 0.0

        def percentile(values: list[float], fraction: float) -> float | None:
            if not values:
                return None
            index = min(len(values) - 1, int(round(fraction * (len(values) - 1))))
            return round(values[index], 1)

        return {
            "calls": len(calls),
            "prompt_tokens": sum(call.get("prompt_tokens") or 0 for call in calls),
            "completion_tokens": sum(
                call.get("completion_tokens") or 0 for call in calls
            ),
            "errors": sum(1 for call in calls if not call.get("ok")),
            "cost": round(sum(call.get("cost_usd") or 0 for call in calls), 6),
            "latency_p50_ms": percentile(latencies, 0.5),
            "latency_p95_ms": percentile(latencies, 0.95),
            "by_kind": by_kind,
            "recent": calls[-10:],
            "last_prompt_tokens": next(
                (
                    call.get("prompt_tokens")
                    for call in reversed(calls)
                    if call.get("prompt_tokens")
                ),
                None,
            ),
            "context_budget": int(
                __import__("os").environ.get("WEBVSP_CONTEXT_TOKENS", "60000")
            ),
        }

    @router.get("/verifier")
    def verifier_state(project_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        from app.agent3 import verifier

        report = verifier.verify_project(state, project_id)
        verifier.save(store, report)
        return report.model_dump(mode="json")

    @router.post("/report")
    def build_report(project_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        from app.agent3.langchain_engine import LangChainRuntime
        from app.agent3.models import ToolCall
        from app.agent3.tools_impl import build_registry

        runtime = LangChainRuntime(state, store)
        runtime.registry = build_registry(runtime, project_id)

        result = runtime.registry.execute(
            ToolCall(name="report.build", arguments={}), ""
        )
        if not result.ok:
            raise HTTPException(status_code=422, detail=result.error or "report failed")
        return result.data

    return router
