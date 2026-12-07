"""Health endpoints."""

from __future__ import annotations
from typing import Any
from fastapi import Request, WebSocket

from app.api.routers.native_export import probe_native_worker
from app.bootstrap import AppState
from fastapi import APIRouter


def build_router() -> APIRouter:
    router = APIRouter()

    def agent(request: Request | WebSocket) -> AppState:
        return request.app.state.agent

    @router.get("/api/agent/model")
    def agent_model(request: Request) -> dict[str, Any]:
        return agent(request).llm.config.public()

    @router.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        current: AppState = agent(request)
        return {
            "status": "ok",
            "home": str(current.settings.home),
            "database": str(current.settings.database_path),
            "host": current.hosts.available,
            "native_worker": probe_native_worker(),
            "storage": {
                "housekeeping": current.housekeeper.running,
                "last_housekeeping": current.housekeeper.last_result,
            },
        }

    return router
