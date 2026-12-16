"""Agent store assembly and connection ownership."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from .event_bus import ThreadEventBus
from .persistence.audit_repo import AuditRepo
from .persistence.resources_repo import ResourcesRepo
from .persistence.schema import SCHEMA, _vec_dim
from .persistence.schema import RunEnqueueConflict as RunEnqueueConflict
from .persistence.threads_repo import ThreadsRepo


class AgentStore(ThreadsRepo, ResourcesRepo, AuditRepo):
    def __init__(self, path: str | Path, *, init_domain_db: bool = True):
        self.event_bus = ThreadEventBus()
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if init_domain_db:
            # Validate/migrate the shared database before creating Agent tables.
            from app.store.sqlite_store import Database

            Database(self.path).init()
        self.vec_enabled = False
        self.vec_available = False
        try:
            import sqlite_vec  # noqa: F401 - availability check

            self.vec_enabled = True
            self.vec_available = True
        except Exception:  # noqa: BLE001 - retrieval falls back to FTS only
            pass
        from app.agent3 import embeddings
        self.vec_rebuilt = False
        self.vec_mismatch: dict[str, Any] | None = None
        with self._connect(load_vec=self.vec_enabled) as connection:
            connection.executescript(SCHEMA)
            for table, col_defs in (
                (
                    "a3_provider",
                    (
                        ("active_provider_id", "TEXT"),
                        ("verify_tls", "INTEGER NOT NULL DEFAULT 1"),
                        ("timeout_s", "REAL"),
                        ("extra_headers_json", "TEXT NOT NULL DEFAULT '{}'"),
                        ("thinking_mode", "TEXT NOT NULL DEFAULT 'auto'"),
                        ("thinking_protocol", "TEXT NOT NULL DEFAULT 'auto'"),
                    ),
                ),
                (
                    "a3_providers",
                    (
                        ("verify_tls", "INTEGER NOT NULL DEFAULT 1"),
                        ("timeout_s", "REAL"),
                        ("extra_headers_json", "TEXT NOT NULL DEFAULT '{}'"),
                        ("thinking_mode", "TEXT NOT NULL DEFAULT 'auto'"),
                        ("thinking_protocol", "TEXT NOT NULL DEFAULT 'auto'"),
                        ("connection_uid", "TEXT NOT NULL DEFAULT ''"),
                    ),
                ),
                (
                    "a3_runs",
                    (
                        ("llm_snapshot_json", "TEXT"),
                    ),
                ),
            ):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                for col_name, col_type in col_defs:
                    if col_name not in columns:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")
            import uuid

            for row in connection.execute(
                "SELECT id FROM a3_providers WHERE connection_uid IS NULL OR connection_uid = ''"
            ).fetchall():
                connection.execute(
                    "UPDATE a3_providers SET connection_uid = ? WHERE id = ?",
                    (uuid.uuid4().hex, row["id"]),
                )
        saved_embedder = self.embedder_settings()
        self.embedder = embeddings.from_settings(saved_embedder) if saved_embedder else embeddings.current()
        if saved_embedder:
            embeddings.set_embedder(self.embedder)
        self.apply_embedder(self.embedder)
        self.migrate_knowledge()
        self.migrate_skills()
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(a3_threads)")
            }
            for col_name, col_type in (
                ("active_run_id", "TEXT"),
                ("provider_id", "TEXT"),
                ("model_id", "TEXT"),
                ("reasoning_effort", "TEXT"),
            ):
                if col_name not in columns:
                    connection.execute(f"ALTER TABLE a3_threads ADD COLUMN {col_name} {col_type}")

    def apply_embedder(self, embedder) -> None:
        self.embedder = embedder
        self.vec_enabled = self.vec_available
        self.vec_mismatch = None
        if self.vec_enabled:
            with self._connect(load_vec=True) as connection:
                self._ensure_vec_table(connection, embedder.dim)

    def migrate_skills(self) -> None:
        with self._connect() as connection:
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(a3_skills)")
            }
            if "state" not in columns:
                connection.execute(
                    "ALTER TABLE a3_skills ADD COLUMN state TEXT NOT NULL DEFAULT 'installed'"
                )

    def _ensure_vec_table(self, connection: sqlite3.Connection, dim: int) -> None:
        """Create the vector table, or step aside when its dimension no longer matches.

        The embedding provider is resolved at startup. A deployment where the local
        model is briefly unreachable falls back to lexical embeddings; dropping the
        stored vectors then would silently discard an index that comes back with the
        provider. Retrieval stays on FTS until an explicit reindex rebuilds it.
        """
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'vec_chunks'"
        ).fetchone()
        if row is not None:
            existing = row["sql"] or ""
            if f"float[{dim}]" in existing:
                return
            self.vec_enabled = False
            self.vec_mismatch = {
                "stored_dim": _vec_dim(existing),
                "provider_dim": dim,
                "next_action": "reindex when the original embedding provider is available",
            }
            return
        connection.execute(
            f"CREATE VIRTUAL TABLE vec_chunks USING vec0("
            f"chunk_id TEXT PRIMARY KEY, project_id TEXT, source_id TEXT, embedding float[{dim}])"
        )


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
            candidate = home / value[marker + len("/.data/") :]
            if candidate.exists():
                return candidate
        return path

    def resolve_contained_data_path(self, raw: str | Path) -> Path:
        """Resolve an untrusted user/HTTP path and require it to stay inside the agent data home."""
        home = self.path.parent.resolve()
        candidate = self.resolve_data_path(raw)
        if not candidate.is_absolute():
            candidate = home / candidate
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as error:
            raise ValueError(f"Path not found under agent data directory: {raw}") from error
        if not resolved.is_relative_to(home):
            raise ValueError("Path must reside inside the agent data directory (path traversal rejected)")
        return resolved

    def rebuild_vec_table(self, dim: int) -> None:
        """Replace the vector table at the current provider's dimension (explicit reindex)."""
        if not getattr(self, "vec_available", False):
            raise ValueError("the sqlite-vec extension is unavailable")
        with self._connect(load_vec=True) as connection:
            connection.execute("DROP TABLE IF EXISTS vec_chunks")
            connection.execute(
                f"CREATE VIRTUAL TABLE vec_chunks USING vec0("
                f"chunk_id TEXT PRIMARY KEY, project_id TEXT, source_id TEXT, embedding float[{dim}])"
            )
        self.vec_enabled = True
        self.vec_rebuilt = True
        self.vec_mismatch = None

    def migrate_knowledge(self) -> None:
        """Add generation columns to databases created before generations existed."""
        with self._connect() as connection:
            for table in ("a3_knowledge_sources", "a3_knowledge_chunks"):
                columns = {
                    row["name"]
                    for row in connection.execute(f"PRAGMA table_info({table})")
                }
                if "generation" not in columns:
                    connection.execute(
                        f"ALTER TABLE {table} ADD COLUMN generation INTEGER NOT NULL DEFAULT 1"
                    )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(a3_knowledge_chunks)")
            }
            if "ordinal" not in columns:
                connection.execute(
                    "ALTER TABLE a3_knowledge_chunks ADD COLUMN ordinal INTEGER NOT NULL DEFAULT 0"
                )

    @contextmanager
    def open_connection(self, *, load_vec: bool = False) -> Iterator[sqlite3.Connection]:
        """Open a transaction-scoped SQLite connection that always closes on exit."""
        with closing(self._connect(load_vec=load_vec)) as connection, connection:
            yield connection

    def _connect(self, load_vec: bool | None = None) -> sqlite3.Connection:
        from app.store.connection import connect

        connection = connect(self.path)
        # Ordinary thread/event/audit traffic must not load sqlite_vec on every
        # stream history read or write. Only explicit vector operations opt in.
        if load_vec is None:
            load_vec = False
        if load_vec:
            try:
                import sqlite_vec

                connection.enable_load_extension(True)
                sqlite_vec.load(connection)
                connection.enable_load_extension(False)
            except Exception:  # noqa: BLE001 - a build without the extension still works
                pass
        return connection
