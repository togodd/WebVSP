"""Unified Project Bundle (.zip) export & import across backend DB/artifacts/uploads and browser /work."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from app.bootstrap import AppState
from app.tasks.runner import new_id

BUNDLE_SCHEMA_VERSION = 1
MAX_BUNDLE_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_BUNDLE_FILES = 4000

_DOMAIN_TABLES_BY_PROJECT = (
    "projects",
    "design_revisions",
    "requirements",
    "assumptions",
    "constraints",
    "concepts",
    "sizing_results",
    "decisions",
    "approvals",
    "tool_executions",
    "design_docs",
    "model_calls",
    "design_ledgers",
    "task_ledgers",
    "artifacts",
    "tasks",
    "events",
)

_A3_TABLES_BY_PROJECT = (
    "a3_threads",
    "a3_grants",
    "a3_memory",
    "a3_assets",
    "a3_skills",
    "a3_knowledge_sources",
    "a3_knowledge_chunks",
    "a3_permission_policy",
)


def _safe_zip_relpath(raw: str) -> str | None:
    if not raw or "\x00" in raw or "\\" in raw:
        return None
    norm = raw.lstrip("/")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        return None
    return "/".join(parts)


def _serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in row.keys():
        val = row[key]
        if isinstance(val, (bytes, bytearray, memoryview)):
            out[key] = {"__b64__": base64.b64encode(bytes(val)).decode("ascii")}
        else:
            out[key] = val
    return out


def _deserialize_val(val: Any) -> Any:
    if isinstance(val, dict) and list(val.keys()) == ["__b64__"] and isinstance(val["__b64__"], str):
        return base64.b64decode(val["__b64__"])
    return val


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _export_backend_state(state: AppState, project_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, bytes], dict[str, bytes]]:
    domain_tables: dict[str, list[dict[str, Any]]] = {}
    artifact_blobs: dict[str, bytes] = {}
    upload_blobs: dict[str, bytes] = {}

    with state.database.transaction() as conn:
        proj_rows = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchall()
        if not proj_rows:
            raise HTTPException(status_code=404, detail="project not found")
        domain_tables["projects"] = [_serialize_row(r) for r in proj_rows]

        for table in _DOMAIN_TABLES_BY_PROJECT[1:]:
            if not _table_exists(conn, table):
                continue
            rows = conn.execute(f"SELECT * FROM {table} WHERE project_id = ?", (project_id,)).fetchall()
            domain_tables[table] = [_serialize_row(r) for r in rows]

        task_ids = [r["id"] for r in domain_tables.get("tasks", [])]
        if task_ids and _table_exists(conn, "task_events"):
            q = ",".join("?" for _ in task_ids)
            rows = conn.execute(f"SELECT * FROM task_events WHERE task_id IN ({q})", task_ids).fetchall()
            domain_tables["task_events"] = [_serialize_row(r) for r in rows]
        else:
            domain_tables["task_events"] = []

    for art in domain_tables.get("artifacts", []):
        sha = str(art.get("content_hash") or "")
        if sha and sha not in artifact_blobs:
            try:
                artifact_blobs[sha] = state.artifacts.read_bytes(sha)
            except FileNotFoundError:
                pass

    a3_tables: dict[str, list[dict[str, Any]]] = {}
    with closing(state.a3store._connect(load_vec=False)) as conn:
        for table in _A3_TABLES_BY_PROJECT:
            if not _table_exists(conn, table):
                continue
            rows = conn.execute(f"SELECT * FROM {table} WHERE project_id = ?", (project_id,)).fetchall()
            a3_tables[table] = [_serialize_row(r) for r in rows]

        thread_ids = [str(r["id"]) for r in a3_tables.get("a3_threads", [])]
        # Normalize any live thread/run state so imported threads are never stuck running.
        for th in a3_tables.get("a3_threads", []):
            if th.get("status") in {"queued", "running", "waiting_approval", "waiting_question"}:
                th["status"] = "idle"
            th["active_run_id"] = None

        if thread_ids:
            q = ",".join("?" for _ in thread_ids)
            for table in ("a3_runs", "a3_run_audit", "a3_events", "a3_approvals", "a3_thread_attachments", "a3_engineering_tasks"):
                if not _table_exists(conn, table):
                    continue
                rows = conn.execute(f"SELECT * FROM {table} WHERE thread_id IN ({q})", thread_ids).fetchall()
                serialized = [_serialize_row(r) for r in rows]
                if table == "a3_runs":
                    for item in serialized:
                        if item.get("status") in {"queued", "running", "waiting_approval"}:
                            item["status"] = "stopped"
                a3_tables[table] = serialized

            task_ids = [str(r["id"]) for r in a3_tables.get("a3_engineering_tasks", [])]
            if task_ids:
                qt = ",".join("?" for _ in task_ids)
                for table in ("a3_task_usage", "a3_task_receipts"):
                    if _table_exists(conn, table):
                        rows = conn.execute(f"SELECT * FROM {table} WHERE task_id IN ({qt})", task_ids).fetchall()
                        a3_tables[table] = [_serialize_row(r) for r in rows]

            run_ids = [str(r["id"]) for r in a3_tables.get("a3_runs", [])]
            if run_ids and _table_exists(conn, "a3_task_questions"):
                qr = ",".join("?" for _ in run_ids)
                rows = conn.execute(f"SELECT * FROM a3_task_questions WHERE run_id IN ({qr})", run_ids).fetchall()
                a3_tables["a3_task_questions"] = [_serialize_row(r) for r in rows]

    # LangGraph checkpoints for project threads
    checkpoints_data: dict[str, list[dict[str, Any]]] = {"checkpoints": [], "writes": []}
    cp_path = state.settings.home / "checkpoints.db"
    thread_ids = [str(r["id"]) for r in a3_tables.get("a3_threads", [])]
    if thread_ids and cp_path.is_file():
        q = ",".join("?" for _ in thread_ids)
        with closing(sqlite3.connect(cp_path)) as cp_conn:
            cp_conn.row_factory = sqlite3.Row
            for table in ("checkpoints", "writes"):
                if _table_exists(cp_conn, table):
                    rows = cp_conn.execute(f"SELECT * FROM {table} WHERE thread_id IN ({q})", thread_ids).fetchall()
                    checkpoints_data[table] = [_serialize_row(r) for r in rows]

    # Project uploads (custom skills & uploaded knowledge sources)
    upload_root = state.settings.home / "uploads" / project_id
    if upload_root.is_dir():
        for fp in sorted(upload_root.rglob("*")):
            if fp.is_file():
                rel = fp.relative_to(upload_root).as_posix()
                upload_blobs[rel] = fp.read_bytes()

    return domain_tables, a3_tables, checkpoints_data, artifact_blobs, upload_blobs


def _remap_str(val: Any, mapping: dict[str, str]) -> Any:
    if isinstance(val, str) and val in mapping:
        return mapping[val]
    return val


def _insert_row(conn: sqlite3.Connection, table: str, row: dict[str, Any], valid_cols: set[str]) -> None:
    cols = [k for k in row.keys() if k in valid_cols]
    if not cols:
        return
    placeholders = ",".join("?" for _ in cols)
    col_sql = ",".join(cols)
    vals = [_deserialize_val(row[k]) for k in cols]
    conn.execute(f"INSERT OR REPLACE INTO {table} ({col_sql}) VALUES ({placeholders})", vals)


def _import_backend_state(
    state: AppState,
    source_project_id: str,
    domain_tables: dict[str, list[dict[str, Any]]],
    a3_tables: dict[str, list[dict[str, Any]]],
    checkpoints_data: dict[str, list[dict[str, Any]]],
    artifact_blobs: dict[str, bytes],
    upload_blobs: dict[str, bytes],
) -> tuple[dict[str, Any], dict[str, int]]:
    proj_rows = domain_tables.get("projects") or []
    if not proj_rows:
        raise HTTPException(status_code=400, detail="Bundle missing project record")

    new_project_id = new_id()
    id_map: dict[str, str] = {source_project_id: new_project_id}

    def map_table_ids(tables_dict: dict[str, list[dict[str, Any]]], table: str, col: str = "id") -> None:
        for row in tables_dict.get(table, []):
            old = row.get(col)
            if isinstance(old, str) and old and old not in id_map:
                id_map[old] = new_id()

    for t in ("design_revisions", "artifacts", "tasks", "approvals", "events"):
        map_table_ids(domain_tables, t)
    for t in (
        "a3_threads", "a3_runs", "a3_approvals", "a3_grants", "a3_memory",
        "a3_assets", "a3_skills", "a3_knowledge_sources", "a3_knowledge_chunks",
        "a3_thread_attachments", "a3_engineering_tasks", "a3_task_questions",
    ):
        map_table_ids(a3_tables, t)

    # 1. Restore content-addressed artifact blobs into target ArtifactStore
    for sha, raw in artifact_blobs.items():
        if re.fullmatch(r"[0-9a-f]{64}", sha) and hashlib.sha256(raw).hexdigest() == sha:
            dst = state.artifacts.path_for(sha)
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.is_file():
                dst.write_bytes(raw)

    # 2. Restore project upload directory
    upload_root = state.settings.home / "uploads" / new_project_id
    for rel, raw in upload_blobs.items():
        safe = _safe_zip_relpath(rel)
        if not safe:
            continue
        dst = upload_root / safe
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(raw)

    def rewrite_upload_path(raw_path: Any) -> Any:
        if not isinstance(raw_path, str) or not raw_path:
            return raw_path
        marker = f"/uploads/{source_project_id}/"
        if marker in raw_path:
            suffix = raw_path.split(marker, 1)[1]
            safe = _safe_zip_relpath(suffix)
            if safe:
                return str(upload_root / safe)
        return raw_path

    # 3. Restore domain tables in agent.db
    with state.database.transaction() as conn:
        for table in _DOMAIN_TABLES_BY_PROJECT + ("task_events",):
            rows = domain_tables.get(table)
            if not rows or not _table_exists(conn, table):
                continue
            cols = set(_table_columns(conn, table))
            for orig in rows:
                row = dict(orig)
                if table == "projects":
                    row["id"] = new_project_id
                    if row.get("current_revision_id"):
                        row["current_revision_id"] = _remap_str(row["current_revision_id"], id_map)
                    if row.get("status") == "archived":
                        row["status"] = "active"
                else:
                    if "project_id" in row and row["project_id"] is not None:
                        row["project_id"] = new_project_id
                    if "id" in row and table in {"design_revisions", "artifacts", "tasks", "approvals", "events"}:
                        row["id"] = _remap_str(row["id"], id_map)
                    if "revision_id" in row:
                        row["revision_id"] = _remap_str(row["revision_id"], id_map)
                    if "parent_id" in row:
                        row["parent_id"] = _remap_str(row["parent_id"], id_map)
                    if "geometry_artifact_id" in row:
                        row["geometry_artifact_id"] = _remap_str(row["geometry_artifact_id"], id_map)
                    if "parent_artifact_id" in row:
                        row["parent_artifact_id"] = _remap_str(row["parent_artifact_id"], id_map)
                    if "task_id" in row:
                        row["task_id"] = _remap_str(row["task_id"], id_map)
                    if table == "artifacts":
                        sha = str(row.get("content_hash") or "")
                        new_art_path = str(state.artifacts.path_for(sha)) if sha else row.get("path", "")
                        if sha:
                            row["path"] = new_art_path
                        if isinstance(row.get("payload"), str):
                            try:
                                pl = json.loads(row["payload"])
                                if isinstance(pl, dict):
                                    pl["id"] = row["id"]
                                    pl["project_id"] = new_project_id
                                    if sha:
                                        pl["path"] = new_art_path
                                    if pl.get("revision_id"):
                                        pl["revision_id"] = _remap_str(pl["revision_id"], id_map)
                                    if pl.get("parent_artifact_id"):
                                        pl["parent_artifact_id"] = _remap_str(pl["parent_artifact_id"], id_map)
                                    row["payload"] = json.dumps(pl, ensure_ascii=False)
                            except Exception:
                                pass
                    elif table in {"tasks", "approvals"} and isinstance(row.get("payload"), str):
                        try:
                            pl = json.loads(row["payload"])
                            if isinstance(pl, dict):
                                pl["id"] = row["id"]
                                pl["project_id"] = new_project_id
                                if pl.get("revision_id"):
                                    pl["revision_id"] = _remap_str(pl["revision_id"], id_map)
                                row["payload"] = json.dumps(pl, ensure_ascii=False)
                        except Exception:
                            pass
                    elif table == "design_ledgers" and isinstance(row.get("payload"), str):
                        try:
                            pl = json.loads(row["payload"])
                            if isinstance(pl, dict):
                                pl["project_id"] = new_project_id
                                row["payload"] = json.dumps(pl, ensure_ascii=False)
                        except Exception:
                            pass
                _insert_row(conn, table, row, cols)

    # 4. Restore Agent3 tables in agent.db
    with closing(state.a3store._connect(load_vec=False)) as conn, conn:
        ordered_a3 = (
            "a3_threads", "a3_runs", "a3_run_audit", "a3_events", "a3_approvals",
            "a3_grants", "a3_memory", "a3_assets", "a3_skills",
            "a3_knowledge_sources", "a3_knowledge_chunks", "a3_permission_policy",
            "a3_thread_attachments", "a3_engineering_tasks", "a3_task_usage",
            "a3_task_receipts", "a3_task_questions",
        )
        for table in ordered_a3:
            rows = a3_tables.get(table)
            if not rows or not _table_exists(conn, table):
                continue
            cols = set(_table_columns(conn, table))
            for orig in rows:
                row = dict(orig)
                if "project_id" in row and row["project_id"] is not None:
                    row["project_id"] = new_project_id
                if "id" in row and isinstance(row["id"], str):
                    row["id"] = _remap_str(row["id"], id_map)
                if "thread_id" in row:
                    row["thread_id"] = _remap_str(row["thread_id"], id_map)
                if "source_thread" in row:
                    row["source_thread"] = _remap_str(row["source_thread"], id_map)
                if "run_id" in row:
                    row["run_id"] = _remap_str(row["run_id"], id_map)
                if "active_run_id" in row:
                    row["active_run_id"] = None
                if "source_id" in row:
                    row["source_id"] = _remap_str(row["source_id"], id_map)
                if "task_id" in row:
                    row["task_id"] = _remap_str(row["task_id"], id_map)
                if table in {"a3_skills", "a3_knowledge_sources"} and "path" in row:
                    row["path"] = rewrite_upload_path(row["path"])
                if table == "a3_assets" and "artifact_id" in row:
                    aid = row["artifact_id"]
                    if isinstance(aid, str) and f"/uploads/{source_project_id}/" in aid:
                        row["artifact_id"] = rewrite_upload_path(aid)
                    else:
                        row["artifact_id"] = _remap_str(aid, id_map)
                _insert_row(conn, table, row, cols)

        # Rebuild FTS5 index for imported knowledge chunks
        if a3_tables.get("a3_knowledge_chunks") and _table_exists(conn, "a3_knowledge_fts"):
            try:
                conn.execute(
                    "INSERT INTO a3_knowledge_fts(rowid, content, title) "
                    "SELECT c.rowid, c.content, COALESCE(s.title, '') "
                    "FROM a3_knowledge_chunks c LEFT JOIN a3_knowledge_sources s ON c.source_id = s.id "
                    "WHERE c.project_id = ?",
                    (new_project_id,),
                )
            except sqlite3.OperationalError:
                pass

    # 5. Restore LangGraph checkpoints (remapped thread_ids)
    cp_path = state.settings.home / "checkpoints.db"
    if cp_path.is_file() and (checkpoints_data.get("checkpoints") or checkpoints_data.get("writes")):
        with closing(sqlite3.connect(cp_path)) as cp_conn, cp_conn:
            for table in ("checkpoints", "writes"):
                rows = checkpoints_data.get(table)
                if not rows or not _table_exists(cp_conn, table):
                    continue
                cols = set(_table_columns(cp_conn, table))
                for orig in rows:
                    row = dict(orig)
                    if "thread_id" in row:
                        row["thread_id"] = _remap_str(row["thread_id"], id_map)
                    _insert_row(cp_conn, table, row, cols)

    project = state.database.get_project(new_project_id)
    assert project is not None
    stats = {
        "threads": len(a3_tables.get("a3_threads", [])),
        "events": len(a3_tables.get("a3_events", [])),
        "artifacts": len(domain_tables.get("artifacts", [])),
        "knowledge_sources": len(a3_tables.get("a3_knowledge_sources", [])),
    }
    return project.model_dump(mode="json"), stats


def build_router() -> APIRouter:
    router = APIRouter()

    @router.post("/api/projects/{project_id}/bundle/export")
    async def export_project_bundle(
        project_id: str,
        request: Request,
        workspace_zip: UploadFile | None = File(default=None),
    ) -> Response:
        state: AppState = request.app.state.agent
        domain_tables, a3_tables, checkpoints_data, artifact_blobs, upload_blobs = _export_backend_state(
            state, project_id
        )
        project_name = str(domain_tables["projects"][0].get("name") or "project")

        ws_entries: dict[str, bytes] = {}
        live_model_name: str | None = None
        live_model_bytes: bytes | None = None
        if workspace_zip is not None:
            raw_ws = await workspace_zip.read()
            if raw_ws:
                try:
                    with zipfile.ZipFile(io.BytesIO(raw_ws), "r") as zf:
                        total = 0
                        for info in zf.infolist():
                            if info.is_dir():
                                continue
                            safe = _safe_zip_relpath(info.filename)
                            if not safe:
                                continue
                            total += info.file_size
                            if total > MAX_BUNDLE_UNCOMPRESSED_BYTES:
                                raise HTTPException(status_code=413, detail="Workspace upload too large")
                            data = zf.read(info)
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
            "exported_at": datetime.now(timezone.utc).isoformat(),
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
        state: AppState = request.app.state.agent
        raw_zip = await file.read()
        if not raw_zip:
            raise HTTPException(status_code=400, detail="Empty project bundle")

        workspace_files: list[dict[str, str]] = []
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
                    safe = _safe_zip_relpath(info.filename)
                    if not safe:
                        raise HTTPException(status_code=400, detail=f"Unsafe path in bundle: {info.filename}")
                    total += info.file_size
                    if total > MAX_BUNDLE_UNCOMPRESSED_BYTES:
                        raise HTTPException(status_code=413, detail="Bundle exceeds uncompressed size limit")
                    data = zf.read(info)
                    if safe == "bundle_manifest.json":
                        manifest = json.loads(data.decode("utf-8"))
                    elif safe == "backend/domain_tables.json":
                        domain_tables = json.loads(data.decode("utf-8"))
                    elif safe == "backend/agent3_tables.json":
                        a3_tables = json.loads(data.decode("utf-8"))
                    elif safe == "backend/checkpoints.json":
                        checkpoints_data = json.loads(data.decode("utf-8"))
                    elif safe.startswith("backend/artifacts/"):
                        sha = safe[len("backend/artifacts/"):]
                        artifact_blobs[sha] = data
                    elif safe.startswith("backend/uploads/"):
                        rel = safe[len("backend/uploads/"):]
                        upload_blobs[rel] = data
                    elif safe.startswith("workspace/"):
                        rel = safe[len("workspace/"):]
                        workspace_files.append({
                            "path": f"/work/{rel}",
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
            imported_project, stats = _import_backend_state(
                state, source_pid, domain_tables, a3_tables, checkpoints_data, artifact_blobs, upload_blobs,
            )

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
