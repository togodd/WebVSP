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
    # Genuine floating seam: overlapping AABB while surfaces sit separated with no intersection/enclosure
    v_a = np.array(
        [[0.0, 0.0, 0.0], [0.0, 0.0, 0.05], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [2.0, 0.0, 0.0]],
        dtype=np.float64,
    )
    # Include a collinear zero-area triangle (0, 2, 4) plus open edges
    t_a = np.array([[0, 1, 2], [0, 2, 3], [0, 2, 4]], dtype=np.int32)
    p_a = {
        "geom_id": "A", "name": "PartA", "type": "FUSELAGE", "parent_id": "", "sets": [],
        "is_negative": False, "has_mixed_polarity": False,
        "verts": v_a, "tris": t_a, "min": v_a.min(axis=0), "max": v_a.max(axis=0),
        "surface_boxes": [(v_a.min(axis=0), v_a.max(axis=0))],
    }
    p_b = _make_box_part("PartB", (0.2, 0.4, 0.25), (0.6, 0.8, 0.45), geom_id="B", parent_id="A")
    lo = np.minimum(p_a["min"], p_b["min"])
    hi = np.maximum(p_a["max"], p_b["max"])
    p_a_mod = {**p_a, "surface_boxes": [(np.array([0.0, 0.0, 0.0]), np.array([2.0, 1.0, 0.5]))]}
    seam = compute_seam_audit([p_a_mod, p_b], lo, hi)
    assert seam["floating_seam_count"] == 1
    assert seam["floating_seams"][0]["relation"] == "parent_child"

    # Intersecting coarse Fuselage + Wing MUST NOT false-positive as floating_seam!
    fuse_box = _make_box_part("Fuselage", (0.0, -1.0, -1.0), (10.0, 1.0, 1.0), geom_id="F1")
    wing_box = _make_box_part("Wing", (4.0, -5.0, -0.1), (6.0, 5.0, 0.1), geom_id="W1")
    seam_fw = compute_seam_audit([fuse_box, wing_box], np.array([0.0, -5.0, -1.0]), np.array([10.0, 5.0, 1.0]))
    assert seam_fw["floating_seam_count"] == 0
    assert seam_fw["pairs"][0]["status"] == "contact"
    assert seam_fw["pairs"][0]["contact_kind"] == "intersecting"

    # Realistic tessellated cylinder fuselage (R=0.8, L=12) + coarse 5-section wing (rings y=0, +/-1.5..6)
    nu, nw = 20, 24
    xs_c = np.linspace(0.0, 12.0, nu)
    th_c = np.linspace(0.0, 2.0 * math.pi, nw, endpoint=False)
    cyl_verts = []
    for xv in xs_c:
        for th in th_c:
            cyl_verts.append([xv, 0.8 * math.cos(th), 0.8 * math.sin(th)])
    cyl_tris = []
    for u in range(nu - 1):
        for w in range(nw):
            wn = (w + 1) % nw
            a, b, c, d = u * nw + w, (u + 1) * nw + w, (u + 1) * nw + wn, u * nw + wn
            cyl_tris.extend([[a, b, c], [a, c, d]])
    cv = np.asarray(cyl_verts, dtype=np.float64)
    ct = np.asarray(cyl_tris, dtype=np.int32)
    cyl_fuse = {
        "geom_id": "CF", "name": "CylFuse", "type": "FUSELAGE", "parent_id": "", "sets": [],
        "is_negative": False, "has_mixed_polarity": False,
        "verts": cv, "tris": ct, "min": cv.min(axis=0), "max": cv.max(axis=0),
        "surface_boxes": [(cv.min(axis=0), cv.max(axis=0))],
    }
    w_ys = [-6.0, -4.5, -3.0, -1.5, 0.0, 1.5, 3.0, 4.5, 6.0]
    w_verts = []
    for yv in w_ys:
        w_verts.extend([[4.5, yv, 0.08], [6.5, yv, 0.0], [4.5, yv, -0.08]])
    w_tris = []
    for s in range(len(w_ys) - 1):
        b0, b1 = s * 3, (s + 1) * 3
        for e in range(3):
            en = (e + 1) % 3
            w_tris.extend([[b0 + e, b1 + e, b1 + en], [b0 + e, b1 + en, b0 + en]])
    wv = np.asarray(w_verts, dtype=np.float64)
    wt = np.asarray(w_tris, dtype=np.int32)
    coarse_wing = {
        "geom_id": "CW", "name": "CoarseWing", "type": "WING", "parent_id": "CF", "sets": [],
        "is_negative": False, "has_mixed_polarity": False,
        "verts": wv, "tris": wt, "min": wv.min(axis=0), "max": wv.max(axis=0),
        "surface_boxes": [(wv.min(axis=0), wv.max(axis=0))],
    }
    seam_real = compute_seam_audit([cyl_fuse, coarse_wing], np.array([0.0, -6.0, -0.8]), np.array([12.0, 6.0, 0.8]))
    assert seam_real["floating_seam_count"] == 0
    assert seam_real["pairs"][0]["status"] == "contact"
    assert seam_real["pairs"][0]["contact_kind"] == "intersecting"

    # Enclosed inner part inside outer fuselage -> contact (enclosed), zero floating seams
    inner_bay = _make_box_part("PayloadBay", (2.0, -0.3, -0.3), (4.0, 0.3, 0.3), geom_id="IN1", parent_id="F1")
    seam_enc = compute_seam_audit([fuse_box, inner_bay], np.array([0.0, -1.0, -1.0]), np.array([10.0, 1.0, 1.0]))
    assert seam_enc["floating_seam_count"] == 0
    assert seam_enc["pairs"][0]["contact_kind"] == "enclosed"

    # Degenerate zero-area triangle + open edges both detected cleanly
    mq = compute_mesh_quality([p_a])
    assert mq["total_triangles"] == 3
    assert mq["degenerate_triangles"] == 1
    assert mq["open_edges"] > 0


def test_alpha_bg_straight_rgba_line_compositing_and_gimbal_basis() -> None:
    # Gimbal lock safety when view_dir is parallel to +/-X or +/-Z
    for vdir, upv in (((1.0, 0.0, 0.0), (1.0, 0.0, 0.0)), ((0.0, 0.0, 1.0), (0.0, 0.0, 1.0))):
        xa, ya, za = camera_basis(vdir, upv)
        assert np.all(np.isfinite(xa)) and np.all(np.isfinite(ya)) and np.all(np.isfinite(za))
        assert abs(float(np.dot(xa, ya))) < 1e-9 and abs(float(np.linalg.norm(xa)) - 1.0) < 1e-9

    # Straight-RGBA line compositing over transparent background & over WBOIT X-Ray surface
    box = _make_box_part("Skin", (-0.3, -0.3, -0.3), (0.3, 0.3, 0.3))
    xa, ya, za = camera_basis((0.0, -1.0, 0.0), (0.0, 0.0, 1.0))
    # Horizontal line spanning from outside the box (transparent bg) across the box center (X-Ray pixel)
    seg = np.array([[[-0.8, 0.0, 0.0], [0.8, 0.0, 0.0]]], dtype=np.float64)
    img = rasterize_tile(
        [box],
        np.array([0.0, 0.0, 0.0]),
        1.0,
        xa, ya, za,
        128,
        False,
        style="xray",
        alpha_bg=True,
        line_layers=[(seg, (200, 100, 50, 128), False)],
    )
    arr = np.asarray(img)
    assert img.mode == "RGBA"
    # Over transparent background (col ~ 24, row = 64): straight RGB MUST stay ~[200, 100, 50], alpha ~ 128 (NOT [100, 50, 25])!
    bg_line = arr[64, 24]
    assert int(bg_line[3]) == 128
    assert abs(int(bg_line[0]) - 200) <= 2 and abs(int(bg_line[1]) - 100) <= 2 and abs(int(bg_line[2]) - 50) <= 2
    # Over X-Ray surface (col = 64, row = 64): Porter-Duff OVER accumulates alpha strictly above 128!
    xray_line = arr[64, 64]
    assert int(xray_line[3]) > 150


def test_section_slices_degenerate_length_and_mixed_polarity() -> None:
    flat_x = _make_box_part("FlatX", (5.0, -1.0, -1.0), (5.0, 1.0, 1.0))
    flat_x["has_mixed_polarity"] = True
    sa_none, _ = compute_section_slices([flat_x], n_stations=8, grid_res=64, area_ruling_ref="none")
    assert "sears_haack" not in sa_none
    assert sa_none["mixed_polarity_parts"] == ["FlatX"]
    sa_sh, _ = compute_section_slices([flat_x], n_stations=8, grid_res=64, area_ruling_ref="sears_haack")
    assert sa_sh["sears_haack"] is None

    normal_mix = _make_box_part("MixDuct", (0.0, -1.0, -1.0), (4.0, 1.0, 1.0))
    normal_mix["has_mixed_polarity"] = True
    sa_m, _ = compute_section_slices([normal_mix], n_stations=8, grid_res=64, area_ruling_ref="none")
    assert sa_m["mixed_polarity_parts"] == ["MixDuct"]
    assert "mixed_polarity_hint" in sa_m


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

    # Branch (b): >=2 post-edit renders (including knowledge/vision.run overlay with best_candidate_ref) -> latest K post-edit only
    vis_best = ToolMessage(
        content=json.dumps({
            "ok": True,
            "data": {
                "best_candidate_ref": "snap_best",
                "views": [{"view_type": "side_ortho", "overlay_artifact_ref": "art_overlay"}],
            },
        }),
        name="knowledge",
        tool_call_id="c_vis",
    )
    msgs_b = [*msgs_c, vis_best]
    blocks_b = _latest_render_image_blocks(msgs_b, fake_img, keep_last_k=2)
    assert len(blocks_b) == 4
    assert [blocks_b[1]["ref"], blocks_b[3]["ref"]] == ["art2", "art_overlay"]
    assert "snapshot_ref='snap_best'" in blocks_b[2]["text"]
    assert "BEFORE-EDIT" not in blocks_b[0]["text"]

    # Expiry: <=5 AIMessage turns stays alive, >5 AIMessage turns after render drops stale renders
    msgs_alive = [HumanMessage(content="x"), _render_msg("snap1", "art1"), *[AIMessage(content=str(i)) for i in range(5)]]
    assert len(_latest_render_image_blocks(msgs_alive, fake_img, keep_last_k=2)) == 2
    msgs_exp = [*msgs_alive, AIMessage(content="6")]
    assert _latest_render_image_blocks(msgs_exp, fake_img, keep_last_k=2) == []

    # Branch (c) fault safety: if post-edit image load fails, NEVER leak BEFORE-EDIT / STALE alone!
    def _fail_post(desc: dict) -> dict:
        if desc["artifact_ref"] == "art2":
            raise RuntimeError("corrupt post png")
        return {"type": "image", "ref": desc["artifact_ref"]}
    assert _latest_render_image_blocks(msgs_c, _fail_post, keep_last_k=2) == []

    # Content-only ToolMessage edit failure / snapshot_unchanged must NOT falsely invalidate fresh render
    failed_edit = ToolMessage(content=json.dumps({"ok": False, "error": "bad"}), name="vsp_python", tool_call_id="c_fe")
    noop_edit = ToolMessage(content=json.dumps({"ok": True, "data": {"snapshot_unchanged": True}}), name="vsp_python", tool_call_id="c_ne")
    msgs_noop = [HumanMessage(content="x"), _render_msg("snap1", "art1"), failed_edit, noop_edit]
    blocks_noop = _latest_render_image_blocks(msgs_noop, fake_img, keep_last_k=2)
    assert len(blocks_noop) == 2 and blocks_noop[1]["ref"] == "art1"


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
