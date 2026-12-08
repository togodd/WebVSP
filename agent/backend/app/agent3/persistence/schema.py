"""Persistence for threads, events, approvals, knowledge, skills, assets, memory.

Everything lives in the existing agent SQLite database so a thread survives a
backend restart. The event log is append-only: the UI and the model both read it,
and neither rewrites history.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS a3_threads (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL,
    status TEXT NOT NULL, last_seq INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, active_run_id TEXT
);
CREATE TABLE IF NOT EXISTS a3_runs (
    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, status TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 0, error TEXT,
    started_at TEXT NOT NULL, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS a3_run_hosts (run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS a3_run_audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL, run_id TEXT NOT NULL,
    kind TEXT NOT NULL, metadata TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS a3_run_audit_by_run ON a3_run_audit(run_id, seq);
CREATE INDEX IF NOT EXISTS a3_run_audit_by_thread ON a3_run_audit(thread_id);
CREATE TABLE IF NOT EXISTS a3_events (
    thread_id TEXT NOT NULL, seq INTEGER NOT NULL, type TEXT NOT NULL,
    payload TEXT NOT NULL, run_id TEXT, created_at TEXT NOT NULL,
    PRIMARY KEY (thread_id, seq)
);
CREATE INDEX IF NOT EXISTS a3_message_client_id
    ON a3_events (thread_id, json_extract(payload, '$.client_message_id'))
    WHERE type = 'user_message';
CREATE TABLE IF NOT EXISTS a3_approvals (
    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, run_id TEXT NOT NULL,
    payload TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
    created_at TEXT NOT NULL, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS a3_provider (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    base_url TEXT NOT NULL, api_key TEXT NOT NULL, model TEXT NOT NULL,
    retry TEXT NOT NULL DEFAULT 'default', updated_at TEXT NOT NULL, active_provider_id TEXT
);
CREATE TABLE IF NOT EXISTS a3_provider_models (
    model_id TEXT PRIMARY KEY, label TEXT NOT NULL, position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_grants (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, thread_id TEXT, tool TEXT NOT NULL,
    scope TEXT NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS a3_memory (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL,
    text TEXT NOT NULL, status TEXT NOT NULL, source_thread TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_assets (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL,
    revision INTEGER NOT NULL, parent_revision INTEGER, artifact_id TEXT NOT NULL,
    sha256 TEXT, units TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_skills (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL,
    version TEXT NOT NULL, path TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0,
    digest TEXT, permissions TEXT, created_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'installed'
);
CREATE TABLE IF NOT EXISTS a3_knowledge_sources (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, collection TEXT NOT NULL,
    path TEXT NOT NULL, sha256 TEXT, version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 1
);
CREATE VIRTUAL TABLE IF NOT EXISTS a3_knowledge_fts USING fts5(
    chunk_id UNINDEXED, source_id UNINDEXED, project_id UNINDEXED,
    path, heading, text, generation UNINDEXED
);
CREATE TABLE IF NOT EXISTS a3_knowledge_chunks (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, project_id TEXT NOT NULL,
    path TEXT NOT NULL, page INTEGER, heading TEXT, text TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 1, ordinal INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS a3_providers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'openai_compat',
    base_url TEXT NOT NULL, api_key TEXT NOT NULL DEFAULT '', default_model TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1, models_json TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_embedder_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT NOT NULL DEFAULT 'lexical',
    base_url TEXT NOT NULL DEFAULT '', api_key TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
    dim INTEGER NOT NULL DEFAULT 256, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_permission_policy (
    project_id TEXT PRIMARY KEY, readonly_compute TEXT NOT NULL DEFAULT 'allow',
    isolated_modeling TEXT NOT NULL DEFAULT 'allow', workspace_write TEXT NOT NULL DEFAULT 'ask',
    live_model_edit TEXT NOT NULL DEFAULT 'ask', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_vision_rounds (
    scope TEXT NOT NULL, iteration INTEGER NOT NULL, report TEXT,
    PRIMARY KEY(scope, iteration)
);
"""


def vision_round_scope(project_id: str, spec_content_hash: str) -> str:
    """Deterministic key tying visual-diff rounds to a project and frozen reference spec."""
    return hashlib.sha256(f"{project_id}:{spec_content_hash}".encode()).hexdigest()


def _vec_dim(table_sql: str) -> int | None:
    import re

    match = re.search(r"float\[(\d+)\]", table_sql)
    return int(match.group(1)) if match else None


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class RunEnqueueConflict(ValueError):
    """The thread is busy, or an idempotency key was used for another message."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
