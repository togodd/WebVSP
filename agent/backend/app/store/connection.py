"""SQLite connections with consistent durability and explicit ownership."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from threading import Lock

_INITIALIZED_DB_PATHS: set[Path] = set()
_INITIALIZE_LOCK = Lock()


class Connection(sqlite3.Connection):
    """Commit or roll back and close when a store operation leaves its context."""

    def __enter__(self):
        return super().__enter__()

    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def configure_sqlite(connection: sqlite3.Connection, path: Path) -> None:
    connection.execute("PRAGMA busy_timeout=10000")
    with _INITIALIZE_LOCK:
        path = path.resolve()
        if path not in _INITIALIZED_DB_PATHS:
            # Empty databases can enable pointer maps without a full VACUUM.
            if connection.execute("PRAGMA page_count").fetchone()[0] == 0:
                connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
            if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal":
                _INITIALIZED_DB_PATHS.add(path)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.execute("PRAGMA cache_size=-8000")


def connect(path: Path) -> Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10, factory=Connection)
    try:
        configure_sqlite(connection, path)
        connection.row_factory = sqlite3.Row
        return connection
    except Exception:
        connection.close()
        raise


def open_persistent(path: Path, *, check_same_thread: bool = False) -> sqlite3.Connection:
    """Open a configured SQLite connection whose lifetime is explicitly managed by the caller."""
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, check_same_thread=check_same_thread, timeout=10.0)
    try:
        configure_sqlite(connection, path)
        return connection
    except Exception:
        connection.close()
        raise


def incremental_vacuum(connection: sqlite3.Connection, pages: int) -> int:
    """Reclaim up to the requested free pages inside a short write transaction."""
    if pages <= 0 or connection.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
        return 0
    free = connection.execute("PRAGMA freelist_count").fetchone()[0]
    if not free:
        return 0
    before = connection.execute("PRAGMA page_count").fetchone()[0]
    connection.execute("BEGIN IMMEDIATE")
    try:
        # Python's sqlite driver only advances the first step of a multi-page
        # PRAGMA. Issue explicit single-page steps so the bound actually applies.
        for _ in range(min(free, pages)):
            connection.execute("PRAGMA incremental_vacuum(1)").fetchall()
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return before - connection.execute("PRAGMA page_count").fetchone()[0]
