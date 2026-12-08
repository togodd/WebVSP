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


def safe_project_dir(uploads_root: Path, project_id: str) -> Path:
    """Validate project_id and return a resolved directory strictly inside uploads_root."""
    from app.agent3.knowledge import REFERENCE_PROJECT
    from app.agent3.prior_knowledge import BUILTIN_PROJECT

    pid = str(project_id or "")
    if (
        not pid
        or pid in {".", "..", BUILTIN_PROJECT, REFERENCE_PROJECT}
        or "/" in pid
        or "\\" in pid
        or "\x00" in pid
        or Path(pid).name != pid
    ):
        raise HTTPException(status_code=403, detail="Invalid or read-only project scope")
    root = uploads_root.resolve()
    candidate = (root / pid).resolve()
    if not candidate.is_relative_to(root) or candidate == root:
        raise HTTPException(status_code=403, detail="Project directory traversal rejected")
    return candidate


def _upload_target(state: Any, project_id: str, filename: str) -> Path:
    """Keep the original file name inside a per-upload folder."""
    project_dir = safe_project_dir(_uploads_dir(state), project_id)
    safe = Path(filename or "upload").name.replace("\x00", "")[-120:] or "upload"
    folder = project_dir / new_id("up_")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / safe

