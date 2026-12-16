"""Backend SQLite, checkpoint, artifact, and upload extraction for unified project bundle export."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.bootstrap import AppState

from .bundle_codec import (
    A3_TABLES_BY_PROJECT,
    DOMAIN_TABLES_BY_PROJECT,
    serialize_row,
    table_exists,
)


def export_backend_state(
    state: AppState, project_id: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, bytes], dict[str, bytes]]:
    domain_tables: dict[str, list[dict[str, Any]]] = {}
    artifact_blobs: dict[str, bytes] = {}
    upload_blobs: dict[str, bytes] = {}

    with state.database.transaction() as conn:
        proj_rows = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchall()
        if not proj_rows:
            raise HTTPException(status_code=404, detail="project not found")
        domain_tables["projects"] = [serialize_row(r) for r in proj_rows]

        for table in DOMAIN_TABLES_BY_PROJECT[1:]:
            if not table_exists(conn, table):
                continue
            rows = conn.execute(f"SELECT * FROM {table} WHERE project_id = ?", (project_id,)).fetchall()
            domain_tables[table] = [serialize_row(r) for r in rows]

        task_ids = [r["id"] for r in domain_tables.get("tasks", [])]
        if task_ids and table_exists(conn, "task_events"):
            q = ",".join("?" for _ in task_ids)
            rows = conn.execute(f"SELECT * FROM task_events WHERE task_id IN ({q})", task_ids).fetchall()
            domain_tables["task_events"] = [serialize_row(r) for r in rows]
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
    with state.a3store.open_connection(load_vec=False) as conn:
        for table in A3_TABLES_BY_PROJECT:
            if not table_exists(conn, table):
                continue
            rows = conn.execute(f"SELECT * FROM {table} WHERE project_id = ?", (project_id,)).fetchall()
            a3_tables[table] = [serialize_row(r) for r in rows]

        from app.agent3.provider_config import (
            IMPORTED_PROVIDER_SENTINEL,
            sanitize_run_snapshot_for_export,
        )

        thread_ids = [str(r["id"]) for r in a3_tables.get("a3_threads", [])]
        for th in a3_tables.get("a3_threads", []):
            if th.get("status") in {"queued", "running", "waiting_approval", "waiting_question"}:
                th["status"] = "idle"
            th["active_run_id"] = None
            th["provider_id"] = IMPORTED_PROVIDER_SENTINEL
            th["model_id"] = None

        if thread_ids:
            q = ",".join("?" for _ in thread_ids)
            for table in ("a3_runs", "a3_run_audit", "a3_events", "a3_messages", "a3_approvals", "a3_thread_attachments", "a3_engineering_tasks"):
                if not table_exists(conn, table):
                    continue
                order_clause = " ORDER BY id ASC" if table == "a3_messages" else ""
                rows = conn.execute(f"SELECT * FROM {table} WHERE thread_id IN ({q}){order_clause}", thread_ids).fetchall()
                serialized = [serialize_row(r) for r in rows]
                if table == "a3_runs":
                    for item in serialized:
                        if item.get("status") in {"queued", "running", "waiting_approval"}:
                            item["status"] = "cancelled"
                        if "llm_snapshot_json" in item:
                            item["llm_snapshot_json"] = sanitize_run_snapshot_for_export(item.get("llm_snapshot_json"))
                a3_tables[table] = serialized

            task_ids = [str(r["id"]) for r in a3_tables.get("a3_engineering_tasks", [])]
            if task_ids and table_exists(conn, "a3_task_receipts"):
                qt = ",".join("?" for _ in task_ids)
                rows = conn.execute(f"SELECT * FROM a3_task_receipts WHERE task_id IN ({qt})", task_ids).fetchall()
                a3_tables["a3_task_receipts"] = [serialize_row(r) for r in rows]

            run_ids = [str(r["id"]) for r in a3_tables.get("a3_runs", [])]
            if run_ids and table_exists(conn, "a3_task_questions"):
                qr = ",".join("?" for _ in run_ids)
                rows = conn.execute(f"SELECT * FROM a3_task_questions WHERE run_id IN ({qr})", run_ids).fetchall()
                a3_tables["a3_task_questions"] = [serialize_row(r) for r in rows]

    # Native v5 stores conversation history directly in `a3_messages` inside `agent.db` (zero checkpoints.db).
    checkpoints_data: dict[str, list[dict[str, Any]]] = {"checkpoints": [], "writes": []}

    upload_root = state.settings.home / "uploads" / project_id
    if upload_root.is_dir():
        for fp in sorted(upload_root.rglob("*")):
            if fp.is_file():
                rel = fp.relative_to(upload_root).as_posix()
                upload_blobs[rel] = fp.read_bytes()

    # Package /knowledge/ingest sources under settings.knowledge_dir into backend/uploads/
    # and rewrite their exported paths so bundle_import accepts them cleanly.
    knowledge_root = state.settings.knowledge_dir.resolve()
    upload_marker = f"/uploads/{project_id}/"
    path_rewrites: dict[str, str] = {}
    for row in a3_tables.get("a3_knowledge_sources", []):
        raw_path = row.get("path")
        if not isinstance(raw_path, str) or not raw_path or upload_marker in raw_path:
            continue
        try:
            resolved = state.a3store.resolve_data_path(raw_path).resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_file() or resolved.is_symlink() or not resolved.is_relative_to(knowledge_root):
            continue
        rel_k = resolved.relative_to(knowledge_root).as_posix()
        rel_upload = f"knowledge_ingest/{rel_k}"
        if rel_upload not in upload_blobs:
            upload_blobs[rel_upload] = resolved.read_bytes()
        rewritten = str((upload_root / rel_upload).resolve())
        path_rewrites[raw_path] = rewritten
        row["path"] = rewritten
    if path_rewrites:
        for row in a3_tables.get("a3_knowledge_chunks", []):
            raw_path = row.get("path")
            if isinstance(raw_path, str) and raw_path in path_rewrites:
                row["path"] = path_rewrites[raw_path]

    return domain_tables, a3_tables, checkpoints_data, artifact_blobs, upload_blobs
