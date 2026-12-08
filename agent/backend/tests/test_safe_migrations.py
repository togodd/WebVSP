import sqlite3
from contextlib import closing

import pytest

from app.domain.schemas import Project
from app.store.sqlite_store import Database


@pytest.mark.parametrize("revision", ["137bb39b", "8028ac24"])
def test_upgrade_preserves_legacy_records_and_backs_up(tmp_path, revision):
    # Real historical schema, including the original global primary keys.
    from pathlib import Path

    schema = (
        Path(__file__).parent / "fixtures" / f"domain-schema-{revision}.sql"
    ).read_text()
    path = tmp_path / "agent.db"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(schema)
        connection.execute(
            "INSERT INTO projects VALUES('p', 'Keep', '', 'requirements', 'active', '2026-01-01', '2026-01-01', NULL)"
        )
        connection.execute("INSERT INTO concepts VALUES('c', 'p', NULL, '{}')")
    database = Database(path)
    database.init()
    assert database.get_project("p").name == "Keep"
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM concepts").fetchone()[0] == 1
        assert connection.execute("PRAGMA user_version").fetchone()[0] == Database.SCHEMA_VERSION
    assert len(list(tmp_path.glob("agent.db.bak-*"))) == 1
    database.init()
    assert len(list(tmp_path.glob("agent.db.bak-*"))) == 1


def test_newer_database_is_rejected_without_changing_records(tmp_path):
    database = Database(tmp_path / "agent.db")
    database.init()
    database.save_project(Project(id="p", name="Keep"))
    with database.connect() as connection:
        connection.execute("PRAGMA user_version=99")
    with pytest.raises(RuntimeError, match="newer"):
        database.init()
    assert database.get_project("p").name == "Keep"
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99


def test_store_context_closes_connection(tmp_path):
    database = Database(tmp_path / "agent.db")
    with database.connect() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 10000
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_agent_store_rejects_future_schema_before_creating_tables(tmp_path):
    from app.agent3.store import AgentStore

    path = tmp_path / "agent.db"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA user_version=99")
    with pytest.raises(RuntimeError, match="newer"):
        AgentStore(path)
    with closing(sqlite3.connect(path)) as connection:
        assert not connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
