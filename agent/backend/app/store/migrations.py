"""Back up and migrate known domain schemas without discarding user records."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from app.store.connection import connect


def _composite_keys(connection: sqlite3.Connection) -> None:
    # Schema 0/1 keyed these entities globally; schema 2 scopes them by project.
    for table in ("assumptions", "constraints", "concepts"):
        columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
        if not columns or [
            row["name"] for row in sorted(columns, key=lambda r: r["pk"]) if row["pk"]
        ] == ["project_id", "id"]:
            continue
        if {row["name"] for row in columns} != {
            "id",
            "project_id",
            "revision_id",
            "payload",
        }:
            raise RuntimeError(
                f"Unsupported legacy schema for {table}; backup retained"
            )
        connection.execute(f"ALTER TABLE {table} RENAME TO {table}_migration_old")
        connection.execute(
            f"CREATE TABLE {table} (id TEXT NOT NULL, project_id TEXT NOT NULL "
            "REFERENCES projects(id) ON DELETE CASCADE, revision_id TEXT, "
            "payload TEXT NOT NULL, PRIMARY KEY(project_id, id))"
        )
        connection.execute(
            f"INSERT INTO {table} SELECT id, project_id, revision_id, payload FROM {table}_migration_old"
        )
        connection.execute(f"DROP TABLE {table}_migration_old")


def _additive(connection: sqlite3.Connection) -> None:
    # Schema 1/2/3 otherwise only add tables; current CREATE IF NOT EXISTS fills them.
    pass


def _add_project_unit_system(connection: sqlite3.Connection) -> None:
    cols = {row["name"] for row in connection.execute("PRAGMA table_info(projects)").fetchall()}
    if cols and "unit_system" not in cols:
        connection.execute("ALTER TABLE projects ADD COLUMN unit_system TEXT NOT NULL DEFAULT 'si'")


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    0: _composite_keys,
    1: _composite_keys,
    2: _additive,
    3: _additive,
    4: _add_project_unit_system,
}


def initialize(path: Path, schema: str, target: int) -> None:
    with closing(connect(path)) as connection, connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > target:
            raise RuntimeError(
                f"Database schema {version} is newer than supported {target}; refusing to modify it"
            )
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        if tables and version < target:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            with closing(
                sqlite3.connect(path.with_name(f"{path.name}.bak-{stamp}"))
            ) as backup:
                connection.backup(backup)
        connection.execute("BEGIN IMMEDIATE")
        for current in range(version, target):
            MIGRATIONS[current](connection)
        # executescript commits implicitly; execute statements individually so all
        # changes, including the version stamp, roll back together on failure.
        for statement in schema.split(";"):
            if statement.strip() and not statement.strip().startswith("PRAGMA"):
                connection.execute(statement)
        connection.execute(f"PRAGMA user_version={target}")
