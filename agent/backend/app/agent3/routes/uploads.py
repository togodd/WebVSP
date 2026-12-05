"""Bounded, project-scoped resource uploads."""
from __future__ import annotations
from pathlib import Path
from typing import Any
from fastapi import HTTPException, UploadFile
from app.agent3.models import new_id



async def _read_upload(file: UploadFile, limit: int, message: str) -> bytes:
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail={"code": "PAYLOAD_TOO_LARGE", "message": message})
    return data



def _uploads_dir(state: Any) -> Path:
    path = state.settings.home / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path

def _upload_target(state: Any, project_id: str, filename: str) -> Path:
    """Keep the original file name inside a per-upload folder."""
    from app.agent3.prior_knowledge import BUILTIN_PROJECT

    if project_id == BUILTIN_PROJECT or Path(project_id).name != project_id or project_id in {"", ".", ".."}:
        raise HTTPException(status_code=403, detail="Invalid or read-only project scope")
    safe = Path(filename or "upload").name.replace("\x00", "")[-120:] or "upload"
    folder = _uploads_dir(state) / project_id / new_id("up_")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / safe

