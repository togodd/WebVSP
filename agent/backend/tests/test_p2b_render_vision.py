"""Regression tests for P2-B: WBOIT X-Ray, RGBA alpha_bg, pure-mesh section slicing, audits, and vision context."""
from __future__ import annotations

import json
import math
from types import SimpleNamespace

import numpy as np
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from native_worker.render_audit import (
    compute_geometry_audit,
    compute_mesh_quality,
    compute_seam_audit,
    compute_section_slices,
)
from native_worker.render_raster import camera_basis, rasterize_tile

from app.agent3.agent_context import _latest_render_image_blocks
from app.agent3.design.render_tool import Annotations, _effective_tile
from app.agent3.media import engineering_image_block
from app.agent3.tool_output import MAX_TOOL_MESSAGE_BYTES, project_output


def _make_box_part(
    name: str,
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
    *,
    is_negative: bool = False,
    geom_id: str = "",
    parent_id: str = "",
) -> dict:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [0, 4, 7], [0, 7, 3],
        [1, 2, 6], [1, 6, 5],
    ], dtype=np.int32)
    bmin = verts.min(axis=0)
    bmax = verts.max(axis=0)
    return {
        "geom_id": geom_id or name,
        "name": name,
        "type": "FUSELAGE",
        "parent_id": parent_id,
        "sets": [],
        "is_negative": is_negative,
        "has_mixed_polarity": False,
        "verts": verts,
        "tris": tris,
        "min": bmin,
        "max": bmax,
        "surface_boxes": [(bmin, bmax)],
    }


def test_wboit_xray_highlight_and_rgba_alpha_bg() -> None:
    outer = _make_box_part("OuterFuselage", (0.0, -1.0, -1.0), (4.0, 1.0, 1.0))
    inner = _make_box_part("InnerPayload", (1.0, -0.4, -0.4), (3.0, 0.4, 0.4))
    parts = [outer, inner]
    center = np.array([2.0, 0.0, 0.0])
    x_ax, y_ax, z_ax = camera_basis((0.0, -1.0, 0.0), (0.0, 0.0, 1.0))

    # X-Ray with inner highlighted: inner vivid red (#e11d48) must shine through translucent outer skin.
    img_xray = rasterize_tile(
        parts, center, 2.5, x_ax, y_ax, z_ax, 128, False,
        style="xray", alpha_bg=False, highlight_indices={1},
    )
    arr = np.asarray(img_xray)
    # Center pixel hits InnerPayload behind front outer face; R must clearly exceed B.
    c_px = arr[64, 64]
    assert int(c_px[0]) - int(c_px[2]) > 40, f"Highlighted inner payload not visible in xray center px: {c_px}"

    # RGBA alpha_bg=True: corner pixels have alpha=0, center geometry has alpha=255.
    img_alpha = rasterize_tile(
        [outer], center, 2.5, x_ax, y_ax, z_ax, 128, False,
        style="shaded", alpha_bg=True,
    )
    a_arr = np.asarray(img_alpha)
    assert img_alpha.mode == "RGBA"
    assert int(a_arr[0, 0, 3]) == 0
    assert int(a_arr[64, 64, 3]) == 255


def test_section_slices_union_negative_open_guard_and_sears_haack() -> None:
    # 10m x 2m x 2m box -> exact cross-section = 4.0 m^2; minus 1m x 1m inner box -> exact 3.0 m^2.
    outer = _make_box_part("OuterBox", (0.0, -1.0, -1.0), (10.0, 1.0, 1.0))
    cutter = _make_box_part("InnerDuct", (0.0, -0.5, -0.5), (10.0, 0.5, 0.5), is_negative=True)
    sa, pd = compute_section_slices([outer, cutter], n_stations=16, grid_res=256, area_ruling_ref="sears_haack")
    mean_a = sum(pd["areas"]) / len(pd["areas"])
    assert math.isclose(mean_a, 3.0, rel_tol=0.02), f"Expected ~3.0 m^2, got {mean_a}"
    assert sa["open_slice_stations"] == []
    assert isinstance(sa["sears_haack"], dict)
    assert sa["sears_haack"]["sears_haack_l2_rel_err"] >= 0.0

    # Open flat vertical sheet AND angled V-shell (nonzero span_y & span_z, odd scanline crossings)
    # must flag open_slice_stations without leaking area to infinity.
    open_verts = np.array([[0.0, 0.0, -1.0], [10.0, 0.0, -1.0], [10.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    open_tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    open_part = {
        "geom_id": "open1", "name": "OpenSheet", "type": "WING", "parent_id": "", "sets": [],
        "is_negative": False, "has_mixed_polarity": False,
        "verts": open_verts, "tris": open_tris,
        "min": open_verts.min(axis=0), "max": open_verts.max(axis=0),
        "surface_boxes": [(open_verts.min(axis=0), open_verts.max(axis=0))],
    }
    sa_open, pd_open = compute_section_slices([open_part], n_stations=8, grid_res=128, area_ruling_ref="sears_haack")
    assert len(sa_open["open_slice_stations"]) == 8
    assert max(pd_open["areas"]) == 0.0

    # Angled open half-shell (y spans [-1, 1], z spans [-1, 1], 1 crossing per scanline row)
    diag_verts = np.array([[0.0, -1.0, -1.0], [10.0, -1.0, -1.0], [10.0, 1.0, 1.0], [0.0, 1.0, 1.0]], dtype=np.float64)
    diag_part = {
        "geom_id": "open2", "name": "OpenDiagShell", "type": "WING", "parent_id": "", "sets": [],
        "is_negative": False, "has_mixed_polarity": False,
        "verts": diag_verts, "tris": open_tris,
        "min": diag_verts.min(axis=0), "max": diag_verts.max(axis=0),
        "surface_boxes": [(diag_verts.min(axis=0), diag_verts.max(axis=0))],
    }
    sa_diag, pd_diag = compute_section_slices([diag_part], n_stations=8, grid_res=128, area_ruling_ref="sears_haack")
    assert len(sa_diag["open_slice_stations"]) == 8
    assert max(pd_diag["areas"]) == 0.0
    assert sa_open["sears_haack"] is None  # V <= 1e-12 guard returns None without division by zero


def test_seam_audit_and_mesh_quality() -> None:
    # Two diagonal boxes whose AABBs overlap around (0.5, 0.5, 0.5) while vertices sit apart!
    v_a = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.05], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0]], dtype=np.float64)
    t_a = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    p_a = {
        "geom_id": "A", "name": "PartA", "type": "FUSELAGE", "parent_id": "", "sets": [],
        "is_negative": False, "has_mixed_polarity": False,
        "verts": v_a, "tris": t_a, "min": v_a.min(axis=0), "max": v_a.max(axis=0),
        "surface_boxes": [(v_a.min(axis=0), v_a.max(axis=0))],
    }
    p_b = _make_box_part("PartB", (0.2, 0.4, 0.25), (0.6, 0.8, 0.45), geom_id="B", parent_id="A")
    lo = np.minimum(p_a["min"], p_b["min"])
    hi = np.maximum(p_a["max"], p_b["max"])
    # Create an overlapping AABB case explicitly by raising one corner of p_a's box without moving near p_b
    p_a_mod = {**p_a, "surface_boxes": [(np.array([0.0, 0.0, 0.0]), np.array([1.0, 1.0, 0.5]))]}
    seam = compute_seam_audit([p_a_mod, p_b], lo, hi)
    assert seam["floating_seam_count"] == 1
    assert seam["floating_seams"][0]["relation"] == "parent_child"

    # Degenerate zero-area triangle + open edges detected cleanly
    mq = compute_mesh_quality([p_a])
    assert mq["total_triangles"] == 2
    assert mq["open_edges"] > 0


def test_latest_render_image_blocks_three_branches_and_vision_overlay() -> None:
    def _render_msg(snap: str, art: str) -> ToolMessage:
        payload = {
            "ok": True,
            "data": {
                "model_identity": {"label": "TestModel", "snapshot_ref": snap, "short_sha": snap[:8]},
                "view_image": {"artifact_ref": art},
            },
        }
        return ToolMessage(content=json.dumps(payload), name="vsp_render", tool_call_id=f"c_{art}", artifact=payload)

    def _edit_msg() -> ToolMessage:
        payload = {"ok": True, "data": {"candidate_ref": "snap2"}}
        return ToolMessage(content=json.dumps(payload), name="vsp_edit", tool_call_id="c_edit", artifact=payload)

    def _vision_msg(overlay_art: str) -> ToolMessage:
        payload = {
            "ok": True,
            "data": {
                "snapshot_ref": "snap2",
                "snapshot_sha256": "deadbeef" * 8,
                "views": [{"view_type": "side_ortho", "overlay_artifact_ref": overlay_art}],
            },
        }
        return ToolMessage(content=json.dumps(payload), name="knowledge", tool_call_id="c_vis", artifact=payload)

    fake_img = lambda desc: {"type": "image", "ref": desc["artifact_ref"]}  # noqa: E731

    # Branch (a): mutation after render with 0 post-edit renders -> [] (never show stale alone!)
    msgs_a = [HumanMessage(content="refine"), _render_msg("snap1", "art1"), AIMessage(content="ok"), _edit_msg()]
    assert _latest_render_image_blocks(msgs_a, fake_img, keep_last_k=2) == []

    # Branch (c): 1 post-edit render + K=2 + pre-edit render -> [BEFORE-EDIT / STALE, AFTER-EDIT / CURRENT]
    msgs_c = [
        HumanMessage(content="refine"),
        _render_msg("snap1", "art1"),
        AIMessage(content="editing"),
        _edit_msg(),
        _render_msg("snap2", "art2"),
    ]
    blocks_c = _latest_render_image_blocks(msgs_c, fake_img, keep_last_k=2)
    assert len(blocks_c) == 4
    assert "BEFORE-EDIT / STALE" in blocks_c[0]["text"]
    assert blocks_c[1]["ref"] == "art1"
    assert "AFTER-EDIT / CURRENT" in blocks_c[2]["text"]
    assert blocks_c[3]["ref"] == "art2"

    # Branch (b): >=2 post-edit renders (including knowledge/vision.run overlay) -> latest K post-edit only
    msgs_b = [*msgs_c, _vision_msg("art_overlay")]
    blocks_b = _latest_render_image_blocks(msgs_b, fake_img, keep_last_k=2)
    assert len(blocks_b) == 4
    assert [blocks_b[1]["ref"], blocks_b[3]["ref"]] == ["art2", "art_overlay"]
    assert "BEFORE-EDIT" not in blocks_b[0]["text"]


def test_engineering_image_block_allows_visual_diff_overlay_png() -> None:
    import hashlib
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (10, 20, 30)).save(buf, format="PNG")
    raw = buf.getvalue()
    sha = hashlib.sha256(raw).hexdigest()
    art = SimpleNamespace(project_id="p1", type="visual_diff_overlay_png", size_bytes=len(raw), content_hash=sha)
    state = SimpleNamespace(
        database=SimpleNamespace(get_artifact=lambda ref: art if ref == "art_ov" else None),
        artifacts=SimpleNamespace(read_bytes=lambda h: raw),
    )
    blk = engineering_image_block(state, "p1", {"artifact_ref": "art_ov"})
    assert blk["type"] == "image" and blk["mime_type"] == "image/png"


def test_tool_output_protects_24_part_audits_within_12kb() -> None:
    parts = [_make_box_part(f"Part{i}", (float(i), -0.5, -0.5), (float(i) + 0.5, 0.5, 0.5)) for i in range(24)]
    ga = compute_geometry_audit(parts, np.array([0.0, -0.5, -0.5]), np.array([23.5, 0.5, 0.5]))
    assert len(ga["part_bounds"]) == 24
    payload = {
        "ok": True,
        "summary": "Rendered detail_4view",
        "data": {
            "snapshot_ref": "snap_big",
            "geometry_audit": ga,
            "seam_audit": {"evaluated_pairs": 4, "floating_seam_count": 1, "floating_seams": [{"part_a": "A", "part_b": "B"}]},
            "mesh_quality": {"total_triangles": 5000, "degenerate_triangles": 0, "open_edges": 0, "non_manifold_edges": 0},
            "slice_audit": {"station_count": 32, "volume_est": 12.3, "max_step_jump_ratio": 0.14},
            "huge_noise": "x" * 20_000,
        },
    }
    text, truncated = project_output(payload)
    assert truncated is True
    assert len(text.encode("utf-8")) <= MAX_TOOL_MESSAGE_BYTES
    parsed = json.loads(text)
    data = parsed["data"]
    assert "geometry_audit" in data and len(data["geometry_audit"]["part_bounds"]) == 12
    assert data["geometry_audit"]["part_bounds_omitted"] == 12
    assert data["seam_audit"]["floating_seam_count"] == 1
    assert data["mesh_quality"]["total_triangles"] == 5000
    assert data["slice_audit"]["station_count"] == 32


def test_tile_clamping_for_2x2_vs_single_view() -> None:
    ann_2x2 = Annotations(length_unit="m", view_preset="detail_4view", tile=1024)
    t1, w1 = _effective_tile(ann_2x2)
    assert t1 == 768 and len(w1) == 1

    ann_single = Annotations(length_unit="m", camera={"azimuth_deg": -35, "elevation_deg": 18}, tile=1024)
    t2, w2 = _effective_tile(ann_single)
    assert t2 == 1024 and w2 == []
