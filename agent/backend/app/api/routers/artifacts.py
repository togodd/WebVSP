"""Artifacts endpoints."""

from __future__ import annotations
import json
from typing import Any
from fastapi import HTTPException, Request, WebSocket

from app.bootstrap import AppState
from fastapi import APIRouter


def build_router() -> APIRouter:
    router = APIRouter()

    def agent(request: Request | WebSocket) -> AppState:
        return request.app.state.agent

    @router.get("/api/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        data = current.artifacts.read_bytes(artifact.content_hash)
        try:
            return {
                "artifact": artifact.model_dump(mode="json"),
                "data": json.loads(data),
            }
        except json.JSONDecodeError:
            return {
                "artifact": artifact.model_dump(mode="json"),
                "data": None,
                "size": len(data),
            }

    @router.get("/api/artifacts/{artifact_id}/raw")
    def artifact_raw(artifact_id: str, request: Request):
        current = agent(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        from fastapi.responses import Response

        media = {
            "report_pdf": "application/pdf",
            "design_package": "application/zip",
            "geometry_vsp3": "application/octet-stream",
        }.get(artifact.type, "text/html; charset=utf-8")
        extension = {
            "report_pdf": "pdf",
            "design_package": "zip",
            "geometry_vsp3": "vsp3",
        }.get(artifact.type, "html")
        return Response(
            content=current.artifacts.read_bytes(artifact.content_hash),
            media_type=media,
            headers={
                "content-disposition": f'inline; filename="{artifact_id}.{extension}"'
            },
        )

    @router.get("/api/projects/{project_id}/artifacts")
    def list_artifacts(project_id: str, request: Request) -> list[dict[str, Any]]:
        current = agent(request)
        return [
            artifact.model_dump(mode="json")
            for artifact in current.database.list_artifacts(project_id)
        ]

    return router
