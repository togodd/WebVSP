"""Focused AG-05 regression tests for consolidated AgentStore schema and split native renderer."""
from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.agent3.media import get_thread_attachments, ingest_thread_attachment
from app.agent3.persistence.schema import SCHEMA
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.bootstrap import AppState
from app.config import Settings
from app.store.maintenance import run_housekeeping

_AGENT_DIR = Path(__file__).resolve().parents[2]
if str(_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(_AGENT_DIR))

from native_worker.render_audit import compute_geometry_audit, compute_seam_audit
from native_worker.render_raster import (
    camera_basis,
    clip_segment_2d,
    draw_overlays,
    load_font,
    rasterize_tile,
)


def test_agent_store_initializes_all_consolidated_tables_eagerly(tmp_path: Path) -> None:
    store = AgentStore(tmp_path / "agent.db")
    expected_tables = {
        "a3_thread_attachments",
        "a3_engineering_tasks",
        "a3_task_receipts",
        "a3_task_questions",
    }
    removed_tables = {
        "a3_vision_rounds",
        "a3_task_usage",
        "a3_prior_releases",
        "a3_prior_active",
        "a3_prior_cards",
        "a3_prior_fts",
    }
    with store.open_connection() as conn:
        existing = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert expected_tables.issubset(existing)
    assert removed_tables.isdisjoint(existing)
    assert "a3_thread_attachments" in SCHEMA
    assert "a3_engineering_tasks" in SCHEMA

    # Attachments and task state work without lazy DDL helpers.
    thread = store.create_thread("proj_1", "Consolidation Check")
    att = ingest_thread_attachment(None, store, thread.id, "notes.txt", b"hello airfoil", "text/plain")
    listed = get_thread_attachments(store, thread.id)
    assert [row["attachment_id"] for row in listed] == [att["attachment_id"]]

    tasks = EngineeringTaskStore(store)
    task = tasks.ensure_task(thread.id, "proj_1", "verify schema")
    assert tasks.current(thread.id)["id"] == task["id"]


def test_open_connection_closes_handle_and_rolls_back_on_error(tmp_path: Path) -> None:
    store = AgentStore(tmp_path / "agent.db")
    with store.open_connection() as conn:
        conn.execute(
            "INSERT INTO a3_task_receipts (task_id, receipt_key, data) VALUES ('t_ok', 'k1', '{}')"
        )
    # Exiting open_connection() must close the SQLite handle.
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")

    with pytest.raises(RuntimeError, match="boom"):
        with store.open_connection() as err_conn:
            err_conn.execute(
                "INSERT INTO a3_task_receipts (task_id, receipt_key, data) VALUES ('t_err', 'k1', '{}')"
            )
            raise RuntimeError("boom")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        err_conn.execute("SELECT 1")

    with store.open_connection() as verify_conn:
        assert verify_conn.execute("SELECT COUNT(*) FROM a3_task_receipts WHERE task_id='t_ok'").fetchone()[0] == 1
        assert verify_conn.execute("SELECT COUNT(*) FROM a3_task_receipts WHERE task_id='t_err'").fetchone()[0] == 0


def test_canonical_ddl_ownership_and_no_external_private_store_connect() -> None:
    app_root = Path(__file__).resolve().parents[1] / "app"
    allowed_ddl = {
        "agent3/persistence/schema.py",
        "agent3/store.py",
        "store/sqlite_store.py",
        "store/migrations.py",
    }
    ddl_re = re.compile(r"\bCREATE\s+(?:VIRTUAL\s+)?TABLE\b", re.IGNORECASE)
    unexpected_ddl: list[str] = []
    external_private_connect: list[str] = []
    for path in sorted(app_root.rglob("*.py")):
        rel = path.relative_to(app_root).as_posix()
        text = path.read_text(encoding="utf-8")
        if ddl_re.search(text) and rel not in allowed_ddl:
            unexpected_ddl.append(rel)
        if not rel.startswith("agent3/") and "a3store._connect(" in text:
            external_private_connect.append(rel)
    assert unexpected_ddl == []
    assert external_private_connect == []


def test_housekeeping_uses_public_store_connection_and_closes_cleanly(tmp_path: Path) -> None:
    state = AppState(Settings(home=tmp_path))
    try:
        summary = run_housekeeping(state, orphan_min_age_seconds=0, superseded_max_age_hours=0)
        assert set(summary) == {
            "orphan_files",
            "orphan_bytes",
            "knowledge_chunks",
            "agent_pages_reclaimed",
            "checkpoint_pages_reclaimed",
        }
    finally:
        state.close()


def test_render_audit_and_raster_run_without_openvsp_and_detect_anomalies() -> None:
    # Two parts: centerline fuselage and a detached, single-sided off-center pod.
    fuse_verts = np.array([
        [0.0, -0.5, -0.5], [4.0, -0.5, -0.5], [4.0, 0.5, -0.5], [0.0, 0.5, -0.5],
        [0.0, -0.5, 0.5], [4.0, -0.5, 0.5], [4.0, 0.5, 0.5], [0.0, 0.5, 0.5],
    ], dtype=np.float64)
    box_tris = np.array([
        [0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5], [0, 3, 7], [0, 7, 4],
    ], dtype=np.int32)
    pod_verts = fuse_verts * 0.25 + np.array([1.0, 2.0, 0.0])

    parts = [
        {
            "name": "Fuselage",
            "type": "FUSELAGE",
            "verts": fuse_verts,
            "tris": box_tris,
            "min": fuse_verts.min(axis=0),
            "max": fuse_verts.max(axis=0),
            "surface_boxes": [(fuse_verts.min(axis=0), fuse_verts.max(axis=0))],
        },
        {
            "name": "RightPod",
            "type": "POD",
            "verts": pod_verts,
            "tris": box_tris,
            "min": pod_verts.min(axis=0),
            "max": pod_verts.max(axis=0),
            "surface_boxes": [(pod_verts.min(axis=0), pod_verts.max(axis=0))],
        },
    ]
    overall_min = np.min(np.vstack([p["min"] for p in parts]), axis=0)
    overall_max = np.max(np.vstack([p["max"] for p in parts]), axis=0)

    audit = compute_geometry_audit(parts, overall_min, overall_max)
    assert audit["part_count"] == 2
    assert any(item["name"] == "RightPod" and item["min_gap_m"] > 1.0 for item in audit["detached_parts"])
    assert any(item["name"] == "RightPod" and item["side"] == "+Y" for item in audit["asymmetry_warnings"])

    # Exercise vectorized Z-buffer rasterization + Liang-Barsky clipper + 2D engineering overlay.
    assert clip_segment_2d(-100.0, 50.0, 200.0, 50.0, 0.0, 100.0) == (0.0, 50.0, 100.0, 50.0)
    assert clip_segment_2d(-50.0, -50.0, -10.0, -10.0, 0.0, 100.0) is None

    center = 0.5 * (overall_min + overall_max)
    half = 0.5 * float(np.linalg.norm(overall_max - overall_min)) * 1.22
    x_axis, y_axis, z_axis = camera_basis((0.0, 0.0, 1.0), (-1.0, 0.0, 0.0))
    tile = 128
    img = rasterize_tile(parts, center, half, x_axis, y_axis, z_axis, tile, silhouette=False)
    assert img.size == (tile, tile)
    arr = np.asarray(img.convert("RGB"))
    # Must contain non-background shaded pixels.
    bg = np.array([245, 247, 250], dtype=np.uint8)
    assert int(np.any(arr != bg, axis=2).sum()) > 100

    canvas = Image.new("RGBA", (tile, tile), (245, 247, 250, 255))
    canvas.paste(img, (0, 0))
    font = load_font("DejaVuSans.ttf", 12)
    draw_overlays(
        canvas,
        index=1,
        view={"name": "SIDE · X/Z"},
        x=0,
        y=0,
        tile=tile,
        center=center,
        half=half,
        x_axis=x_axis,
        y_axis=y_axis,
        z_axis=z_axis,
        spacing=1.0,
        length_unit="m",
        annotations={"cg": [1.5, 0.0, 0.0]},
        part_names=["Fuselage", "RightPod"],
        controls=[(np.array([1.0, 0.0, 0.0]), np.array([2.0, 0.0, 0.0]))],
        provenance={"model_label": "test-uav", "snapshot_sha256": "a" * 64},
        font_title=font,
        font_small=font,
        font_mono=font,
    )
    assert canvas.size == (tile, tile)


def test_aft_surface_separation_does_not_depend_on_nose_mesh_order():
    def part(name, triangles):
        verts = np.array(triangles, dtype=float).reshape(-1, 3)
        return dict(name=name, type=name, verts=verts, tris=np.arange(len(verts)).reshape(-1, 3),
                    min=verts.min(axis=0), max=verts.max(axis=0))

    nose = [0, -1, 0, 0, 1, 0, 0, 0, 1]
    aft = [5, -1, 0, 5, 1, 0, 6, 0, 0]
    tail = part('Tail', [[5, -2, 0.2, 5, 2, 0.2, 6, 0, 0.2]])
    for triangles in [[nose] * 300 + [aft], [aft] + [nose] * 300]:
        body = part('Body', triangles)
        audit = compute_seam_audit([body, tail], np.array([0, -2, 0]), np.array([6, 2, 1]))
        assert audit['floating_seams'][0]['min_surface_gap'] == pytest.approx(0.2)
        assert len(audit['assembly_groups']) == 2
