"""Project-owned calibrated 3-view blueprint upload & calibration API.

Zero imports from app.agent3.routes or app.agent3.design (enforced by check-python-cycles.py).
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import PurePosixPath
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import ValidationError

from app.api.deps import agent_state
from app.engineering.blueprint import (
    MAX_BLUEPRINT_BYTES,
    BlueprintCalibration,
    derive_calibration_metrics,
    load_project_blueprint,
    normalize_blueprint_upload,
)


def _safe_filename(name: str | None) -> str:
    base = PurePosixPath((name or "blueprint.png").replace("\\", "/")).name
    cleaned = "".join(ch for ch in base if not unicodedata.category(ch).startswith("C"))
    return (cleaned.strip() or "blueprint.png")[-120:]


def _require_project(request: Request, project_id: str) -> Any:
    current = agent_state(request)
    if current.database.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="project not found")
    return current


def _project_blueprint_images(current: Any, project_id: str) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    for art in current.database.list_artifacts(project_id):
        if art.type != "blueprint_image_png":
            continue
        meta = art.metadata or {}
        images.append({
            "artifact_id": art.id,
            "name": str(meta.get("name") or f"{art.id[:8]}.png"),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "sha256": art.content_hash,
            "size_bytes": art.size_bytes,
            "raw_url": f"/api/projects/{project_id}/artifacts/{art.id}/raw",
            "created_at": art.created_at.isoformat() if hasattr(art.created_at, "isoformat") else str(art.created_at),
        })
    return images


def build_router() -> APIRouter:
    router = APIRouter()

    @router.post("/api/projects/{project_id}/blueprints/upload")
    async def upload_blueprint_image(
        project_id: str,
        request: Request,
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        current = _require_project(request, project_id)
        raw = await file.read(MAX_BLUEPRINT_BYTES + 1)
        if len(raw) > MAX_BLUEPRINT_BYTES:
            raise HTTPException(status_code=413, detail="Blueprint image exceeds 10 MiB limit")
        try:
            png_bytes, width, height = normalize_blueprint_upload(raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        safe_name = _safe_filename(file.filename)
        art_id = f"bpimg_{uuid4().hex[:16]}"
        artifact = current.artifacts.create(
            artifact_id=art_id,
            project_id=project_id,
            artifact_type="blueprint_image_png",
            data=png_bytes,
            metadata={"name": safe_name, "width": width, "height": height},
        )
        current.database.save_artifact(artifact)
        return {
            "artifact_id": artifact.id,
            "name": safe_name,
            "width": width,
            "height": height,
            "sha256": artifact.content_hash,
            "size_bytes": artifact.size_bytes,
            "raw_url": f"/api/projects/{project_id}/artifacts/{artifact.id}/raw",
        }

    @router.get("/api/projects/{project_id}/blueprints")
    def get_project_blueprints(project_id: str, request: Request) -> dict[str, Any]:
        current = _require_project(request, project_id)
        images = _project_blueprint_images(current, project_id)
        try:
            loaded = load_project_blueprint(current.database, current.artifacts, project_id)
            if loaded is None:
                return {
                    "active": False,
                    "artifact_id": None,
                    "calibration": None,
                    "derived": None,
                    "images": images,
                }
            cal_art, calibration, view_bytes = loaded
            derived = derive_calibration_metrics(calibration, view_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "active": True,
            "artifact_id": cal_art.id,
            "calibration": calibration.model_dump(mode="json"),
            "derived": derived,
            "images": images,
        }

    @router.put("/api/projects/{project_id}/blueprints")
    def put_project_blueprints(
        project_id: str,
        payload: dict[str, Any],
        request: Request,
    ) -> dict[str, Any]:
        current = _require_project(request, project_id)
        try:
            calibration = BlueprintCalibration.model_validate({**payload, "active": True})
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors(include_url=False)) from exc

        view_bytes: dict[str, bytes] = {}
        for vkey, vcal in calibration.views.items():
            img_art = current.database.get_artifact(vcal.artifact_id)
            if img_art is None or img_art.project_id != project_id or img_art.type != "blueprint_image_png":
                raise HTTPException(
                    status_code=422,
                    detail=f"Blueprint view '{vkey}' references unknown project image '{vcal.artifact_id}'",
                )
            view_bytes[vkey] = current.artifacts.read_bytes(img_art.content_hash)

        try:
            derived = derive_calibration_metrics(calibration, view_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        cal_dump = calibration.model_dump(mode="json")
        art_id = f"bpcal_{uuid4().hex[:16]}"
        artifact = current.artifacts.create(
            artifact_id=art_id,
            project_id=project_id,
            artifact_type="blueprint_calibration_json",
            data=json.dumps(cal_dump, allow_nan=False).encode("utf-8"),
            metadata={
                "active": True,
                "length_unit": calibration.length_unit,
                "views": sorted(calibration.views.keys()),
                "consistency_ok": derived["consistency"]["ok"],
            },
        )
        current.database.save_artifact(artifact)
        return {
            "active": True,
            "artifact_id": artifact.id,
            "calibration": cal_dump,
            "derived": derived,
            "images": _project_blueprint_images(current, project_id),
        }

    @router.delete("/api/projects/{project_id}/blueprints")
    def delete_project_blueprints(project_id: str, request: Request) -> dict[str, Any]:
        current = _require_project(request, project_id)
        tombstone = {"active": False, "length_unit": "m", "uv_space": "oriented_crop", "views": {}}
        art_id = f"bpcal_{uuid4().hex[:16]}"
        artifact = current.artifacts.create(
            artifact_id=art_id,
            project_id=project_id,
            artifact_type="blueprint_calibration_json",
            data=json.dumps(tombstone).encode("utf-8"),
            metadata={"active": False, "tombstone": True},
        )
        current.database.save_artifact(artifact)
        return {"active": False, "artifact_id": artifact.id}

    return router
