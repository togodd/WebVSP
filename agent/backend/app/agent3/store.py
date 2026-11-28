"""Persistence for threads, events, approvals, knowledge, skills, assets, memory.

Everything lives in the existing agent SQLite database so a thread survives a
backend restart. The event log is append-only: the UI and the model both read it,
and neither rewrites history.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from app.agent3.models import Approval, Event, MemoryItem, Run, Thread, utcnow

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
    retry TEXT NOT NULL DEFAULT 'default', updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_provider_models (
    model_id TEXT PRIMARY KEY, label TEXT NOT NULL, position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_grants (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, thread_id TEXT, tool TEXT NOT NULL,
    scope TEXT NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS a3_verifications (
    project_id TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL,
    detail TEXT NOT NULL, evidence TEXT, checked_at TEXT NOT NULL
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
"""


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


class AgentStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        sqlite_vec = None
        self.vec_enabled = False
        self.vec_available = False
        try:
            import sqlite_vec as _sqlite_vec
            sqlite_vec = _sqlite_vec
            self.vec_enabled = True
            self.vec_available = True
        except Exception:  # noqa: BLE001 - retrieval falls back to FTS only
            pass
        from app.agent3.embeddings import current as current_embedder

        self.embedder = current_embedder()
        self.vec_rebuilt = False
        self.vec_mismatch: dict[str, Any] | None = None
        with self._connect(load_vec=self.vec_enabled) as connection:
            connection.executescript(SCHEMA)
            if self.vec_enabled:
                self._ensure_vec_table(connection, self.embedder.dim)
        self.migrate_knowledge()
        self.migrate_skills()
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(a3_threads)")}
            if "active_run_id" not in columns:
                connection.execute("ALTER TABLE a3_threads ADD COLUMN active_run_id TEXT")

    def migrate_skills(self) -> None:
        with self._connect() as connection:
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(a3_skills)")}
            if "state" not in columns:
                connection.execute("ALTER TABLE a3_skills ADD COLUMN state TEXT NOT NULL DEFAULT 'installed'")

    def _ensure_vec_table(self, connection: sqlite3.Connection, dim: int) -> None:
        """Create the vector table, or step aside when its dimension no longer matches.

        The embedding provider is resolved at startup. A deployment where the local
        model is briefly unreachable falls back to lexical embeddings; dropping the
        stored vectors then would silently discard an index that comes back with the
        provider. Retrieval stays on FTS until an explicit reindex rebuilds it.
        """
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'vec_chunks'").fetchone()
        if row is not None:
            existing = row["sql"] or ""
            if f"float[{dim}]" in existing:
                return
            self.vec_enabled = False
            self.vec_mismatch = {"stored_dim": _vec_dim(existing), "provider_dim": dim,
                                 "next_action": "reindex when the original embedding provider is available"}
            return
        connection.execute(
            f"CREATE VIRTUAL TABLE vec_chunks USING vec0("
            f"chunk_id TEXT PRIMARY KEY, project_id TEXT, source_id TEXT, embedding float[{dim}])")

    def resolve_data_path(self, raw: str | Path) -> Path:
        """Locate a stored file after the data directory moved (host ↔ container).

        Paths are written when a source is installed or ingested, so they keep the
        absolute prefix of the process that recorded them. A deployment that mounts the
        same data at another location (Docker uses /data) would otherwise lose every
        skill and upload. Relative paths resolve under the current home; an absolute
        path that no longer exists is re-rooted by the portion after `.data/`.
        """
        value = str(raw)
        path = Path(value)
        if path.exists():
            return path
        home = self.path.parent
        if not path.is_absolute():
            candidate = home / path
            if candidate.exists():
                return candidate
        marker = value.rfind("/.data/")
        if marker >= 0:
            candidate = home / value[marker + len("/.data/"):]
            if candidate.exists():
                return candidate
        return path

    def rebuild_vec_table(self, dim: int) -> None:
        """Replace the vector table at the current provider's dimension (explicit reindex)."""
        if not getattr(self, "vec_available", False):
            raise ValueError("the sqlite-vec extension is unavailable")
        with self._connect(load_vec=True) as connection:
            connection.execute("DROP TABLE IF EXISTS vec_chunks")
            connection.execute(
                f"CREATE VIRTUAL TABLE vec_chunks USING vec0("
                f"chunk_id TEXT PRIMARY KEY, project_id TEXT, source_id TEXT, embedding float[{dim}])")
        self.vec_enabled = True
        self.vec_rebuilt = True
        self.vec_mismatch = None

    def migrate_knowledge(self) -> None:
        """Add generation columns to databases created before generations existed."""
        with self._connect() as connection:
            for table in ("a3_knowledge_sources", "a3_knowledge_chunks"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                if "generation" not in columns:
                    connection.execute(
                        f"ALTER TABLE {table} ADD COLUMN generation INTEGER NOT NULL DEFAULT 1")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(a3_knowledge_chunks)")}
            if "ordinal" not in columns:
                connection.execute(
                    "ALTER TABLE a3_knowledge_chunks ADD COLUMN ordinal INTEGER NOT NULL DEFAULT 0")

    def _connect(self, load_vec: bool | None = None) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        # WAL is persistent per database. Reassigning it on every connection
        # can race active transactions even when the mode is already WAL.
        if connection.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
            connection.execute("PRAGMA journal_mode=WAL")
        if load_vec is None:
            load_vec = getattr(self, "vec_enabled", False)
        if load_vec:
            try:
                import sqlite_vec

                connection.enable_load_extension(True)
                sqlite_vec.load(connection)
                connection.enable_load_extension(False)
            except Exception:  # noqa: BLE001 - a build without the extension still works
                pass
        return connection

    # ---------------------------------------------------------------- threads

    def create_thread(self, project_id: str, title: str = "新会话") -> Thread:
        thread = Thread(project_id=project_id, title=title)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_threads (id, project_id, title, status, last_seq, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 0, ?, ?)",
                (thread.id, project_id, title, "idle", utcnow().isoformat(), utcnow().isoformat()),
            )
        return thread

    def get_thread(self, thread_id: str) -> Thread | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM a3_threads WHERE id = ?", (thread_id,)).fetchone()
        return self._thread(row) if row else None

    def list_threads(self, project_id: str) -> list[Thread]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_threads WHERE project_id = ? ORDER BY updated_at DESC",
                (project_id,),
            ).fetchall()
        return [self._thread(row) for row in rows]

    def _thread(self, row: sqlite3.Row) -> Thread:
        return Thread(id=row["id"], project_id=row["project_id"], title=row["title"],
                      status=row["status"], last_seq=row["last_seq"],
                      created_at=row["created_at"], updated_at=row["updated_at"])

    def rename_thread(self, thread_id: str, title: str) -> Thread | None:
        with self._connect() as connection:
            connection.execute("UPDATE a3_threads SET title = ?, updated_at = ? WHERE id = ?",
                               (title[:120], utcnow().isoformat(), thread_id))
        return self.get_thread(thread_id)

    def delete_thread(self, thread_id: str) -> None:
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT t.status AS phase, r.status AS owner FROM a3_threads t LEFT JOIN a3_runs r"
                                     " ON t.active_run_id=r.id WHERE t.id=?", (thread_id,)).fetchone()
            if row is None:
                raise KeyError(thread_id)
            if row["phase"] in {'queued', 'running', 'waiting_approval', 'waiting_question'} or row["owner"] in {'queued', 'running', 'waiting_approval'}:
                raise RunEnqueueConflict("THREAD_RUNNING", "会话仍有活跃任务；先停止再删除")
            connection.execute("DELETE FROM a3_events WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM a3_run_audit WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM a3_run_hosts WHERE run_id IN (SELECT id FROM a3_runs WHERE thread_id = ?)", (thread_id,))
            connection.execute("DELETE FROM a3_runs WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM a3_approvals WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM a3_threads WHERE id = ?", (thread_id,))

    def set_thread_status(self, thread_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE a3_threads SET status = ?, updated_at = ? WHERE id = ?",
                               (status, utcnow().isoformat(), thread_id))

    # ------------------------------------------------------------------- runs

    @staticmethod
    def _insert_run(connection: sqlite3.Connection, run: Run, browser_session_id: str | None) -> None:
        connection.execute(
            "INSERT INTO a3_runs (id, thread_id, status, step, started_at) VALUES (?, ?, ?, 0, ?)",
            (run.id, run.thread_id, run.status, run.started_at.isoformat()),
        )
        if browser_session_id:
            connection.execute("INSERT INTO a3_run_hosts (run_id, session_id) VALUES (?, ?)",
                               (run.id, browser_session_id))

    def create_run(self, thread_id: str, browser_session_id: str | None = None) -> Run:
        run = Run(thread_id=thread_id)
        with self._connect() as connection:
            self._insert_run(connection, run, browser_session_id)
        return run

    def enqueue_run(self, thread_id: str, browser_session_id: str | None = None, *,
                    message: dict[str, Any] | None = None,
                    validate: Callable[[], None] | None = None) -> tuple[Run, Event | None, bool]:
        """Reserve the thread, persisting the run and its receipt before publishing to the queue.

        A retry of an accepted message returns that run and event without publishing again.
        `validate` may report a previously collected input error; it must not open a writer.
        """
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute(
                "SELECT status, active_run_id FROM a3_threads WHERE id = ?", (thread_id,),
            ).fetchone()
            if thread is None:
                raise KeyError(thread_id)
            client_id = message.get("client_message_id") if message else None
            if client_id is not None:
                # Keep old databases readable even if earlier versions let an ID through twice.
                prior = connection.execute(
                    "SELECT e.* FROM a3_events e JOIN a3_runs r ON r.id = e.run_id AND r.thread_id = e.thread_id"
                    " WHERE e.thread_id = ? AND e.type = 'user_message'"
                    " AND json_extract(e.payload, '$.client_message_id') = ? ORDER BY e.seq LIMIT 1",
                    (thread_id, client_id),
                ).fetchone()
                if prior:
                    original = self._event(prior)
                    if (original.payload.get("text") != message["text"]
                            or original.payload.get("attachment_ids", []) != message.get("attachment_ids", [])):
                        raise RunEnqueueConflict("CLIENT_MESSAGE_ID_CONFLICT", "该消息 ID 已用于不同的正文或附件")
                    run = connection.execute("SELECT * FROM a3_runs WHERE id = ?", (original.run_id,)).fetchone()
                    return self._run(run), original, False

            owner = connection.execute("SELECT status FROM a3_runs WHERE id = ? AND thread_id = ?",
                                       (thread["active_run_id"], thread_id)).fetchone()
            busy = owner is not None and owner["status"] in {"queued", "running", "waiting_approval"}
            if message is None:
                if busy or thread["status"] not in {"paused", "failed", "idle", "waiting_browser"}:
                    raise RunEnqueueConflict("NOT_PAUSED", "当前会话尚不可继续；请等待这一轮结束")
            elif busy or thread["status"] in {"queued", "running", "waiting_approval", "waiting_question"}:
                raise RunEnqueueConflict("RUN_IN_PROGRESS", "这一轮还没结束；请回答待处理问题、停止或等待")
            if validate is not None:
                validate()

            run = Run(thread_id=thread_id, status="queued")
            self._insert_run(connection, run, browser_session_id)
            connection.execute("UPDATE a3_threads SET status = 'queued', active_run_id = ? WHERE id = ?",
                               (run.id, thread_id))
            self._append_event(connection, thread_id, "run_state",
                               {"status": "resumed" if message is None else "queued"}, run.id)
            receipt = (self._append_event(connection, thread_id, "user_message", message, run.id)
                       if message is not None else None)
            return run, receipt, True

    def claim_queued_run(self, thread_id: str, run_id: str) -> bool:
        """Take the first execution of a queued owner, never a duplicate queue item."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                "UPDATE a3_runs SET status = 'running', started_at = ? WHERE id = ? AND thread_id = ?"
                " AND status = 'queued' AND EXISTS (SELECT 1 FROM a3_threads"
                " WHERE id = ? AND active_run_id = ? AND status = 'queued')",
                (utcnow().isoformat(), run_id, thread_id, thread_id, run_id),
            )
            if updated.rowcount != 1:
                return False
            connection.execute("UPDATE a3_threads SET status = 'running', updated_at = ? WHERE id = ?",
                               (utcnow().isoformat(), thread_id))
            return True

    def mark_execution_phase(self, thread_id: str, run_id: str, status: str, *, renew: bool = False) -> bool:
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute(
                "UPDATE a3_threads SET status=?, updated_at=? WHERE id=? AND (active_run_id IS NULL OR active_run_id=?)"
                " AND EXISTS (SELECT 1 FROM a3_runs WHERE id=? AND thread_id=? AND status='running')",
                (status, utcnow().isoformat(), thread_id, run_id, run_id, thread_id),
            ).rowcount
            if changed and renew:
                connection.execute("UPDATE a3_runs SET started_at=? WHERE id=?", (utcnow().isoformat(), run_id))
            return changed == 1

    def finish_queued_run(self, thread_id: str, status: str, reason: str, *, run_id: str | None = None) -> str | None:
        """Stop an unclaimed owner (or retire it at startup) before it can execute."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute("SELECT active_run_id FROM a3_threads WHERE id = ? AND status = 'queued'",
                                        (thread_id,)).fetchone()
            owner = thread["active_run_id"] if thread else None
            if owner is None or (run_id is not None and owner != run_id):
                return None
            updated = connection.execute(
                "UPDATE a3_runs SET status = ?, error = ?, finished_at = ?"
                " WHERE id = ? AND thread_id = ? AND status = 'queued'",
                (status, reason, utcnow().isoformat(), owner, thread_id),
            )
            if updated.rowcount != 1:
                return None
            connection.execute("UPDATE a3_threads SET status = 'paused' WHERE id = ?", (thread_id,))
            self._append_event(connection, thread_id, "run_state",
                               {"status": "cancelled" if status == "cancelled" else "paused", "reason": reason}, owner)
            return owner

    def finish_execution(self, thread_id: str, run_id: str, run_status: str, thread_status: str, *,
                         reason: str | None = None, task_status: str | None = None,
                         checkpoint: dict[str, Any] | None = None, expected_activity: tuple[str, str | None] | None = None,
                         failure_details: dict[str, Any] | None = None) -> bool:
        """Complete/suspend one executing owner and publish its coherent final state."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT t.active_run_id, t.status AS phase, r.status, r.started_at FROM a3_threads t"
                                     " JOIN a3_runs r ON r.thread_id=t.id WHERE t.id=? AND r.id=?", (thread_id, run_id)).fetchone()
            if not row or row["active_run_id"] not in (None, run_id) or row["status"] != "running" or row["phase"] != "running":
                return False
            if expected_activity is not None:
                last = connection.execute("SELECT created_at FROM a3_events WHERE thread_id=? AND run_id=? ORDER BY seq DESC LIMIT 1",
                                          (thread_id, run_id)).fetchone()
                if (self._run_started(row["started_at"]), last["created_at"] if last else None) != expected_activity:
                    return False
            now = utcnow().isoformat()
            connection.execute("UPDATE a3_runs SET status=?, error=?, finished_at=? WHERE id=?", (run_status, reason, now, run_id))
            connection.execute("UPDATE a3_threads SET status=? WHERE id=?", (thread_status, thread_id))
            if task_status and connection.execute("SELECT 1 FROM sqlite_master WHERE name='a3_engineering_tasks'").fetchone():
                from app.agent3.task_state import EngineeringTaskStore
                task = EngineeringTaskStore._current(connection, thread_id)
                if task and task["status"] not in {"stopped", "completed"}:
                    task.update(status=task_status, version=task["version"] + 1, updated_at=now)
                    if checkpoint is not None:
                        task["checkpoint"] = {**(task.get("checkpoint") or {}), **checkpoint}
                    task = EngineeringTaskStore._save_task(connection, task)
                    self._append_event(connection, thread_id, "task_progress", {"task": task}, run_id)
            if run_status == "failed" and reason:
                self._append_event(connection, thread_id, "error", {**(failure_details or {}), "message": reason}, run_id)
            self._append_event(connection, thread_id, "run_state", {"status": thread_status, **({"reason": reason} if reason else {})}, run_id)
            return True

    @staticmethod
    def _run_started(raw: str) -> str:
        from datetime import datetime
        return datetime.fromisoformat(raw).isoformat()

    def can_dispatch(self, thread_id: str, run_id: str) -> bool:
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute(
                "SELECT t.active_run_id, r.status FROM a3_threads t JOIN a3_runs r ON r.thread_id=t.id "
                "WHERE t.id=? AND r.id=?", (thread_id, run_id),
            ).fetchone()
        return bool(row and row["active_run_id"] in (None, run_id) and row["status"] == "running")

    def stop_runs(self, thread_id: str, reason: str, *, task_status: str = "stopped") -> list[str]:
        """Retire the durable owner and its unconsumed human decisions in one transaction."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute("SELECT active_run_id FROM a3_threads WHERE id=?", (thread_id,)).fetchone()
            if not thread:
                return []
            rows = connection.execute("SELECT id FROM a3_runs WHERE thread_id=? AND status IN ('queued','running','waiting_approval')",
                                      (thread_id,)).fetchall()
            ids = [row["id"] for row in rows if thread["active_run_id"] in (None, row["id"])]
            now = utcnow()
            for run_id in ids:
                connection.execute("UPDATE a3_runs SET status='cancelled', error=?, finished_at=? WHERE id=?", (reason, now.isoformat(), run_id))
                for row in connection.execute("SELECT payload FROM a3_approvals WHERE run_id=? AND status='pending'", (run_id,)).fetchall():
                    approval = Approval.model_validate(json.loads(row["payload"]))
                    approval.status, approval.decided_at = "expired", now
                    connection.execute("UPDATE a3_approvals SET status='expired', decided_at=?, payload=? WHERE id=?",
                                       (now.isoformat(), _json(approval.model_dump(mode="json")), approval.id))
                    self._append_event(connection, thread_id, "approval_decided",
                                       {"approval_id": approval.id, "approved": False, "expired": True}, run_id)
                # The task store can be empty on an older database.
                if connection.execute("SELECT 1 FROM sqlite_master WHERE name='a3_task_questions'").fetchone():
                    connection.execute("UPDATE a3_task_questions SET status='expired', data=json_set(data,'$.status','expired')"
                                       " WHERE run_id=? AND status IN ('pending','answered')", (run_id,))
                self._append_event(connection, thread_id, "run_state", {"status": "cancelled", "reason": reason}, run_id)
            if ids:
                connection.execute("UPDATE a3_threads SET status='paused' WHERE id=?", (thread_id,))
                if connection.execute("SELECT 1 FROM sqlite_master WHERE name='a3_engineering_tasks'").fetchone():
                    from app.agent3.task_state import EngineeringTaskStore
                    task = EngineeringTaskStore._current(connection, thread_id)
                    if task and task["status"] != "completed":
                        task.update(status=task_status, version=task["version"] + 1, updated_at=now.isoformat())
                        task = EngineeringTaskStore._save_task(connection, task)
                        self._append_event(connection, thread_id, "task_progress", {"task": task}, ids[-1])
            return ids

    def set_run_host(self, run_id: str, session_id: str) -> None:
        """Rebind a run after its tab reconnected under a new engine session."""
        with self._connect() as connection:
            self._set_run_host(connection, run_id, session_id)

    @staticmethod
    def _set_run_host(connection: sqlite3.Connection, run_id: str, session_id: str) -> None:
        connection.execute(
            "INSERT INTO a3_run_hosts (run_id, session_id) VALUES (?, ?)"
            " ON CONFLICT(run_id) DO UPDATE SET session_id = excluded.session_id",
            (run_id, session_id),
        )

    def run_host(self, run_id: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute("SELECT session_id FROM a3_run_hosts WHERE run_id = ?", (run_id,)).fetchone()
        return row["session_id"] if row else None

    def finish_run(self, run_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE a3_runs SET status = ?, error = ?, finished_at = ? WHERE id = ?"
                               " AND status IN ('queued','running','waiting_approval')",
                               (status, error, utcnow().isoformat(), run_id))

    def get_run(self, run_id: str) -> Run | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM a3_runs WHERE id = ?", (run_id,)).fetchone()
        return self._run(row) if row else None

    @staticmethod
    def _run(row: sqlite3.Row) -> Run:
        return Run(id=row["id"], thread_id=row["thread_id"], status=row["status"],
                   step=row["step"], started_at=row["started_at"],
                   finished_at=row["finished_at"], error=row["error"])

    def list_runs_by_status(self, status: str) -> list[Run]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_runs WHERE status = ? ORDER BY started_at", (status,)
            ).fetchall()
        return [self._run(row) for row in rows]

    # ----------------------------------------------------------------- events

    def append_event(self, thread_id: str, type: str, payload: dict[str, Any],
                     run_id: str | None = None) -> Event:
        """Append one event with an atomic sequence number.

        The worker and an HTTP request (for example a stop) can append at the same
        time; reading `last_seq` outside a write transaction lets both pick the same
        number and one insert dies. BEGIN IMMEDIATE serialises them.
        """
        for attempt in range(5):
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                event = self._append_event(connection, thread_id, type, payload, run_id)
                connection.commit()
                return event
            except sqlite3.IntegrityError:
                connection.rollback()
                continue
            finally:
                connection.close()
        raise sqlite3.IntegrityError("could not append event after retries")

    @staticmethod
    def _append_event(connection: sqlite3.Connection, thread_id: str, type: str,
                      payload: dict[str, Any], run_id: str | None) -> Event:
        """Append under the caller's write transaction, including its sequence update."""
        row = connection.execute("SELECT last_seq FROM a3_threads WHERE id = ?", (thread_id,)).fetchone()
        if row is None:
            raise KeyError(thread_id)
        seq = row["last_seq"] + 1
        now = utcnow()
        connection.execute(
            "INSERT INTO a3_events (thread_id, seq, type, payload, run_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (thread_id, seq, type, _json(payload), run_id, now.isoformat()),
        )
        connection.execute("UPDATE a3_threads SET last_seq = ?, updated_at = ? WHERE id = ?",
                           (seq, now.isoformat(), thread_id))
        return Event(thread_id=thread_id, seq=seq, type=type,  # type: ignore[arg-type]
                     payload=payload, run_id=run_id, created_at=now)

    @staticmethod
    def _event(row: sqlite3.Row) -> Event:
        return Event(thread_id=row["thread_id"], seq=row["seq"], type=row["type"],
                     payload=json.loads(row["payload"]), run_id=row["run_id"], created_at=row["created_at"])

    def run_user_message(self, thread_id: str, run_id: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM a3_events WHERE thread_id = ? AND run_id = ? AND type = 'user_message' "
                "ORDER BY seq DESC LIMIT 1", (thread_id, run_id),
            ).fetchone()
        return str(json.loads(row["payload"]).get("text", "")) if row else None

    def run_activity(self, thread_id: str, run_id: str) -> str | None:
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute("SELECT created_at FROM a3_events WHERE thread_id=? AND run_id=? ORDER BY seq DESC LIMIT 1",
                                     (thread_id, run_id)).fetchone()
        return row["created_at"] if row else None

    def last_event_at(self, thread_id: str) -> str | None:
        """Timestamp of the newest event: inactivity is what tells a stuck run apart."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT created_at FROM a3_events WHERE thread_id = ? ORDER BY seq DESC LIMIT 1",
                (thread_id,)).fetchone()
        return row["created_at"] if row is not None else None

    def run_tool_results(self, thread_id: str, run_id: str, tool: str) -> list[Event]:
        """Read one tool's receipts without scanning/paging unrelated thread history."""
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "SELECT * FROM a3_events WHERE thread_id=? AND run_id=? AND type='tool_result' "
                "AND json_extract(payload, '$.tool')=? ORDER BY seq", (thread_id, run_id, tool),
            ).fetchall()
        return [self._event(row) for row in rows]

    def list_events(self, thread_id: str, after: int = 0, limit: int = 500) -> list[Event]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_events WHERE thread_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (thread_id, after, limit),
            ).fetchall()
        return [self._event(row) for row in rows]

    # ---------------------------------------------------------- operational audit

    def append_audit(self, thread_id: str, run_id: str, kind: str, metadata: dict[str, Any]) -> None:
        content = _json(metadata)
        if len(content.encode("utf-8")) > 16_384:
            raise ValueError("Audit metadata is not bounded")
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("INSERT INTO a3_run_audit(thread_id,run_id,kind,metadata,created_at) "
                               "SELECT thread_id,id,?,?,? FROM a3_runs WHERE id=? AND thread_id=?",
                               (kind, content, utcnow().isoformat(), run_id, thread_id))

    def read_audit(self, run_id: str, after: int, limit: int) -> tuple[bool, list[dict[str, Any]], int | None]:
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute("SELECT seq,kind,metadata,created_at FROM a3_run_audit "
                                      "WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?", (run_id, after, limit + 1)).fetchall()
            recorded = bool(rows) or bool(connection.execute("SELECT 1 FROM a3_run_audit WHERE run_id=? LIMIT 1", (run_id,)).fetchone())
        items = [{"seq": row["seq"], "kind": row["kind"], "created_at": row["created_at"],
                  "metadata": json.loads(row["metadata"])} for row in rows[:limit]]
        return recorded, items, items[-1]["seq"] if len(rows) > limit else None

    # ---------------------------------------------------------------- grants

    def add_grant(self, project_id: str, thread_id: str | None, tool: str,
                  scope: str) -> dict[str, Any]:
        import uuid

        grant_id = uuid.uuid4().hex[:12]
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_grants (id, project_id, thread_id, tool, scope, created_at)"
                " VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (grant_id, project_id, thread_id, tool, scope))
        return {"id": grant_id, "project_id": project_id, "thread_id": thread_id,
                "tool": tool, "scope": scope}

    def list_grants(self, project_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_grants WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,)).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------- provider

    def provider_settings(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM a3_provider WHERE id = 1").fetchone()
            models = connection.execute(
                "SELECT model_id, label FROM a3_provider_models ORDER BY position").fetchall()
        if row is None:
            return None
        return {"base_url": row["base_url"], "api_key": row["api_key"], "model": row["model"],
                "retry": row["retry"], "models": [dict(item) for item in models]}

    def save_provider(self, base_url: str, api_key: str, model: str, retry: str,
                      models: list[dict[str, str]]) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_provider (id, base_url, api_key, model, retry, updated_at)"
                " VALUES (1, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
                " base_url = excluded.base_url, api_key = excluded.api_key, model = excluded.model,"
                " retry = excluded.retry, updated_at = excluded.updated_at",
                (base_url, api_key, model, retry, utcnow().isoformat()))
            connection.execute("DELETE FROM a3_provider_models")
            for position, item in enumerate(models):
                connection.execute(
                    "INSERT OR REPLACE INTO a3_provider_models (model_id, label, position) VALUES (?, ?, ?)",
                    (item["id"], item.get("label") or item["id"], position))

    def granted_tools(self, project_id: str, thread_id: str) -> set[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT tool FROM a3_grants WHERE project_id = ?"
                " AND (scope = 'project' OR thread_id = ?)", (project_id, thread_id)).fetchall()
        return {row["tool"] for row in rows}

    def delete_grant(self, grant_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM a3_grants WHERE id = ?", (grant_id,))

    # -------------------------------------------------------------- approvals

    def publish_approval(self, approval: Approval) -> bool:
        """Publish a native interrupt once, only while its run still owns the thread."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute("SELECT t.active_run_id FROM a3_threads t JOIN a3_runs r ON r.thread_id=t.id"
                                        " WHERE t.id=? AND r.id=? AND r.status='running'",
                                        (approval.thread_id, approval.run_id)).fetchone()
            if not thread or thread["active_run_id"] not in (None, approval.run_id):
                return False
            if approval.interrupt_id and connection.execute(
                    "SELECT 1 FROM a3_approvals WHERE run_id=? AND json_extract(payload,'$.interrupt_id')=? LIMIT 1",
                    (approval.run_id, approval.interrupt_id)).fetchone():
                connection.execute("UPDATE a3_threads SET status='waiting_approval' WHERE id=?", (approval.thread_id,))
                return False
            connection.execute(
                "INSERT INTO a3_approvals (id, thread_id, run_id, payload, status, reason, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (approval.id, approval.thread_id, approval.run_id,
                 _json(approval.model_dump(mode="json")), approval.status,
                 approval.reason, utcnow().isoformat()),
            )
            self._append_event(connection, approval.thread_id, "approval_requested", {
                "approval_id": approval.id, "tool": approval.call.name, "args": approval.call.arguments,
                "call_id": approval.call.id, "framework": "langchain",
            }, approval.run_id)
            connection.execute("UPDATE a3_threads SET status='waiting_approval' WHERE id=?", (approval.thread_id,))
            return True

    def get_approval(self, approval_id: str) -> Approval | None:
        with self._connect() as connection:
            row = connection.execute("SELECT payload FROM a3_approvals WHERE id = ?", (approval_id,)).fetchone()
        return Approval.model_validate(json.loads(row["payload"])) if row else None

    def claim_approval(self, approval_id: str, approved: bool) -> Approval | None:
        """Atomically move a pending approval to decided; returns None if already used.

        Two concurrent or repeated decisions must not both dispatch the tool, so the
        status transition is the claim: only the caller that wins it may execute.
        """
        approval = self.get_approval(approval_id)
        if approval is None:
            return None
        approval.status = "approved" if approved else "denied"
        approval.decided_at = utcnow()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE a3_approvals SET status = ?, decided_at = ?, payload = ?"
                " WHERE id = ? AND status = 'pending' AND EXISTS (SELECT 1 FROM a3_runs r "
                " JOIN a3_threads t ON r.thread_id=t.id WHERE r.id=a3_approvals.run_id AND r.status='running' "
                " AND t.status='waiting_approval' AND (t.active_run_id IS NULL OR t.active_run_id=r.id))",
                (approval.status, approval.decided_at.isoformat(),
                 _json(approval.model_dump(mode="json")), approval_id),
            )
            if cursor.rowcount != 1:
                return None
        return approval

    def decide_approval(self, approval_id: str, approved: bool) -> Approval | None:
        approval = self.get_approval(approval_id)
        if approval is None:
            return None
        approval.status = "approved" if approved else "denied"
        approval.decided_at = utcnow()
        with self._connect() as connection:
            connection.execute("UPDATE a3_approvals SET status = ?, decided_at = ?, payload = ? WHERE id = ?",
                               (approval.status, approval.decided_at.isoformat(),
                                _json(approval.model_dump(mode="json")), approval_id))
        return approval

    # ----------------------------------------------------------------- memory

    def save_memory(self, item: MemoryItem) -> MemoryItem:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_memory (id, project_id, kind, text, status, source_thread, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (item.id, item.project_id, item.kind, item.text, item.status,
                 item.source_thread, item.created_at.isoformat()),
            )
        return item

    def list_memory(self, project_id: str, status: str | None = None) -> list[MemoryItem]:
        query = "SELECT * FROM a3_memory WHERE project_id = ?"
        params: list[Any] = [project_id]
        if status:
            query += " AND status = ?"
            params.append(status)
        with self._connect() as connection:
            rows = connection.execute(query + " ORDER BY created_at DESC", params).fetchall()
        return [MemoryItem(id=row["id"], project_id=row["project_id"], kind=row["kind"],
                           text=row["text"], status=row["status"],
                           source_thread=row["source_thread"], created_at=row["created_at"])
                for row in rows]

    def set_memory_status(self, item_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE a3_memory SET status = ? WHERE id = ?", (status, item_id))
