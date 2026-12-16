"""Atomic transactional backend import and PK remapping for unified project bundles."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.bootstrap import AppState
from app.tasks.runner import new_id

from .bundle_codec import (
    DOMAIN_TABLES_BY_PROJECT,
    insert_row,
    remap_json_refs,
    remap_str,
    safe_zip_relpath,
    table_columns,
    table_exists,
)

logger = logging.getLogger(__name__)


def _remap_json_column(
    row: dict[str, Any],
    table: str,
    col: str,
    id_map: dict[str, str],
    rewrite_upload_path: Any,
    *,
    dict_overrides: dict[str, Any] | None = None,
) -> None:
    raw = row.get(col)
    if not isinstance(raw, str):
        return
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        logger.warning("Skipping JSON reference remapping for %s.%s: %s", table, col, exc)
        return
    if dict_overrides is not None:
        if not isinstance(parsed, dict):
            return
        remapped = remap_json_refs(parsed, id_map, rewrite_upload_path)
        remapped.update(dict_overrides)
        row[col] = json.dumps(remapped, ensure_ascii=False)
        return
    row[col] = json.dumps(remap_json_refs(parsed, id_map, rewrite_upload_path), ensure_ascii=False)


def import_backend_state(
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

    domain_pk_id_tables = (
        "design_revisions", "artifacts", "tasks", "approvals", "events",
        "decisions", "model_calls", "task_events",
    )
    for t in domain_pk_id_tables:
        map_table_ids(domain_tables, t)
    map_table_ids(domain_tables, "tool_executions", col="execution_id")
    for t in (
        "a3_threads", "a3_runs", "a3_approvals", "a3_grants", "a3_memory",
        "a3_assets", "a3_skills", "a3_knowledge_sources", "a3_knowledge_chunks",
        "a3_thread_attachments", "a3_engineering_tasks", "a3_task_questions",
    ):
        map_table_ids(a3_tables, t)

    created_artifacts: list[Path] = []
    upload_root = state.settings.home / "uploads" / new_project_id
    upload_root_resolved = upload_root.resolve()

    def _cleanup_files() -> None:
        shutil.rmtree(upload_root, ignore_errors=True)
        for path in created_artifacts:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def rewrite_upload_path(raw_path: Any, *, strict: bool = False) -> Any:
        if not isinstance(raw_path, str) or not raw_path:
            if strict:
                raise HTTPException(status_code=400, detail="Bundle file entry is missing a valid upload path")
            return raw_path
        marker = f"/uploads/{source_project_id}/"
        if marker in raw_path:
            suffix = raw_path.split(marker, 1)[1]
            safe = safe_zip_relpath(suffix)
            if safe:
                resolved = (upload_root / safe).resolve()
                if resolved.is_relative_to(upload_root_resolved):
                    return str(resolved)
        if strict:
            raise HTTPException(
                status_code=400,
                detail="Bundle contains untrusted external file path outside source project uploads",
            )
        return raw_path

    try:
        for sha, raw in artifact_blobs.items():
            if re.fullmatch(r"[0-9a-f]{64}", sha) and hashlib.sha256(raw).hexdigest() == sha:
                dst = state.artifacts.path_for(sha)
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not dst.is_file():
                    dst.write_bytes(raw)
                    created_artifacts.append(dst)

        for rel, raw in upload_blobs.items():
            safe = safe_zip_relpath(rel)
            if not safe:
                continue
            dst = (upload_root / safe).resolve()
            if not dst.is_relative_to(upload_root_resolved):
                raise HTTPException(status_code=400, detail=f"Unsafe upload path in bundle: {rel}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(raw)

        with state.a3store.open_connection(load_vec=False) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for table in DOMAIN_TABLES_BY_PROJECT + ("task_events",):
                    rows = domain_tables.get(table)
                    if not rows or not table_exists(conn, table):
                        continue
                    cols = set(table_columns(conn, table))
                    for orig in rows:
                        row = dict(orig)
                        if table == "projects":
                            row["id"] = new_project_id
                            if row.get("current_revision_id"):
                                row["current_revision_id"] = remap_str(row["current_revision_id"], id_map)
                            if row.get("status") == "archived":
                                row["status"] = "active"
                        else:
                            if "project_id" in row and row["project_id"] is not None:
                                row["project_id"] = new_project_id
                            if "id" in row and table in domain_pk_id_tables:
                                row["id"] = remap_str(row["id"], id_map)
                            if table == "tool_executions" and "execution_id" in row:
                                row["execution_id"] = remap_str(row["execution_id"], id_map)
                            for fk in ("revision_id", "parent_id", "geometry_artifact_id", "parent_artifact_id", "task_id"):
                                if fk in row:
                                    row[fk] = remap_str(row[fk], id_map)
                            if table == "artifacts":
                                sha = str(row.get("content_hash") or "")
                                overrides: dict[str, Any] = {"id": row["id"], "project_id": new_project_id}
                                # Remap views[*].artifact_id inside blueprint_calibration_json blobs so
                                # imported calibrated blueprints resolve to the newly imported image UUIDs.
                                if row.get("type") == "blueprint_calibration_json" and sha in artifact_blobs:
                                    try:
                                        cal_blob = json.loads(artifact_blobs[sha].decode("utf-8"))
                                    except (UnicodeDecodeError, json.JSONDecodeError):
                                        cal_blob = None
                                    if isinstance(cal_blob, dict) and isinstance(cal_blob.get("views"), dict):
                                        remapped_views: dict[str, Any] = {}
                                        for vk, vc in cal_blob["views"].items():
                                            if isinstance(vc, dict) and isinstance(vc.get("artifact_id"), str):
                                                vc = {**vc, "artifact_id": remap_str(vc["artifact_id"], id_map)}
                                            remapped_views[vk] = vc
                                        cal_blob["views"] = remapped_views
                                        new_raw = json.dumps(cal_blob, allow_nan=False).encode("utf-8")
                                        new_sha = hashlib.sha256(new_raw).hexdigest()
                                        dst = state.artifacts.path_for(new_sha)
                                        dst.parent.mkdir(parents=True, exist_ok=True)
                                        if not dst.is_file():
                                            dst.write_bytes(new_raw)
                                            created_artifacts.append(dst)
                                        sha = new_sha
                                        row["content_hash"] = new_sha
                                        row["size_bytes"] = len(new_raw)
                                        overrides["content_hash"] = new_sha
                                        overrides["size_bytes"] = len(new_raw)
                                new_art_path = str(state.artifacts.path_for(sha)) if sha else row.get("path", "")
                                if sha:
                                    row["path"] = new_art_path
                                    overrides["path"] = new_art_path
                                _remap_json_column(
                                    row, table, "payload", id_map, rewrite_upload_path, dict_overrides=overrides
                                )
                            elif table in {"tasks", "approvals"}:
                                _remap_json_column(
                                    row,
                                    table,
                                    "payload",
                                    id_map,
                                    rewrite_upload_path,
                                    dict_overrides={"id": row["id"], "project_id": new_project_id},
                                )
                            elif table == "design_ledgers":
                                _remap_json_column(
                                    row,
                                    table,
                                    "payload",
                                    id_map,
                                    rewrite_upload_path,
                                    dict_overrides={"project_id": new_project_id},
                                )
                        insert_row(conn, table, row, cols)

                ordered_a3 = (
                    "a3_threads", "a3_runs", "a3_run_audit", "a3_events", "a3_messages", "a3_approvals",
                    "a3_grants", "a3_memory", "a3_assets", "a3_skills",
                    "a3_knowledge_sources", "a3_knowledge_chunks", "a3_permission_policy",
                    "a3_thread_attachments", "a3_engineering_tasks",
                    "a3_task_receipts", "a3_task_questions",
                )
                autoincrement_seq_tables = {"a3_run_audit", "a3_engineering_tasks", "a3_task_questions"}
                for table in ordered_a3:
                    rows = a3_tables.get(table)
                    if not rows or not table_exists(conn, table):
                        continue
                    if table == "a3_messages":
                        rows = sorted(rows, key=lambda r: int(r.get("id") or 0))
                    cols = set(table_columns(conn, table))
                    for orig in rows:
                        row = dict(orig)
                        if table in autoincrement_seq_tables:
                            row.pop("seq", None)
                        if table == "a3_messages":
                            row.pop("id", None)
                        if "project_id" in row and row["project_id"] is not None:
                            row["project_id"] = new_project_id
                        if "id" in row and isinstance(row["id"], str):
                            row["id"] = remap_str(row["id"], id_map)
                        for fk in ("thread_id", "source_thread", "run_id", "source_id", "task_id"):
                            if fk in row:
                                row[fk] = remap_str(row[fk], id_map)
                        if "active_run_id" in row:
                            row["active_run_id"] = None
                        if table == "a3_threads":
                            from app.agent3.provider_config import IMPORTED_PROVIDER_SENTINEL

                            row["provider_id"] = IMPORTED_PROVIDER_SENTINEL
                            row["model_id"] = None
                        if table == "a3_runs":
                            if row.get("status") in {"queued", "running", "waiting_approval", "stopped"}:
                                row["status"] = "cancelled"
                            if "llm_snapshot_json" in row:
                                from app.agent3.provider_config import sanitize_run_snapshot_for_export

                                row["llm_snapshot_json"] = sanitize_run_snapshot_for_export(row.get("llm_snapshot_json"))
                        if table in {"a3_skills", "a3_knowledge_sources"} and "path" in row:
                            row["path"] = rewrite_upload_path(row["path"], strict=True)
                        if table == "a3_knowledge_chunks" and "path" in row and isinstance(row["path"], str):
                            row["path"] = rewrite_upload_path(row["path"], strict=False)
                        if table == "a3_assets" and "artifact_id" in row:
                            aid = row["artifact_id"]
                            if isinstance(aid, str) and f"/uploads/{source_project_id}/" in aid:
                                row["artifact_id"] = rewrite_upload_path(aid, strict=True)
                            else:
                                row["artifact_id"] = remap_str(aid, id_map)
                        if table in {
                            "a3_engineering_tasks",
                            "a3_task_receipts",
                            "a3_events",
                            "a3_messages",
                            "a3_approvals",
                            "a3_task_questions",
                            "a3_run_audit",
                        }:
                            for jcol in ("data", "payload", "metadata", "metadata_json", "tool_calls_json"):
                                _remap_json_column(row, table, jcol, id_map, rewrite_upload_path)
                        if table == "a3_messages":
                            if "artifact_ref" in row and isinstance(row["artifact_ref"], str):
                                row["artifact_ref"] = remap_str(row["artifact_ref"], id_map)
                            if row.get("role") == "tool" and isinstance(row.get("content"), str) and row["content"].strip():
                                _remap_json_column(row, table, "content", id_map, rewrite_upload_path)
                            if isinstance(row.get("tool_calls_json"), str) and row["tool_calls_json"].strip():
                                try:
                                    tcs = json.loads(row["tool_calls_json"])
                                    if isinstance(tcs, list):
                                        for tc in tcs:
                                            if isinstance(tc, dict) and not tc.get("parse_error") and isinstance(tc.get("arguments"), dict):
                                                tc["raw_arguments"] = json.dumps(tc["arguments"], ensure_ascii=False)
                                        row["tool_calls_json"] = json.dumps(tcs, ensure_ascii=False)
                                except ValueError:
                                    pass
                        insert_row(conn, table, row, cols)

                if a3_tables.get("a3_knowledge_chunks") and table_exists(conn, "a3_knowledge_fts"):
                    conn.execute("DELETE FROM a3_knowledge_fts WHERE project_id = ?", (new_project_id,))
                    conn.execute(
                        "INSERT INTO a3_knowledge_fts(chunk_id, source_id, project_id, path, heading, text, generation) "
                        "SELECT id, source_id, project_id, path, COALESCE(heading, ''), text, generation "
                        "FROM a3_knowledge_chunks WHERE project_id = ?",
                        (new_project_id,),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    except HTTPException:
        _cleanup_files()
        raise
    except sqlite3.IntegrityError as exc:
        _cleanup_files()
        raise HTTPException(status_code=400, detail=f"Bundle contains conflicting primary keys: {exc}") from exc
    except Exception:
        _cleanup_files()
        raise

    if a3_tables.get("a3_knowledge_chunks") and getattr(state.a3store, "vec_available", False):
        from app.agent3 import knowledge

        try:
            knowledge.reindex(state.a3store, new_project_id)
        except Exception as exc:  # noqa: BLE001 - FTS5 index stays available if embedder is offline
            logger.warning("Best-effort vec_chunks reindex skipped after bundle import: %s", exc)

    # Legacy LangGraph checkpoints in older bundles are intentionally ignored;
    # native v5 threads hydrate from `a3_messages` (or automatically from `a3_events`).
    _ = checkpoints_data

    project = state.database.get_project(new_project_id)
    if project is None:
        raise RuntimeError(f"Imported project {new_project_id} missing after commit")
    stats = {
        "threads": len(a3_tables.get("a3_threads", [])),
        "events": len(a3_tables.get("a3_events", [])),
        "artifacts": len(domain_tables.get("artifacts", [])),
        "knowledge_sources": len(a3_tables.get("a3_knowledge_sources", [])),
    }
    return project.model_dump(mode="json"), stats
