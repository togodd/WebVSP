"""Shared FastAPI route dependencies and bounded upload helpers."""
from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException, Request, UploadFile, WebSocket

if TYPE_CHECKING:
    from app.bootstrap import AppState

# Canonical bounded upload limits (single source of truth across API and Agent3 routes).
MAX_KNOWLEDGE_BYTES = 25 * 1024 * 1024
MAX_SKILL_MARKDOWN_BYTES = 256 * 1024
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
MAX_SKILL_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_SKILL_FILES = 500
MAX_ASSET_BYTES = 128 * 1024 * 1024


def agent_state(request: Request | WebSocket) -> AppState:
    """Resolve the assembled AppState bound to the FastAPI application."""
    return request.app.state.agent


async def read_upload(file: UploadFile, limit: int, message: str) -> bytes:
    """Read an uploaded file up to `limit` bytes, rejecting oversized payloads with HTTP 413."""
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail={"code": "PAYLOAD_TOO_LARGE", "message": message},
        )
    return data
