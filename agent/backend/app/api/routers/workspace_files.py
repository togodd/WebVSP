"""Authoritative server-side project `/work` REST API for Docker-mode single workspace sync."""
from __future__ import annotations

import hashlib
import os
import shutil
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from app.agent3.fs_tools import (
    _normalize_rel_work,
    _resolve_server_path,
    atomic_write_verified,
    server_work_root,
)
from app.agent3.tools import ToolError
from app.api.deps import agent_state

_MAX_UPLOAD_BYTES = 32 * 1024 * 1024
_MAX_LIST_ENTRIES = 500


def _list_workspace_entries(root: Any) -> tuple[list[dict[str, Any]], bool]:
    entries: list[dict[str, Any]] = []
    truncated = False
    if not root.is_dir():
        return entries, truncated
    for entry in sorted(root.rglob("*")):
        if entry.is_symlink() or entry.name.startswith(".webvsp_tmp_"):
            continue
        rel = entry.relative_to(root).as_posix()
        if ".blueprints" in rel.split("/"):
            continue
        if len(entries) >= _MAX_LIST_ENTRIES:
            truncated = True
            break
        if entry.is_dir():
            entries.append({"path": rel, "kind": "dir"})
        elif entry.is_file():
            st = entry.stat()
            entries.append({
                "path": rel,
                "kind": "file",
                "size_bytes": st.st_size,
                "mtime_ms": int(st.st_mtime * 1000),
            })
    return entries, truncated


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Stream request body into RAM with hard upper bound so oversized bodies abort early with HTTP 413."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(status_code=413, detail="Workspace file exceeds 32 MiB limit")
        except ValueError:
            pass
    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > max_bytes:
            raise HTTPException(status_code=413, detail="Workspace file exceeds 32 MiB limit")
        buf.extend(chunk)
    return bytes(buf)


def _write_verified_sync(root: Any, rel: str, raw: bytes, overwrite: bool) -> tuple[str, Any]:
    sha = hashlib.sha256(raw).hexdigest()
    res = atomic_write_verified(root, rel=rel, data=raw, sha256=sha, overwrite=overwrite)
    return sha, res


def build_router() -> APIRouter:
    router = APIRouter()

    def _require_project(request: Request, project_id: str):
        state = agent_state(request)
        if state.database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")
        return state

    @router.get("/api/projects/{project_id}/workspace")
    def list_project_workspace(project_id: str, request: Request) -> dict[str, Any]:
        state = _require_project(request, project_id)
        try:
            root = server_work_root(state, project_id)
        except ToolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        entries, truncated = _list_workspace_entries(root)
        rev_hash = hashlib.sha256(
            "|".join(
                f"{e['path']}:{e.get('size_bytes', 0)}:{e.get('mtime_ms', 0)}"
                for e in entries
            ).encode("utf-8")
        ).hexdigest()[:16]
        return {
            "project_id": project_id,
            "revision": rev_hash,
            "entries": entries,
            "truncated": truncated,
        }

    @router.get("/api/projects/{project_id}/workspace/file")
    def read_project_workspace_file(
        project_id: str,
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
    ) -> Response:
        state = _require_project(request, project_id)
        try:
            rel = _normalize_rel_work(path, allow_root=False)
            root = server_work_root(state, project_id)
            target = _resolve_server_path(root, rel)
        except ToolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"File not found: /work/{rel}")
        if target.stat().st_size > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Workspace file exceeds 32 MiB limit")
        raw = target.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        return Response(
            content=raw,
            media_type="application/octet-stream",
            headers={
                "ETag": f'"{sha}"',
                "Cache-Control": "no-store",
                "X-WebVSP-SHA256": sha,
            },
        )

    @router.put("/api/projects/{project_id}/workspace/file")
    async def write_project_workspace_file(
        project_id: str,
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
        overwrite: bool = Query(default=True),
    ) -> dict[str, Any]:
        state = _require_project(request, project_id)
        raw = await _read_bounded_body(request, _MAX_UPLOAD_BYTES)
        try:
            rel = _normalize_rel_work(path, allow_root=False)
            root = server_work_root(state, project_id)
            sha, res = await run_in_threadpool(_write_verified_sync, root, rel, raw, overwrite)
        except ToolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (FileExistsError, NotADirectoryError, IsADirectoryError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Workspace write I/O error: {exc}") from exc
        if not res.ok:
            code = (res.data or {}).get("code")
            status = 409 if code in {"FILE_EXISTS", "STALE_FILE", "IS_DIRECTORY", "PARENT_IS_FILE"} else 400
            raise HTTPException(status_code=status, detail=res.error or "Workspace write failed")
        target = _resolve_server_path(root, rel)
        mtime_ms = int(target.stat().st_mtime * 1000) if target.is_file() else 0
        return {
            "ok": True,
            "path": f"/work/{rel}",
            "sha256": sha,
            "size_bytes": len(raw),
            "mtime_ms": mtime_ms,
        }

    @router.post("/api/projects/{project_id}/workspace/mkdir")
    def mkdir_project_workspace(
        project_id: str,
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
    ) -> dict[str, Any]:
        state = _require_project(request, project_id)
        try:
            rel = _normalize_rel_work(path, allow_root=False)
            root = server_work_root(state, project_id)
            target = _resolve_server_path(root, rel)
        except ToolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if target.exists() and not target.is_dir():
            raise HTTPException(status_code=409, detail=f"A file already exists at /work/{rel}")
        try:
            target.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError) as exc:
            raise HTTPException(status_code=409, detail=f"Cannot create directory /work/{rel}: {exc}") from exc
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Directory creation failed: {exc}") from exc
        return {"ok": True, "path": f"/work/{rel}", "kind": "dir"}

    @router.post("/api/projects/{project_id}/workspace/rename")
    def rename_project_workspace(
        project_id: str,
        request: Request,
        from_path: str = Query(..., min_length=1, max_length=4096),
        to_path: str = Query(..., min_length=1, max_length=4096),
    ) -> dict[str, Any]:
        state = _require_project(request, project_id)
        try:
            src_rel = _normalize_rel_work(from_path, allow_root=False)
            dst_rel = _normalize_rel_work(to_path, allow_root=False)
            root = server_work_root(state, project_id)
            src = _resolve_server_path(root, src_rel)
            dst = _resolve_server_path(root, dst_rel)
        except ToolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not src.exists():
            raise HTTPException(status_code=404, detail=f"Path not found: /work/{src_rel}")
        if src_rel == dst_rel:
            return {"ok": True, "from_path": f"/work/{src_rel}", "to_path": f"/work/{dst_rel}"}
        if dst.exists():
            raise HTTPException(status_code=409, detail=f"Destination already exists: /work/{dst_rel}")
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
        except (FileExistsError, NotADirectoryError, IsADirectoryError) as exc:
            raise HTTPException(status_code=409, detail=f"Rename conflict: {exc}") from exc
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Rename failed: {exc}") from exc
        return {"ok": True, "from_path": f"/work/{src_rel}", "to_path": f"/work/{dst_rel}"}

    @router.delete("/api/projects/{project_id}/workspace/file")
    def delete_project_workspace_file(
        project_id: str,
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
    ) -> dict[str, Any]:
        state = _require_project(request, project_id)
        try:
            rel = _normalize_rel_work(path, allow_root=False)
            root = server_work_root(state, project_id)
            target = _resolve_server_path(root, rel)
        except ToolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if target.is_dir():
            for child in target.rglob("*"):
                if child.is_symlink():
                    raise HTTPException(status_code=400, detail="Refusing to delete directory containing symlinks")
            shutil.rmtree(target)
            return {"ok": True, "path": f"/work/{rel}", "deleted": True, "kind": "dir"}
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"Path not found: /work/{rel}")
        target.unlink()
        return {"ok": True, "path": f"/work/{rel}", "deleted": True, "kind": "file"}

    return router
