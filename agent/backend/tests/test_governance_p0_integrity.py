"""Focused regression checks for AG-01 P0 backend integrity fixes."""
from __future__ import annotations

import json
import logging
import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from app.agent3.persistence.schema import vision_round_scope
from app.agent3.persistence.threads_repo import _is_missing_table
from app.api.main import create_app
from app.api.routers.bundle_export import export_backend_state
from app.api.routers.bundle_import import import_backend_state
from app.config import Settings
from app.domain.schemas import Artifact


def _save_artifact(state, project_id: str, artifact_id: str, kind: str, payload: bytes, metadata: dict) -> Artifact:
    sha, path = state.artifacts.write_bytes(payload)
    art = Artifact(
        id=artifact_id,
        project_id=project_id,
        type=kind,
        path=str(path),
        content_hash=sha,
        size_bytes=len(payload),
        created_by="test",
        metadata=metadata,
    )
    state.database.save_artifact(art)
    return art


def test_permanent_project_delete_with_threads_and_vision_rounds(tmp_path):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        resp = client.post("/api/projects", json={"name": "P0 Delete Test", "description": ""})
        assert resp.status_code == 200
        project_id = resp.json()["id"]

        th = state.a3store.create_thread(project_id, "t1")
        spec_art = _save_artifact(
            state,
            project_id,
            "art_spec_1",
            "reference_visual_spec_json",
            b'{"spec":{}}',
            {"thread_id": th.id},
        )
        scope = vision_round_scope(project_id, spec_art.content_hash)
        with state.a3store._connect() as conn:
            conn.execute(
                "INSERT INTO a3_vision_rounds (scope, iteration, report) VALUES (?, ?, ?)",
                (scope, 1, json.dumps({"candidate_ref": "art_cand", "report": {"views": []}})),
            )

        del_resp = client.delete(f"/api/projects/{project_id}?permanent=true")
        assert del_resp.status_code == 200, del_resp.text
        assert del_resp.json()["deleted"] is True
        assert state.database.get_project(project_id) is None
        assert state.a3store.get_thread(th.id) is None
        with state.a3store._connect() as conn:
            remaining = conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (scope,)).fetchone()[0]
            assert remaining == 0


def test_delete_thread_cleans_only_thread_vision_rounds(tmp_path):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project_id = client.post("/api/projects", json={"name": "Vision Thread Delete"}).json()["id"]
        t1 = state.a3store.create_thread(project_id, "t1")
        t2 = state.a3store.create_thread(project_id, "t2")
        s1 = _save_artifact(state, project_id, "spec1", "reference_visual_spec_json", b'{"t":1}', {"thread_id": t1.id})
        s2 = _save_artifact(state, project_id, "spec2", "reference_visual_spec_json", b'{"t":2}', {"thread_id": t2.id})
        scope1 = vision_round_scope(project_id, s1.content_hash)
        scope2 = vision_round_scope(project_id, s2.content_hash)
        with state.a3store._connect() as conn:
            conn.execute("INSERT INTO a3_vision_rounds VALUES (?, 1, '{}')", (scope1,))
            conn.execute("INSERT INTO a3_vision_rounds VALUES (?, 1, '{}')", (scope2,))

        state.a3store.delete_thread(t1.id)
        with state.a3store._connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (scope1,)).fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (scope2,)).fetchone()[0] == 1


def test_bundle_roundtrip_remaps_vision_rounds_and_refs(tmp_path):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project_id = client.post("/api/projects", json={"name": "Bundle Vision"}).json()["id"]
        th = state.a3store.create_thread(project_id, "t1")
        spec_art = _save_artifact(
            state, project_id, "spec_a", "reference_visual_spec_json", b'{"spec":"v1"}', {"thread_id": th.id}
        )
        cand_art = _save_artifact(
            state, project_id, "cand_a", "geometry_vsp3", b"VSP3_BYTES", {"thread_id": th.id}
        )
        old_scope = vision_round_scope(project_id, spec_art.content_hash)
        with state.a3store._connect() as conn:
            conn.execute(
                "INSERT INTO a3_vision_rounds (scope, iteration, report) VALUES (?, ?, ?)",
                (
                    old_scope,
                    1,
                    json.dumps({"candidate_ref": cand_art.id, "report": {"snapshot_sha256": cand_art.content_hash}}),
                ),
            )

        domain_t, a3_t, cp_t, art_blobs, up_blobs = export_backend_state(state, project_id)
        assert len(a3_t.get("a3_vision_rounds", [])) == 1

        imported_proj, _ = import_backend_state(state, project_id, domain_t, a3_t, cp_t, art_blobs, up_blobs)
        new_pid = imported_proj["id"]
        assert new_pid != project_id
        new_scope = vision_round_scope(new_pid, spec_art.content_hash)
        with state.a3store._connect() as conn:
            rows = conn.execute("SELECT scope, iteration, report FROM a3_vision_rounds WHERE scope = ?", (new_scope,)).fetchall()
            assert len(rows) == 1
            parsed = json.loads(rows[0]["report"])
            assert parsed["candidate_ref"] != cand_art.id
            new_cand = state.database.get_artifact(parsed["candidate_ref"])
            assert new_cand is not None and new_cand.project_id == new_pid


def test_delete_thread_shared_spec_hash_preserves_live_thread_then_cleans_up(tmp_path):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project_id = client.post("/api/projects", json={"name": "Shared Vision Hash"}).json()["id"]
        t1 = state.a3store.create_thread(project_id, "t1")
        t2 = state.a3store.create_thread(project_id, "t2")
        shared_bytes = b'{"shared":"spec"}'
        s1 = _save_artifact(state, project_id, "spec_s1", "reference_visual_spec_json", shared_bytes, {"thread_id": t1.id})
        s2 = _save_artifact(state, project_id, "spec_s2", "reference_visual_spec_json", shared_bytes, {"thread_id": t2.id})
        assert s1.content_hash == s2.content_hash
        shared_scope = vision_round_scope(project_id, s1.content_hash)

        proj_only_bytes = b'{"project_level":"spec"}'
        s_t1_p = _save_artifact(state, project_id, "spec_p1", "reference_visual_spec_json", proj_only_bytes, {"thread_id": t1.id})
        _save_artifact(state, project_id, "spec_p2", "reference_visual_spec_json", proj_only_bytes, {})
        proj_scope = vision_round_scope(project_id, s_t1_p.content_hash)

        with state.a3store._connect() as conn:
            conn.execute("INSERT INTO a3_vision_rounds VALUES (?, 1, '{}')", (shared_scope,))
            conn.execute("INSERT INTO a3_vision_rounds VALUES (?, 1, '{}')", (proj_scope,))

        # Deleting t1 must keep shared_scope (t2 still live) and proj_scope (project-level spec).
        state.a3store.delete_thread(t1.id)
        with state.a3store._connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (shared_scope,)).fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (proj_scope,)).fetchone()[0] == 1

        # Deleting t2 must now clean up shared_scope (no live thread references it), while proj_scope stays.
        state.a3store.delete_thread(t2.id)
        with state.a3store._connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (shared_scope,)).fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (proj_scope,)).fetchone()[0] == 1

        # Permanent project delete cleans up remaining project-level vision rounds.
        resp = client.delete(f"/api/projects/{project_id}?permanent=true")
        assert resp.status_code == 200
        with state.a3store._connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (proj_scope,)).fetchone()[0] == 0


def test_permanent_project_delete_returns_409_when_thread_lock_held(tmp_path):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project_id = client.post("/api/projects", json={"name": "Locked Project"}).json()["id"]
        th = state.a3store.create_thread(project_id, "t1")
        lock = state.a3runs.graph_lock(th.id)
        acquired = threading.Event()
        release = threading.Event()

        def _hold():
            with lock:
                acquired.set()
                release.wait(timeout=5)

        holder = threading.Thread(target=_hold, daemon=True)
        holder.start()
        assert acquired.wait(timeout=2)
        try:
            resp = client.delete(f"/api/projects/{project_id}?permanent=true")
            assert resp.status_code == 409
            assert resp.json()["detail"]["code"] == "PROJECT_RUNNING"
        finally:
            release.set()
            holder.join(timeout=2)


def test_threads_repo_propagates_non_missing_table_operational_error(tmp_path, monkeypatch):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project_id = client.post("/api/projects", json={"name": "Lock Err"}).json()["id"]
        th = state.a3store.create_thread(project_id, "t1")

        assert _is_missing_table(sqlite3.OperationalError("no such table: a3_task_questions"))
        assert not _is_missing_table(sqlite3.OperationalError("database is locked"))

        real_connect = state.a3store._connect

        class _LockedOnTaskQuestions:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, sql, params=()):
                if "a3_task_questions" in sql:
                    raise sqlite3.OperationalError("database is locked")
                return self._inner.execute(sql, params)

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

            def close(self):
                return self._inner.close()

        monkeypatch.setattr(state.a3store, "_connect", lambda *a, **kw: _LockedOnTaskQuestions(real_connect(*a, **kw)))
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            state.a3store.delete_thread(th.id)


def test_bundle_import_warns_on_malformed_json_and_skips_unmapped_vision_scope(tmp_path, caplog):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project_id = client.post("/api/projects", json={"name": "Malformed Bundle"}).json()["id"]
        _save_artifact(state, project_id, "art_1", "geometry_vsp3", b"VSP3", {})
        domain_t, a3_t, cp_t, art_blobs, up_blobs = export_backend_state(state, project_id)

        # Corrupt one artifact's JSON payload and inject an unmapped a3_vision_rounds row.
        domain_t["artifacts"][0]["payload"] = "{not-valid-json"
        foreign_scope = "f" * 64
        a3_t["a3_vision_rounds"] = [{"scope": foreign_scope, "iteration": 1, "report": "{}"}]

        with caplog.at_level(logging.WARNING, logger="app.api.routers.bundle_import"):
            imported_proj, _ = import_backend_state(state, project_id, domain_t, a3_t, cp_t, art_blobs, up_blobs)

        assert imported_proj["id"] != project_id
        assert any("Skipping JSON reference remapping" in rec.message for rec in caplog.records)
        assert any("Skipping unmapped a3_vision_rounds scope" in rec.message for rec in caplog.records)
        with state.a3store._connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM a3_vision_rounds WHERE scope = ?", (foreign_scope,)).fetchone()[0] == 0


def test_project_artifact_raw_sets_security_headers_and_media_type(tmp_path):
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project_id = client.post("/api/projects", json={"name": "Headers"}).json()["id"]
        html_art = _save_artifact(
            state, project_id, "html_1", "report_html", b"<html><body>hi</body></html>", {}
        )
        r1 = client.get(f"/api/artifacts/{html_art.id}/raw")
        r2 = client.get(f"/api/projects/{project_id}/artifacts/{html_art.id}/raw")
        assert r1.status_code == 200 and r2.status_code == 200
        for resp in (r1, r2):
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert resp.headers["content-security-policy"] == "sandbox"
            assert resp.headers["content-type"].startswith("text/html")
        assert r2.headers["x-content-sha256"] == html_art.content_hash
        assert r2.headers["cache-control"] == "no-store"
