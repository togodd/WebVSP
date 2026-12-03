"""Bounded SQLite maintenance and conservative collection of orphaned artifacts."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import stat
import threading
import time
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from app.store.connection import incremental_vacuum

_LOG = logging.getLogger(__name__)
_DIGEST = re.compile(r"[a-f0-9]{64}")
_HEX = re.compile(rb"[a-f0-9]{64,}", re.IGNORECASE)
_CONFIG_TABLES = {"a3_provider", "a3_providers", "a3_embedder_settings"}


def _artifact_candidates(root: Path, cutoff: float) -> dict[bytes, tuple[Path, os.stat_result]]:
    candidates = {}
    for shard in root.iterdir():
        if not re.fullmatch(r"[a-f0-9]{2}", shard.name) or shard.is_symlink() or not shard.is_dir():
            continue
        for path in shard.iterdir():
            if not _DIGEST.fullmatch(path.name) or not path.name.startswith(shard.name):
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                candidates[path.name.encode()] = (path, info)
    return candidates


def _discard_references(
    connection: sqlite3.Connection, candidates: dict[bytes, tuple[Path, os.stat_result]],
) -> None:
    # Durably referenced hashes may be plain columns, nested JSON or MessagePack
    # checkpoint values. Scan stored bytes without instantiating checkpoint objects.
    tables = [
        name for schema, name, kind, *_ in connection.execute("PRAGMA main.table_list")
        if schema == "main" and kind == "table" and not name.startswith("sqlite_")
        and name not in _CONFIG_TABLES
    ]
    for table in tables:
        identifier = '"' + table.replace('"', '""') + '"'
        for row in connection.execute(f"SELECT * FROM main.{identifier}"):
            for value in row:
                if isinstance(value, str):
                    value = value.encode("utf-8")
                if not isinstance(value, bytes):
                    continue
                for match in _HEX.finditer(value):
                    sequence = match.group().lower()
                    for offset in range(len(sequence) - 63):
                        candidates.pop(sequence[offset:offset + 64], None)
                if not candidates:
                    return


def _collect_orphans(state, connection: sqlite3.Connection, cutoff: float) -> tuple[int, int]:
    saver = state.a3checkpointer
    if not isinstance(saver, SqliteSaver):
        return 0, 0  # References in a fallback in-memory graph cannot be scanned safely.
    candidates = _artifact_candidates(state.settings.artifacts_dir, cutoff)
    if not candidates:
        return 0, 0
    version = connection.execute("PRAGMA data_version").fetchone()[0]
    _discard_references(connection, candidates)
    if not candidates:
        return 0, 0
    removed = freed = 0
    with saver.lock:
        _discard_references(saver.conn, candidates)
        if not candidates:
            return 0, 0
        # Refuse to collect from a stale reference scan. Keep the commit fence
        # and checkpoint lock until the unlink, including a final stat check.
        connection.execute("BEGIN IMMEDIATE")
        try:
            if connection.execute("PRAGMA data_version").fetchone()[0] != version:
                return 0, 0
            with state.artifacts.lock:
                for path, original in candidates.values():
                    try:
                        current = path.lstat()
                        if (current.st_ino, current.st_dev, current.st_mtime_ns, current.st_size) != (
                            original.st_ino, original.st_dev, original.st_mtime_ns, original.st_size,
                        ):
                            continue
                        path.unlink()
                    except FileNotFoundError:
                        continue
                    removed += 1
                    freed += current.st_size
                for shard in {path.parent for path, _ in candidates.values()}:
                    try:
                        shard.rmdir()
                    except OSError:
                        pass  # A shard may still contain referenced files or .part writes.
        finally:
            connection.rollback()
    return removed, freed


def _prune_knowledge(connection: sqlite3.Connection, max_age_hours: int) -> int:
    connection.execute("BEGIN IMMEDIATE")
    try:
        old_sources = ("SELECT id FROM a3_knowledge_sources WHERE status = 'superseded'"
                       " AND julianday(created_at) < julianday('now', ?)")
        age = (f"-{max(0, max_age_hours)} hours",)
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='vec_chunks'").fetchone():
            connection.execute(f"DELETE FROM vec_chunks WHERE source_id IN ({old_sources})", age)
        connection.execute(f"DELETE FROM a3_knowledge_fts WHERE source_id IN ({old_sources})", age)
        count = connection.execute(f"DELETE FROM a3_knowledge_chunks WHERE source_id IN ({old_sources})", age).rowcount
        connection.commit()
        return count
    except Exception:
        connection.rollback()
        raise


def _compact(connection: sqlite3.Connection, pages: int) -> int:
    reclaimed = incremental_vacuum(connection, pages)
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    return reclaimed


def run_housekeeping(
    state, *, orphan_min_age_seconds: int = 3600, superseded_max_age_hours: int = 24,
    vacuum_pages: int = 200,
) -> dict[str, int]:
    cutoff = time.time() - max(0, orphan_min_age_seconds)
    with state.a3store._connect(load_vec=state.a3store.vec_available) as connection:
        connection.execute("PRAGMA busy_timeout=250")
        removed, freed = _collect_orphans(state, connection, cutoff)
        chunks = _prune_knowledge(connection, superseded_max_age_hours)
        agent_pages = _compact(connection, vacuum_pages)
    checkpoint_pages = 0
    saver = state.a3checkpointer
    if isinstance(saver, SqliteSaver):
        with saver.lock:
            timeout = saver.conn.execute("PRAGMA busy_timeout").fetchone()[0]
            try:
                saver.conn.execute("PRAGMA busy_timeout=250")
                checkpoint_pages = _compact(saver.conn, vacuum_pages)
            finally:
                saver.conn.execute(f"PRAGMA busy_timeout={timeout}")
    return {
        "orphan_files": removed, "orphan_bytes": freed, "knowledge_chunks": chunks,
        "agent_pages_reclaimed": agent_pages, "checkpoint_pages_reclaimed": checkpoint_pages,
    }


class Housekeeper:
    def __init__(self, state) -> None:
        self._state = state
        self._stop = threading.Event()
        self.last_result: dict[str, int] | None = None
        self._thread: threading.Thread | None = None
        if os.environ.get("WEBVSP_DISABLE_HOUSEKEEPING") != "1":
            self._thread = threading.Thread(target=self._run, name="webvsp-housekeeping", daemon=True)
            self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        try:
            interval = max(1.0, float(os.environ.get("WEBVSP_HOUSEKEEPING_INTERVAL_S", "21600")))
        except ValueError:
            interval = 21600.0
        if self._stop.wait(60):
            return
        while True:
            try:
                self.last_result = run_housekeeping(self._state)
            except Exception as error:
                _LOG.warning("SQLite housekeeping failed (%s)", type(error).__name__)
            if self._stop.wait(interval):
                return

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
