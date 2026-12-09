"""Unified Project Bundle (.zip) export & import HTTP router."""
from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.api.deps import agent_state, read_upload

from .bundle_codec import (
    BUNDLE_SCHEMA_VERSION as BUNDLE_SCHEMA_VERSION,
)
from .bundle_codec import (
    MAX_BUNDLE_FILES,
    MAX_BUNDLE_UNCOMPRESSED_BYTES,
    MAX_BUNDLE_UPLOAD_BYTES,
    read_zip_entry_bounded,
    safe_zip_relpath,
)
from .bundle_export import export_backend_state as _export_backend_state
from .bundle_import import import_backend_state as _import_backend_state


def build_router() -> APIRouter:
    router = APIRouter()

    @router.post("/api/projects/{project_id}/bundle/export")
    async def export_project_bundle(
        project_id: str,
        request: Request,
        workspace_zip: UploadFile | None = File(default=None),
    ) -> Response:
        state = agent_state(request)
        domain_tables, a3_tables, checkpoints_data, artifact_blobs, upload_blobs = await run_in_threadpool(
            _export_backend_state, state, project_id
        )
        project_name = str(domain_tables["projects"][0].get("name") or "project")

        ws_entries: dict[str, bytes] = {}
        try:
            server_ws_root = state.settings.project_workspace_dir(project_id)
            if server_ws_root.is_dir():
                for fp in sorted(server_ws_root.rglob("*")):
                    if fp.is_file() and not fp.is_symlink() and not fp.name.startswith(".webvsp_tmp_"):
                        rel = fp.relative_to(server_ws_root).as_posix()
                        ws_entries[rel] = fp.read_bytes()
        except ValueError:
            pass
        live_model_name: str | None = None
        live_model_bytes: bytes | None = None
        if workspace_zip is not None:
            raw_ws = await read_upload(workspace_zip, MAX_BUNDLE_UPLOAD_BYTES, "Workspace archive exceeds 256 MiB")
            if raw_ws:
                try:
                    with zipfile.ZipFile(io.BytesIO(raw_ws), "r") as zf:
                        infos = zf.infolist()
                        if len(infos) > MAX_BUNDLE_FILES:
                            raise HTTPException(status_code=400, detail="Workspace upload contains too many files")
                        total = 0
                        for info in infos:
                            if info.is_dir():
                                continue
                            safe = safe_zip_relpath(info.filename)
                            if not safe:
                                continue
                            remaining = MAX_BUNDLE_UNCOMPRESSED_BYTES - total
                            data = read_zip_entry_bounded(zf, info, remaining, limit_detail="Workspace upload too large")
                            total += len(data)
                            if safe.startswith("workspace/"):
                                ws_entries[safe[len("workspace/"):]] = data
                            elif safe.startswith("live_model/"):
                                live_model_name = safe[len("live_model/"):]
                                live_model_bytes = data
                except zipfile.BadZipFile as exc:
                    raise HTTPException(status_code=400, detail="Invalid workspace_zip archive") from exc

        manifest = {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "bundle_type": "webvsp-project-bundle",
            "exported_at": datetime.now(UTC).isoformat(),
            "source_project_id": project_id,
            "project_name": project_name,
            "has_backend": True,
            "has_workspace": bool(ws_entries),
            "has_live_model": live_model_bytes is not None,
            "live_model_name": live_model_name,
            "workspace_file_count": len(ws_entries),
            "artifact_count": len(artifact_blobs),
            "thread_count": len(a3_tables.get("a3_threads", [])),
        }

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as out_zip:
            out_zip.writestr("bundle_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            out_zip.writestr("backend/domain_tables.json", json.dumps(domain_tables, ensure_ascii=False))
            out_zip.writestr("backend/agent3_tables.json", json.dumps(a3_tables, ensure_ascii=False))
            out_zip.writestr("backend/checkpoints.json", json.dumps(checkpoints_data, ensure_ascii=False))
            for sha, raw in sorted(artifact_blobs.items()):
                out_zip.writestr(f"backend/artifacts/{sha}", raw)
            for rel, raw in sorted(upload_blobs.items()):
                out_zip.writestr(f"backend/uploads/{rel}", raw)
            for rel, raw in sorted(ws_entries.items()):
                out_zip.writestr(f"workspace/{rel}", raw)
            if live_model_bytes is not None and live_model_name:
                out_zip.writestr(f"live_model/{live_model_name}", live_model_bytes)

        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", project_name).strip("._-") or "webvsp_project"
        filename = f"{slug[:48]}_bundle.zip"
        return Response(
            content=buf.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-WebVSP-Bundle-Filename": filename,
                "Access-Control-Expose-Headers": "Content-Disposition, X-WebVSP-Bundle-Filename",
            },
        )

    @router.post("/api/projects/bundle/import")
    async def import_project_bundle(
        request: Request,
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        state = agent_state(request)
        raw_zip = await read_upload(file, MAX_BUNDLE_UPLOAD_BYTES, "Project bundle exceeds 256 MiB")
        if not raw_zip:
            raise HTTPException(status_code=400, detail="Empty project bundle")

        workspace_files: list[dict[str, str]] = []
        workspace_raw: list[tuple[str, bytes]] = []
        live_model: dict[str, str] | None = None
        manifest: dict[str, Any] | None = None
        domain_tables: dict[str, list[dict[str, Any]]] | None = None
        a3_tables: dict[str, list[dict[str, Any]]] | None = None
        checkpoints_data: dict[str, list[dict[str, Any]]] = {"checkpoints": [], "writes": []}
        artifact_blobs: dict[str, bytes] = {}
        upload_blobs: dict[str, bytes] = {}

        try:
            with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_BUNDLE_FILES:
                    raise HTTPException(status_code=400, detail="Bundle contains too many files")
                total = 0
                for info in infos:
                    if info.is_dir():
                        continue
                    safe = safe_zip_relpath(info.filename)
                    if not safe:
                        raise HTTPException(status_code=400, detail=f"Unsafe path in bundle: {info.filename}")
                    remaining = MAX_BUNDLE_UNCOMPRESSED_BYTES - total
                    data = read_zip_entry_bounded(
                        zf, info, remaining, limit_detail="Bundle exceeds uncompressed size limit"
                    )
                    total += len(data)
                    if safe == "bundle_manifest.json":
                        manifest = json.loads(data.decode("utf-8"))
                    elif safe == "backend/domain_tables.json":
                        domain_tables = json.loads(data.decode("utf-8"))
                    elif safe == "backend/agent3_tables.json":
                        a3_tables = json.loads(data.decode("utf-8"))
                    elif safe == "backend/checkpoints.json":
                        checkpoints_data = json.loads(data.decode("utf-8"))
                    elif safe.startswith("backend/artifacts/"):
                        artifact_blobs[safe[len("backend/artifacts/"):]] = data
                    elif safe.startswith("backend/uploads/"):
                        upload_blobs[safe[len("backend/uploads/"):]] = data
                    elif safe.startswith("workspace/"):
                        rel_ws = safe[len("workspace/"):]
                        workspace_raw.append((rel_ws, data))
                        workspace_files.append({
                            "path": f"/work/{rel_ws}",
                            "base64": base64.b64encode(data).decode("ascii"),
                        })
                    elif safe.startswith("live_model/"):
                        live_model = {
                            "name": safe[len("live_model/"):],
                            "base64": base64.b64encode(data).decode("ascii"),
                        }
        except zipfile.BadZipFile as exc:
            raise HTTPException(status_code=400, detail="Invalid .zip project bundle") from exc

        if manifest is None or manifest.get("bundle_type") != "webvsp-project-bundle":
            raise HTTPException(status_code=400, detail="Missing or invalid bundle_manifest.json")
        if int(manifest.get("schema_version") or 0) > BUNDLE_SCHEMA_VERSION:
            raise HTTPException(status_code=400, detail="Bundle was created by a newer WebVSP version")

        imported_project: dict[str, Any] | None = None
        stats: dict[str, int] = {"threads": 0, "events": 0, "artifacts": 0, "knowledge_sources": 0}
        if manifest.get("has_backend") and domain_tables is not None and a3_tables is not None:
            source_pid = str(manifest.get("source_project_id") or "")
            if not source_pid and domain_tables.get("projects"):
                source_pid = str(domain_tables["projects"][0].get("id") or "")
            imported_project, stats = await run_in_threadpool(
                _import_backend_state,
                state,
                source_pid,
                domain_tables,
                a3_tables,
                checkpoints_data,
                artifact_blobs,
                upload_blobs,
            )
            if imported_project is not None and workspace_raw:
                import hashlib
                import shutil

                from app.agent3.workspace_tools import _atomic_write_verified

                def _persist_server_workspace(pid: str, items: list[tuple[str, bytes]]) -> None:
                    root = state.settings.project_workspace_dir(pid)
                    try:
                        for rel_ws, raw_bytes in items:
                            sha = hashlib.sha256(raw_bytes).hexdigest()
                            res = _atomic_write_verified(
                                root,
                                path=rel_ws,
                                data=raw_bytes,
                                sha256=sha,
                                overwrite=True,
                            )
                            if not res.ok:
                                raise ValueError(res.error or f"Failed to persist workspace/{rel_ws}")
                    except Exception:
                        shutil.rmtree(root, ignore_errors=True)
                        raise

                try:
                    await run_in_threadpool(_persist_server_workspace, imported_project["id"], workspace_raw)
                except Exception as exc:
                    raise HTTPException(status_code=400, detail=f"Invalid workspace file in bundle: {exc}") from exc

        stats["workspace_files"] = len(workspace_files)
        return {
            "ok": True,
            "project": imported_project,
            "imported_backend": imported_project is not None,
            "stats": stats,
            "workspace_files": workspace_files,
            "live_model": live_model,
        }

    return router
