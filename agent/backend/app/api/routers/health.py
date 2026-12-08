"""Health endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import agent_state
from app.compute.native_executor import probe_native_worker


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/agent/model")
    def agent_model(request: Request) -> dict[str, Any]:
        return agent_state(request).llm.config.public()

    @router.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        current = agent_state(request)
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
