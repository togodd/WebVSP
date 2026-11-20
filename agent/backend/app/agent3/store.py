"""Persistence for threads, events, approvals, knowledge, skills, assets, memory.

Everything lives in the existing agent SQLite database so a thread survives a
backend restart. The event log is append-only: the UI and the model both read it,
and neither rewrites history.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.agent3.models import Approval, Event, MemoryItem, Run, Thread, utcnow

SCHEMA = """
CREATE TABLE IF NOT EXISTS a3_threads (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL,
    status TEXT NOT NULL, last_seq INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS a3_runs (
    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, status TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 0, error TEXT,
    started_at TEXT NOT NULL, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS a3_events (
    thread_id TEXT NOT NULL, seq INTEGER NOT NULL, type TEXT NOT NULL,
    payload TEXT NOT NULL, run_id TEXT, created_at TEXT NOT NULL,
    PRIMARY KEY (thread_id, seq)
);
CREATE TABLE IF NOT EXISTS a3_approvals (
    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, run_id TEXT NOT NULL,
    payload TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
    created_at TEXT NOT NULL, decided_at TEXT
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


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class AgentStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        sqlite_vec = None
        self.vec_enabled = False
        try:
            import sqlite_vec as _sqlite_vec
            sqlite_vec = _sqlite_vec
            self.vec_enabled = True
        except Exception:  # noqa: BLE001 - retrieval falls back to FTS only
            pass
        from app.agent3.embeddings import current as current_embedder

        self.embedder = current_embedder()
        self.vec_rebuilt = False
        with self._connect(load_vec=self.vec_enabled) as connection:
            connection.executescript(SCHEMA)
            if self.vec_enabled:
                self._ensure_vec_table(connection, self.embedder.dim)
        self.migrate_knowledge()
        self.migrate_skills()

    def migrate_skills(self) -> None:
        with self._connect() as connection:
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(a3_skills)")}
            if "state" not in columns:
                connection.execute("ALTER TABLE a3_skills ADD COLUMN state TEXT NOT NULL DEFAULT 'installed'")

    def _ensure_vec_table(self, connection: sqlite3.Connection, dim: int) -> None:
        """(Re)create the vector table when the embedding dimension changes."""
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'vec_chunks'").fetchone()
        if row is not None:
            existing = row["sql"] or ""
            if f"float[{dim}]" in existing:
                return
            # A different provider/dimension: drop and rebuild from the stored chunks.
            connection.execute("DROP TABLE vec_chunks")
            self.vec_rebuilt = True
        connection.execute(
            f"CREATE VIRTUAL TABLE vec_chunks USING vec0("
            f"chunk_id TEXT PRIMARY KEY, project_id TEXT, source_id TEXT, embedding float[{dim}])")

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
        with self._connect() as connection:
            connection.execute("DELETE FROM a3_events WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM a3_runs WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM a3_approvals WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM a3_threads WHERE id = ?", (thread_id,))

    def set_thread_status(self, thread_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE a3_threads SET status = ?, updated_at = ? WHERE id = ?",
                               (status, utcnow().isoformat(), thread_id))

    # ------------------------------------------------------------------- runs

    def create_run(self, thread_id: str) -> Run:
        run = Run(thread_id=thread_id)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_runs (id, thread_id, status, step, started_at) VALUES (?, ?, 'running', 0, ?)",
                (run.id, thread_id, utcnow().isoformat()),
            )
        return run

    def finish_run(self, run_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE a3_runs SET status = ?, error = ?, finished_at = ? WHERE id = ?",
                               (status, error, utcnow().isoformat(), run_id))

    def get_run(self, run_id: str) -> Run | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM a3_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return Run(id=row["id"], thread_id=row["thread_id"], status=row["status"],
                   step=row["step"], started_at=row["started_at"],
                   finished_at=row["finished_at"], error=row["error"])

    def list_runs_by_status(self, status: str) -> list[Run]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_runs WHERE status = ? ORDER BY started_at", (status,)
            ).fetchall()
        return [Run(id=row["id"], thread_id=row["thread_id"], status=row["status"],
                    step=row["step"], started_at=row["started_at"],
                    finished_at=row["finished_at"], error=row["error"]) for row in rows]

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
                row = connection.execute("SELECT last_seq FROM a3_threads WHERE id = ?",
                                         (thread_id,)).fetchone()
                if row is None:
                    raise KeyError(f"thread {thread_id} not found")
                seq = row["last_seq"] + 1
                connection.execute(
                    "INSERT INTO a3_events (thread_id, seq, type, payload, run_id, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (thread_id, seq, type, _json(payload), run_id, utcnow().isoformat()),
                )
                connection.execute("UPDATE a3_threads SET last_seq = ?, updated_at = ? WHERE id = ?",
                                   (seq, utcnow().isoformat(), thread_id))
                connection.commit()
                return Event(thread_id=thread_id, seq=seq, type=type,  # type: ignore[arg-type]
                             payload=payload, run_id=run_id)
            except sqlite3.IntegrityError:
                connection.rollback()
                continue
            finally:
                connection.close()
        raise sqlite3.IntegrityError("could not append event after retries")

    def list_events(self, thread_id: str, after: int = 0, limit: int = 500) -> list[Event]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_events WHERE thread_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (thread_id, after, limit),
            ).fetchall()
        return [Event(thread_id=row["thread_id"], seq=row["seq"], type=row["type"],
                      payload=json.loads(row["payload"]), run_id=row["run_id"],
                      created_at=row["created_at"]) for row in rows]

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

    def save_approval(self, approval: Approval) -> Approval:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_approvals (id, thread_id, run_id, payload, status, reason, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (approval.id, approval.thread_id, approval.run_id,
                 _json(approval.model_dump(mode="json")), approval.status,
                 approval.reason, utcnow().isoformat()),
            )
        return approval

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
                " WHERE id = ? AND status = 'pending'",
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
