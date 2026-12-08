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
    def get_artifact(artifact_id: str, request: Request, project_id: str | None = None) -> dict[str, Any]:
        current = agent(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None or (project_id is not None and artifact.project_id != project_id):
            raise HTTPException(status_code=404, detail="artifact not found")
        data = current.artifacts.read_bytes(artifact.content_hash)
        try:
            return {
                "artifact": artifact.model_dump(mode="json"),
                "data": json.loads(data),
            }
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {
                "artifact": artifact.model_dump(mode="json"),
                "data": None,
                "size": len(data),
            }

    @router.get("/api/artifacts/{artifact_id}/raw")
    def artifact_raw(artifact_id: str, request: Request, project_id: str | None = None):
        current = agent(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None or (project_id is not None and artifact.project_id != project_id):
            raise HTTPException(status_code=404, detail="artifact not found")
        from fastapi.responses import Response

        media_map = {
            "report_html": ("text/html; charset=utf-8", "html", "inline"),
            "report_pdf": ("application/pdf", "pdf", "inline"),
            "design_package": ("application/zip", "zip", "attachment"),
            "geometry_vsp3": ("application/octet-stream", "vsp3", "attachment"),
            "engineering_views_png": ("image/png", "png", "inline"),
        }
        media, extension, disposition = media_map.get(
            artifact.type, ("application/octet-stream", "bin", "attachment")
        )
        headers = {
            "content-disposition": f'{disposition}; filename="{artifact_id}.{extension}"',
            "x-content-type-options": "nosniff",
        }
        if artifact.type == "report_html":
            headers["content-security-policy"] = "sandbox"
        return Response(
            content=current.artifacts.read_bytes(artifact.content_hash),
            media_type=media,
            headers=headers,
        )

    @router.get("/api/projects/{project_id}/artifacts/{artifact_id}")
    def project_artifact_metadata(project_id: str, artifact_id: str, request: Request):
        artifact = agent(request).database.get_artifact(artifact_id)
        if artifact is None or artifact.project_id != project_id:
            raise HTTPException(status_code=404, detail="artifact not found")
        return artifact.model_dump(mode="json")

    @router.get("/api/projects/{project_id}/artifacts/{artifact_id}/raw")
    def project_artifact_raw(project_id: str, artifact_id: str, request: Request):
        from fastapi.responses import FileResponse

        current = agent(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None or artifact.project_id != project_id:
            raise HTTPException(status_code=404, detail="artifact not found")
        path = current.artifacts.path_for(artifact.content_hash)
        if not path.is_file() or path.stat().st_size != artifact.size_bytes:
            raise HTTPException(status_code=404, detail="artifact bytes unavailable")
        return FileResponse(path, media_type="image/png" if artifact.type == "engineering_views_png" else "application/octet-stream",
                            headers={"Cache-Control": "no-store", "X-Content-SHA256": artifact.content_hash})

    @router.get("/api/projects/{project_id}/artifacts")
    def list_artifacts(project_id: str, request: Request) -> list[dict[str, Any]]:
        current = agent(request)
        return [
            artifact.model_dump(mode="json")
            for artifact in current.database.list_artifacts(project_id)
        ]

    return router
