"""Verify SQLite policy and collection on isolated application data."""

import os
import sqlite3
from contextlib import closing
from time import monotonic, time

import pytest

from app.agent3 import knowledge
from app.agent3.persistence.checkpoints import prune_thread_checkpoints
from app.bootstrap import AppState
from app.config import Settings
from app.domain.schemas import Project
from app.store.maintenance import run_housekeeping


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_DISABLE_HOUSEKEEPING", "1")
    with AppState(Settings(tmp_path)) as app:
        yield app


def test_new_databases_use_incremental_wal_and_per_connection_settings(state):
    with closing(state.database.connect()) as agent:
        for conn in (agent, state.a3checkpointer.conn):
            expected = {
                "journal_mode": "wal", "auto_vacuum": 2, "synchronous": 1,
                "busy_timeout": 10000, "temp_store": 2, "cache_size": -8000,
                "foreign_keys": 1, "integrity_check": "ok",
            }
            assert {name: conn.execute(f"PRAGMA {name}").fetchone()[0] for name in expected} == expected


def test_collects_only_old_orphans_and_preserves_event_and_checkpoint_hashes(state):
    project = state.database.save_project(Project(id="gc-project", name="GC"))
    thread = state.a3store.create_thread(project.id)
    record = state.artifacts.create(artifact_id="gc-record", project_id=project.id,
                                    artifact_type="fixture", data=b"reference in artifacts")
    state.database.save_artifact(record)
    event_hash, event_path = state.artifacts.write_bytes(b"reference in JSON")
    checkpoint_hash, checkpoint_path = state.artifacts.write_bytes(b"reference in MessagePack")
    _, old_orphan = state.artifacts.write_bytes(b"old orphan")
    _, new_orphan = state.artifacts.write_bytes(b"new orphan")
    state.a3store.append_event(thread.id, "artifact", {"nested": {"content_hash": event_hash}})
    saver = state.a3checkpointer
    kind, blob = saver.serde.dumps_typed({"nested": [checkpoint_hash]})
    with saver.lock, saver.conn:
        saver.setup()
        saver.conn.execute(
            "INSERT INTO checkpoints (thread_id, checkpoint_id, type, checkpoint) VALUES (?, '1', ?, ?)",
            (thread.id, kind, blob),
        )
    old = time() - 7200
    for path in (state.artifacts.path_for(record.content_hash), event_path, checkpoint_path, old_orphan):
        os.utime(path, (old, old))
    temporary = new_orphan.with_suffix(".part")
    temporary.write_bytes(b"pending")
    os.utime(temporary, (old, old))

    result = run_housekeeping(state)
    print(f"Artifact collection: {result}")
    assert result["orphan_files"] == 1 and result["orphan_bytes"] == len(b"old orphan")
    assert not old_orphan.exists() and not old_orphan.parent.exists()
    for path in (state.artifacts.path_for(record.content_hash), event_path, checkpoint_path, new_orphan, temporary):
        assert path.is_file()
    assert run_housekeeping(state)["orphan_files"] == 0


def test_reused_unregistered_artifact_receives_a_new_gc_grace_period(state):
    data = b"new caller is saving an old content hash"
    _, path = state.artifacts.write_bytes(data)
    old = time() - 7200
    os.utime(path, (old, old))
    state.artifacts.write_bytes(data)
    assert run_housekeeping(state)["orphan_files"] == 0
    assert path.read_bytes() == data


def test_only_aged_superseded_generation_chunks_and_indexes_are_removed(state):
    path = state.settings.home / "fixture.md"
    sources = []
    for index in range(3):
        path.write_text(f"# Airfoil {index}\n\nWing loading reference", encoding="utf-8")
        added = knowledge.ingest(state.a3store, "default", "fixture", path)
        sources.append(added["source_id"])
    older, recent, active = sources
    with state.a3store._connect() as conn:
        conn.execute("UPDATE a3_knowledge_sources SET created_at='2000-01-01' WHERE id IN (?, ?)", (older, active))

    results = run_housekeeping(state)
    assert results["knowledge_chunks"] == 1
    with state.a3store._connect(load_vec=True) as conn:
        indexes = ["a3_knowledge_chunks", "a3_knowledge_fts"]
        if state.a3store.vec_enabled:
            indexes.append("vec_chunks")
        for table in indexes:
            assert {row[0] for row in conn.execute(f"SELECT source_id FROM {table}")} == {recent, active}
        assert conn.execute("SELECT status FROM a3_knowledge_sources WHERE id=?", (older,)).fetchone()[0] == "superseded"


def test_checkpoint_pruning_and_housekeeping_reclaim_pages(state):
    saver = state.a3checkpointer
    db = state.settings.home / "checkpoints.db"
    with saver.lock, saver.conn:
        saver.setup()
        saver.conn.executemany(
            "INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) VALUES ('thread', ?, zeroblob(24576))",
            [(f"{index:04d}",) for index in range(200)],
        )
    saver.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    initial_bytes = db.stat().st_size

    prune_thread_checkpoints(saver, "thread", keep=1)
    freelist_before = saver.conn.execute("PRAGMA freelist_count").fetchone()[0]
    result = run_housekeeping(state, vacuum_pages=200)
    freelist_after = saver.conn.execute("PRAGMA freelist_count").fetchone()[0]
    print(f"Checkpoint collection: {initial_bytes} -> {db.stat().st_size} bytes; "
          f"freelist {freelist_before} -> {freelist_after}; {result}")
    assert saver.conn.execute("SELECT count(*) FROM checkpoints").fetchone()[0] == 1
    assert result["checkpoint_pages_reclaimed"] >= 200
    assert 0 <= freelist_after < freelist_before
    assert db.stat().st_size < initial_bytes


def test_app_closes_housekeeper_before_checkpoint_connection(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_DISABLE_HOUSEKEEPING", "0")
    with AppState(Settings(tmp_path)) as state:
        assert state.housekeeper.running
        started = monotonic()
        state.close()
        assert monotonic() - started < 1
        assert not state.housekeeper.running
        with pytest.raises(sqlite3.ProgrammingError):
            state.a3checkpointer.conn.execute("SELECT 1")
