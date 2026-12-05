"""Agent assets endpoints."""
from __future__ import annotations
from app.agent3.routes.context import ctx
from pathlib import Path
from typing import Any
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from app.agent3.models import new_id

from app.agent3.routes.schemas import (
    AssetIn,
    AssetFromProjectIn,
    SafeSettingsRoute,
)
from app.agent3.routes.uploads import _read_upload, _upload_target
MAX_KNOWLEDGE_BYTES = 25 * 1024 * 1024
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
MAX_SKILL_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_SKILL_FILES = 500
MAX_ASSET_BYTES = 128 * 1024 * 1024


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    @router.post("/assets/upload")
    async def upload_asset(
        project_id: str, request: Request, file: UploadFile = File(...)
    ) -> dict[str, Any]:
        state, store = ctx(request)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in (".vsp3", ".adb"):
            raise HTTPException(
                status_code=415,
                detail={
                    "code": "UNSUPPORTED_TYPE",
                    "message": "几何资产支持 .vsp3 或 .adb",
                },
            )
        target = _upload_target(state, project_id, file.filename or f"asset{suffix}")
        target.write_bytes(await _read_upload(file, MAX_ASSET_BYTES, "几何资产超过 128 MiB"))
        asset_id = new_id("as_")
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision,"
                " artifact_id, sha256, units, created_at) VALUES (?, ?, ?, 1, NULL, ?, NULL, 'm', datetime('now'))",
                (asset_id, project_id, file.filename or target.name, str(target)),
            )
        return {
            "id": asset_id,
            "name": file.filename,
            "path": str(target),
            "revision": 1,
        }

    @router.post("/assets")
    def add_asset(body: AssetIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.models import new_id

        asset_id = new_id("as_")
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision, artifact_id, sha256, units, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, datetime('now'))",
                (
                    asset_id,
                    body.project_id,
                    body.name,
                    body.revision,
                    body.parent_revision,
                    body.artifact_id,
                    body.units,
                ),
            )
        return {"id": asset_id, "name": body.name, "revision": body.revision}

    @router.post("/assets/from-project")
    def asset_from_project(
        body: AssetFromProjectIn, request: Request
    ) -> dict[str, Any]:
        """Register the project's latest exported geometry as a versioned asset."""
        state, store = ctx(request)
        project = state.database.get_project(body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        geometry = state._latest_geometry(body.project_id)
        if geometry is None:
            raise HTTPException(
                status_code=409,
                detail={"code": "NO_GEOMETRY", "message": "这个项目还没有导出过几何"},
            )
        from app.agent3.models import new_id

        existing = 0
        with store._connect() as connection:
            row = connection.execute(
                "SELECT MAX(revision) AS r FROM a3_assets WHERE project_id = ? AND name = ?",
                (body.project_id, body.name or project.name),
            ).fetchone()
            existing = int(row["r"] or 0)
        asset_id = new_id("as_")
        revision = existing + 1
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision,"
                " artifact_id, sha256, units, created_at) VALUES (?, ?, ?, ?, ?, ?, NULL, 'm', datetime('now'))",
                (
                    asset_id,
                    body.project_id,
                    body.name or project.name,
                    revision,
                    existing or None,
                    geometry["id"],
                ),
            )
        return {
            "id": asset_id,
            "name": body.name or project.name,
            "revision": revision,
            "artifact_id": geometry["id"],
        }

    @router.get("/assets")
    def list_assets(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        with store._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_assets WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    return router
