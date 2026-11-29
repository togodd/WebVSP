"""Tasks endpoints."""

from __future__ import annotations
from typing import Any
from fastapi import HTTPException, Request, WebSocket

from app.bootstrap import AppState
from fastapi import APIRouter


def build_router() -> APIRouter:
    router = APIRouter()

    def agent(request: Request | WebSocket) -> AppState:
        return request.app.state.agent

    @router.get("/api/tasks/{task_id}")
    def get_task(task_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        task = current.database.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        return {
            "task": task.model_dump(mode="json"),
            "events": [
                event.model_dump(mode="json")
                for event in current.database.list_task_events(task_id)
            ],
        }

    @router.post("/api/tasks/{task_id}/cancel")
    def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        task = current.runner.cancel(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        return task.model_dump(mode="json")

    return router
