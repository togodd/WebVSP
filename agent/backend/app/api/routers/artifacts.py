"""Artifacts endpoints."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app.api.deps import agent_state

_ARTIFACT_MEDIA_MAP: dict[str, tuple[str, str, str]] = {
    "report_html": ("text/html; charset=utf-8", "html", "inline"),
    "report_pdf": ("application/pdf", "pdf", "inline"),
    "design_package": ("application/zip", "zip", "attachment"),
    "geometry_vsp3": ("application/octet-stream", "vsp3", "attachment"),
    "engineering_views_png": ("image/png", "png", "inline"),
    "visual_diff_overlay_png": ("image/png", "png", "inline"),
    "blueprint_image_png": ("image/png", "png", "inline"),
}


def _artifact_raw_meta(
    artifact_id: str,
    artifact_type: str,
    *,
    include_disposition: bool,
    extra_headers: dict[str, str] | None = None,
) -> tuple[str, dict[str, str]]:
    media, extension, disposition = _ARTIFACT_MEDIA_MAP.get(
        artifact_type, ("application/octet-stream", "bin", "attachment")
    )
    headers: dict[str, str] = {"x-content-type-options": "nosniff"}
    if include_disposition:
        headers["content-disposition"] = f'{disposition}; filename="{artifact_id}.{extension}"'
    if artifact_type == "report_html":
        headers["content-security-policy"] = "sandbox"
    if extra_headers:
        headers.update(extra_headers)
    return media, headers


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str, request: Request, project_id: str | None = None) -> dict[str, Any]:
        current = agent_state(request)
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
        current = agent_state(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None or (project_id is not None and artifact.project_id != project_id):
            raise HTTPException(status_code=404, detail="artifact not found")
        media, headers = _artifact_raw_meta(
            artifact_id, artifact.type, include_disposition=True
        )
        return Response(
            content=current.artifacts.read_bytes(artifact.content_hash),
            media_type=media,
            headers=headers,
        )

    @router.get("/api/projects/{project_id}/artifacts/{artifact_id}")
    def project_artifact_metadata(project_id: str, artifact_id: str, request: Request):
        artifact = agent_state(request).database.get_artifact(artifact_id)
        if artifact is None or artifact.project_id != project_id:
            raise HTTPException(status_code=404, detail="artifact not found")
        return artifact.model_dump(mode="json")

    @router.get("/api/projects/{project_id}/artifacts/{artifact_id}/raw")
    def project_artifact_raw(project_id: str, artifact_id: str, request: Request):
        current = agent_state(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None or artifact.project_id != project_id:
            raise HTTPException(status_code=404, detail="artifact not found")
        path = current.artifacts.path_for(artifact.content_hash)
        if not path.is_file() or path.stat().st_size != artifact.size_bytes:
            raise HTTPException(status_code=404, detail="artifact bytes unavailable")
        media, headers = _artifact_raw_meta(
            artifact_id,
            artifact.type,
            include_disposition=False,
            extra_headers={
                "Cache-Control": "no-store",
                "X-Content-SHA256": artifact.content_hash,
            },
        )
        return FileResponse(path, media_type=media, headers=headers)

    @router.get("/api/projects/{project_id}/artifacts")
    def list_artifacts(project_id: str, request: Request) -> list[dict[str, Any]]:
        current = agent_state(request)
        return [
            artifact.model_dump(mode="json")
            for artifact in current.database.list_artifacts(project_id)
        ]

    return router
