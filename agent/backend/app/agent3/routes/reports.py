"""Agent reports endpoints."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app.agent3.routes.context import ctx
from app.config import context_window_limit


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/usage")
    def usage(project_id: str, request: Request, thread_id: str | None = None) -> dict[str, Any]:
        """Project cumulative model cost + strictly thread-scoped context occupancy."""
        state, store = ctx(request)
        from app.agent3.context_assembler import estimate_tokens
        from app.agent3.provider_config import resolve_thread_binding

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

        if thread_id:
            thread = store.get_thread(thread_id)
            cfg, _, _ = resolve_thread_binding(state, store, thread) if thread is not None else (None, None, None)
            budget_window = (
                cfg.context_window
                if cfg is not None
                else (state.llm.config.context_window if state.llm.config.configured else context_window_limit())
            )
            thread_last_prompt = (
                store.latest_thread_prompt_tokens(
                    thread_id,
                    expected_model=cfg.model if cfg is not None else None,
                    expected_provider_id=cfg.provider_id if cfg is not None else None,
                    expected_connection_uid=cfg.connection_uid if cfg is not None else None,
                )
                if thread is not None
                else 0
            )
            rows = store.list_messages_since_summary(thread_id) if thread is not None else []
            est_tokens = estimate_tokens(rows, last_prompt_tokens=0) if rows else 0
            last_prompt: int | None = thread_last_prompt
        else:
            budget_window = (
                state.llm.config.context_window
                if state.llm.config.configured
                else context_window_limit()
            )
            last_prompt = next(
                (
                    call.get("prompt_tokens")
                    for call in reversed(calls)
                    if call.get("prompt_tokens")
                ),
                None,
            )
            est_tokens = 0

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
            "last_prompt_tokens": last_prompt,
            "estimated_prompt_tokens": est_tokens,
            "context_budget": budget_window,
        }

    @router.post("/report")
    def build_report(project_id: str, request: Request) -> dict[str, Any]:
        """Build the project report from its newest completed sweep evidence."""
        state, _ = ctx(request)
        from app.agent3.design.common import ScopeError
        from app.agent3.design.live_contracts import ReportBuild
        from app.agent3.design.tools import DesignTools
        from app.agent3.evidence import project_sweeps

        sweep = next(project_sweeps(state, project_id), None)
        if sweep is None:
            raise HTTPException(
                status_code=422,
                detail="No completed sweep evidence is available for a report.",
            )
        tools = DesignTools(None, SimpleNamespace(state=state), project_id)
        try:
            result = tools.build_report(ReportBuild(evidence_refs=[sweep[0].id], format="html"), include_historical=True)
        except ScopeError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if not result.ok:
            raise HTTPException(status_code=422, detail=result.error or "report failed")
        data = result.data or {}
        return {
            "html_artifact_id": data.get("artifact_ref"),
            "pdf_artifact_id": None,
            "verified": bool(data.get("verified")),
        }

    @router.get("/projects/{project_id}/review-package")
    def export_review_package(project_id: str, request: Request) -> Response:
        """Export a zero-recomputation Design Review Engineering Package (.zip)."""
        state, _ = ctx(request)
        from app.agent3.review_package import build_review_package

        try:
            zip_bytes, filename, pkg_sha = build_review_package(state, project_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Review-Package-Sha256": pkg_sha,
            },
        )

    return router
