"""Shared ZIP safety, SQLite serialization, and UUID remapping primitives for project bundles."""
from __future__ import annotations

import base64
import sqlite3
import zipfile
from typing import Any

from fastapi import HTTPException

BUNDLE_SCHEMA_VERSION = 1
MAX_BUNDLE_UPLOAD_BYTES = 256 * 1024 * 1024
MAX_BUNDLE_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_BUNDLE_FILES = 4000

DOMAIN_TABLES_BY_PROJECT = (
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

A3_TABLES_BY_PROJECT = (
    "a3_threads",
    "a3_grants",
    "a3_memory",
    "a3_assets",
    "a3_skills",
    "a3_knowledge_sources",
    "a3_knowledge_chunks",
    "a3_permission_policy",
)


def safe_zip_relpath(raw: str) -> str | None:
    if not raw or "\x00" in raw or "\\" in raw:
        return None
    norm = raw.lstrip("/")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        return None
    return "/".join(parts)


def read_zip_entry_bounded(
    zf: zipfile.ZipFile, info: zipfile.ZipInfo, remaining: int, *, limit_detail: str
) -> bytes:
    """Stream-decompress a ZIP entry counting actual bytes to stop forged-header zip bombs."""
    if (info.external_attr >> 16) & 0o170000 == 0o120000:
        raise HTTPException(status_code=400, detail=f"Symlink entries are not permitted: {info.filename}")
    chunks: list[bytes] = []
    read_total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            read_total += len(chunk)
            if read_total > remaining:
                raise HTTPException(status_code=413, detail=limit_detail)
            chunks.append(chunk)
    return b"".join(chunks)


def serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in row.keys():
        val = row[key]
        if isinstance(val, (bytes, bytearray, memoryview)):
            out[key] = {"__b64__": base64.b64encode(bytes(val)).decode("ascii")}
        else:
            out[key] = val
    return out


def deserialize_val(val: Any) -> Any:
    if isinstance(val, dict) and list(val.keys()) == ["__b64__"] and isinstance(val["__b64__"], str):
        return base64.b64decode(val["__b64__"])
    return val


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    return row is not None


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def remap_str(val: Any, mapping: dict[str, str]) -> Any:
    if isinstance(val, str) and val in mapping:
        return mapping[val]
    return val


def remap_json_refs(obj: Any, mapping: dict[str, str], rewrite_path=None) -> Any:
    """Recursively remap remapped UUIDs/project IDs and upload paths inside JSON payloads."""
    if isinstance(obj, str):
        if obj in mapping:
            return mapping[obj]
        if rewrite_path is not None:
            return rewrite_path(obj)
        return obj
    if isinstance(obj, list):
        return [remap_json_refs(item, mapping, rewrite_path) for item in obj]
    if isinstance(obj, dict):
        return {
            (mapping[k] if isinstance(k, str) and k in mapping else k): remap_json_refs(v, mapping, rewrite_path)
            for k, v in obj.items()
        }
    return obj


def insert_row(conn: sqlite3.Connection, table: str, row: dict[str, Any], valid_cols: set[str]) -> None:
    cols = [k for k in row.keys() if k in valid_cols]
    if not cols:
        return
    placeholders = ",".join("?" for _ in cols)
    col_sql = ",".join(cols)
    vals = [deserialize_val(row[k]) for k in cols]
    conn.execute(f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})", vals)
