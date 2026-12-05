"""Agent memory endpoints."""
from __future__ import annotations
from app.agent3.routes.context import ctx
from typing import Any
from fastapi import APIRouter, HTTPException, Request
from app.agent3.models import MemoryItem

from app.agent3.routes.schemas import (
    ApprovalIn,
    MemoryIn, SafeSettingsRoute,
)
MAX_KNOWLEDGE_BYTES = 25 * 1024 * 1024
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
MAX_SKILL_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_SKILL_FILES = 500
MAX_ASSET_BYTES = 128 * 1024 * 1024


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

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
    def forget_memory(item_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.set_memory_status(item_id, "forgotten")
        return {"ok": True, "status": "forgotten"}

    @router.post("/memory/{item_id}/decide")
    def decide_memory(
        item_id: str, body: ApprovalIn, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        status = "approved" if body.approved else "rejected"
        edited = body.text.strip() if body.text is not None else None
        if body.approved and edited == "":
            raise HTTPException(status_code=422, detail={"code": "EMPTY_MEMORY", "message": "请输入记忆正文。"})
        store.decide_memory(item_id, status, edited if body.approved else None, body.kind if body.approved else None)
        return {"ok": True, "status": status}

    return router
