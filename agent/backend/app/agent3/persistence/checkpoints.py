"""Lifecycle of the LangGraph saver shared by run workers and thread deletion."""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path

from langgraph.checkpoint import sqlite as checkpoint_sqlite
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver

from app.agent3.malformed_calls import BoundedCheckpointSerializer
from app.store.connection import configure_sqlite, incremental_vacuum

_LOG = logging.getLogger(__name__)
_OPEN_LOCK = threading.Lock()
_WAL_TRUNCATE_BYTES = 8 * 1024 * 1024


def open_checkpointer(directory: Path):
    conn = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "checkpoints.db"
        conn = sqlite3.connect(path, check_same_thread=False, timeout=10.0)
        configure_sqlite(conn, path)
        return checkpoint_sqlite.SqliteSaver(conn, serde=BoundedCheckpointSerializer())
    except Exception:  # noqa: BLE001 - keep the existing in-memory startup fallback
        if conn is not None:
            conn.close()
        _LOG.warning("SQLite checkpointer unavailable; using memory")
        return InMemorySaver(serde=BoundedCheckpointSerializer())


def get_checkpointer(state, directory: Path):
    with _OPEN_LOCK:
        saver = getattr(state, "a3checkpointer", None)
        if saver is None:
            saver = state.a3checkpointer = open_checkpointer(directory)
        return saver


def _truncate_wal(saver: SqliteSaver) -> None:
    with saver.lock:
        path = saver.conn.execute("PRAGMA database_list").fetchone()[2]
        wal = Path(path + "-wal")
        if path and wal.exists() and wal.stat().st_size >= _WAL_TRUNCATE_BYTES:
            saver.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


def delete_thread_checkpoints(saver, thread_id: str) -> None:
    try:
        delete = getattr(saver, "delete_thread", None)
        try:
            if delete is None:
                raise NotImplementedError
            delete(thread_id)
        except (NotImplementedError, sqlite3.Error):
            if not isinstance(saver, SqliteSaver):
                raise
            with saver.lock, saver.conn:
                saver.setup()
                saver.conn.execute("DELETE FROM writes WHERE thread_id = ?", (thread_id,))
                saver.conn.execute("DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,))
        if isinstance(saver, SqliteSaver):
            _truncate_wal(saver)
    except Exception:  # noqa: BLE001 - the agent thread deletion is already committed
        _LOG.warning("Could not delete graph checkpoints for thread %s", thread_id, exc_info=True)


def prune_thread_checkpoints(saver, thread_id: str, keep: int = 20) -> None:
    """Trim an already completed run while its caller still owns the thread graph lock."""
    if not isinstance(saver, SqliteSaver):
        return
    try:
        with saver.lock, saver.conn:
            saver.setup()
            removed = saver.conn.execute(
                """DELETE FROM checkpoints
                   WHERE rowid IN (
                       SELECT rowid FROM checkpoints WHERE thread_id = ?
                       ORDER BY checkpoint_id DESC, rowid DESC LIMIT -1 OFFSET ?
                   )""",
                (thread_id, max(1, keep)),
            ).rowcount
            if removed:
                saver.conn.execute(
                    """DELETE FROM writes WHERE thread_id = ? AND NOT EXISTS (
                           SELECT 1 FROM checkpoints AS c
                           WHERE c.thread_id = writes.thread_id AND c.checkpoint_ns = writes.checkpoint_ns
                             AND c.checkpoint_id = writes.checkpoint_id
                       )""",
                    (thread_id,),
                )
        if removed:
            with saver.lock:
                incremental_vacuum(saver.conn, 100)
            _truncate_wal(saver)
    except Exception:  # noqa: BLE001 - checkpoint housekeeping cannot fail a completed run
        _LOG.warning("Could not prune graph checkpoints for thread %s", thread_id, exc_info=True)
