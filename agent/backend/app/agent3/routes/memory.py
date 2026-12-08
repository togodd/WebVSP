"""Agent memory endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.agent3.models import MemoryItem
from app.agent3.routes.context import ctx
from app.agent3.routes.schemas import ApprovalIn, MemoryIn, SafeSettingsRoute


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    def _require_project_match(store, item_id: str, project_id: str | None) -> None:
        if project_id is None:
            return
        with store._connect() as connection:
            row = connection.execute(
                "SELECT project_id FROM a3_memory WHERE id = ?", (item_id,)
            ).fetchone()
        if row is None or row["project_id"] != project_id:
            raise HTTPException(status_code=404, detail="memory item not found in project")

    @router.post("/memory")
    def propose_memory(body: MemoryIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        item = MemoryItem(
            project_id=body.project_id,
            kind=body.kind,
            text=body.text,
            status="approved" if body.auto_approve else "proposed",
        )
        return store.save_memory(item).model_dump(mode="json")

    @router.get("/memory")
    def list_memory(
        project_id: str, request: Request, status: str | None = None
    ) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return [
            item.model_dump(mode="json")
            for item in store.list_memory(project_id, status)
        ]

    @router.post("/memory/{item_id}/forget")
    def forget_memory(
        item_id: str, request: Request, project_id: str | None = None
    ) -> dict[str, Any]:
        _, store = ctx(request)
        _require_project_match(store, item_id, project_id)
        store.set_memory_status(item_id, "forgotten")
        return {"ok": True, "status": "forgotten"}

    @router.post("/memory/{item_id}/decide")
    def decide_memory(
        item_id: str, body: ApprovalIn, request: Request, project_id: str | None = None
    ) -> dict[str, Any]:
        _, store = ctx(request)
        _require_project_match(store, item_id, project_id)
        status = "approved" if body.approved else "rejected"
        edited = body.text.strip() if body.text is not None else None
        if body.approved and edited == "":
            raise HTTPException(status_code=422, detail={"code": "EMPTY_MEMORY", "message": "请输入记忆正文。"})
        store.decide_memory(item_id, status, edited if body.approved else None, body.kind if body.approved else None)
        return {"ok": True, "status": status}

    return router
