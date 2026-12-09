"""Regression tests for P2-C: calibrated 3-view blueprints, inverse-affine overlay, line-art diff & vision gate."""
from __future__ import annotations

import io
import json
import math
from types import SimpleNamespace

import numpy as np
from fastapi.testclient import TestClient
from native_worker.render_raster import camera_basis, rasterize_tile
from PIL import Image, ImageDraw

from app.agent3.vision_gate import require_visual_ready
from app.agent3.vision_tools import VisionTools
from app.api.main import create_app
from app.config import Settings, vision_max_rounds
from app.engineering.blueprint import (
    BlueprintCalibration,
    BlueprintViewCalibration,
    composite_blueprint_overlay,
    derive_calibration_metrics,
    orient_blueprint_image,
)
from app.engineering.domain.vision import (
    ReferenceImageObservation,
    ScaleAnchor,
    VisualDiffReport,
)
from app.engineering.vision import (
    compute_aligned_mask_metrics,
    extract_blueprint_mask,
    visual_diff,
)


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_box_part(name: str, lo: tuple[float, float, float], hi: tuple[float, float, float]) -> dict:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5],
    ], dtype=np.int32)
    return {
        "geom_id": name, "name": name, "type": "FUSELAGE", "parent_id": "", "sets": [],
        "is_negative": False, "has_mixed_polarity": False,
        "verts": verts, "tris": tris,
        "min": verts.min(axis=0), "max": verts.max(axis=0),
        "surface_boxes": [(verts.min(axis=0), verts.max(axis=0))],
    }


def _make_lineart_planform(
    w: int = 400,
    h: int = 400,
    *,
    wing_half_span: int = 120,
    fuse_len: int = 240,
    with_border_and_text: bool = True,
    open_gap: bool = False,
) -> bytes:
    """Create a realistic engineering line-art planform drawing with border, title block, text & internal panel lines."""
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    cx, cy = w // 2, h // 2
    y_nose = cy - fuse_len // 2
    y_tail = cy + fuse_len // 2

    # Drawing border & title block touching edges (must be stripped by line-art pipeline!)
    if with_border_and_text:
        d.rectangle([(0, 0), (w - 1, h - 1)], outline=(20, 20, 20), width=2)
        d.rectangle([(w - 110, h - 42), (w - 1, h - 1)], outline=(20, 20, 20), width=2)
        # Scattered small text/dimension ticks near corners
        for tx in range(18, 90, 9):
            d.rectangle([(tx, 16), (tx + 5, 24)], fill=(30, 30, 30))
            d.rectangle([(tx, h - 26), (tx + 5, h - 18)], fill=(30, 30, 30))

    if open_gap:
        # Deliberately open C-shaped thin stroke with a huge gap so flood-fill cannot enclose an interior!
        d.line([(cx - 100, cy - 80), (cx + 100, cy - 80)], fill=(15, 15, 15), width=2)
        d.line([(cx - 100, cy - 80), (cx - 100, cy + 80)], fill=(15, 15, 15), width=2)
        return _png_bytes(img)

    # Closed aircraft planform polygon (fuselage + swept wing) drawn as thin 2px line art
    pts = [
        (cx, y_nose),
        (cx + 18, y_nose + 40),
        (cx + 22, cy - 20),
        (cx + wing_half_span, cy + 25),
        (cx + wing_half_span, cy + 55),
        (cx + 22, cy + 50),
        (cx + 16, y_tail),
        (cx - 16, y_tail),
        (cx - 22, cy + 50),
        (cx - wing_half_span, cy + 55),
        (cx - wing_half_span, cy + 25),
        (cx - 22, cy - 20),
        (cx - 18, y_nose + 40),
    ]
    d.polygon(pts, outline=(15, 15, 15), width=2)
    # Internal fuselage panel lines & wing spar lines (must NOT break filled outer envelope!)
    d.line([(cx, y_nose + 20), (cx, y_tail - 10)], fill=(40, 40, 40), width=1)
    d.line([(cx - wing_half_span + 10, cy + 38), (cx + wing_half_span - 10, cy + 38)], fill=(40, 40, 40), width=1)
    d.rectangle([(cx - 10, y_nose + 50), (cx + 10, y_nose + 95)], outline=(40, 40, 40), width=1)
    return _png_bytes(img)


def test_blueprint_api_crud_media_type_consistency_and_tombstone(tmp_path) -> None:
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        proj = client.post("/api/projects", json={"name": "BP Test", "unit_system": "si"}).json()
        pid = proj["id"]

        top_png = _make_lineart_planform(400, 400, wing_half_span=120, fuse_len=240)
        # Side profile matching exact 240px length (horizontal X)
        side_img = Image.new("RGB", (400, 300), (255, 255, 255))
        sd = ImageDraw.Draw(side_img)
        sd.polygon([(80, 150), (140, 115), (320, 125), (320, 175), (80, 165)], outline=(15, 15, 15), width=2)
        side_png = _png_bytes(side_img)

        up_top = client.post(
            f"/api/projects/{pid}/blueprints/upload",
            files={"file": ("top.png", top_png, "image/png")},
        )
        assert up_top.status_code == 200, up_top.text
        top_art = up_top.json()
        assert top_art["width"] == 400 and top_art["height"] == 400

        # Verify _ARTIFACT_MEDIA_MAP serves blueprint_image_png as inline image/png (not octet-stream)
        raw_resp = client.get(top_art["raw_url"])
        assert raw_resp.status_code == 200
        assert raw_resp.headers["content-type"] == "image/png"

        up_side = client.post(
            f"/api/projects/{pid}/blueprints/upload",
            files={"file": ("side.png", side_png, "image/png")},
        )
        assert up_side.status_code == 200
        side_art = up_side.json()

        # Consistent calibration (both 240px -> 12.0 m => 0.05 m/px)
        cal_payload = {
            "active": True,
            "length_unit": "m",
            "uv_space": "oriented_crop",
            "views": {
                "top_ortho": {
                    "artifact_id": top_art["artifact_id"],
                    "crop": [0.0, 0.0, 1.0, 1.0],
                    "rotation_deg": 0.0,
                    "flip_x": False,
                    "flip_y": False,
                    "anchor_a_uv": [0.5, 0.2],
                    "anchor_b_uv": [0.5, 0.8],
                    "anchor_distance": 12.0,
                    "datum_uv": [0.5, 0.2],
                    "datum_world": [0.0, 0.0, 0.0],
                    "image_kind": "auto",
                    "confirmed_by_human": True,
                },
                "side_ortho": {
                    "artifact_id": side_art["artifact_id"],
                    "crop": [0.0, 0.0, 1.0, 1.0],
                    "rotation_deg": 0.0,
                    "flip_x": False,
                    "flip_y": False,
                    "anchor_a_uv": [0.2, 0.5],
                    "anchor_b_uv": [0.8, 0.5],
                    "anchor_distance": 12.0,
                    "datum_uv": [0.2, 0.5],
                    "datum_world": [0.0, 0.0, 0.0],
                    "image_kind": "auto",
                    "confirmed_by_human": True,
                },
            },
        }
        put_ok = client.put(f"/api/projects/{pid}/blueprints", json=cal_payload)
        assert put_ok.status_code == 200, put_ok.text
        body = put_ok.json()
        assert body["active"] is True
        assert math.isclose(body["derived"]["views"]["top_ortho"]["units_per_pixel"], 0.05, rel_tol=1e-3)
        assert body["derived"]["consistency"]["ok"] is True

        # Inconsistent calibration (side length 14.0 m vs top 12.0 m -> 14.3% mismatch > 3%)
        bad_payload = json.loads(json.dumps(cal_payload))
        bad_payload["views"]["side_ortho"]["anchor_distance"] = 14.0
        put_warn = client.put(f"/api/projects/{pid}/blueprints", json=bad_payload)
        assert put_warn.status_code == 200
        assert put_warn.json()["derived"]["consistency"]["ok"] is False
        assert put_warn.json()["derived"]["consistency"]["max_mismatch_frac"] > 0.03

        # DELETE writes append-only tombstone -> GET returns active=False
        del_resp = client.delete(f"/api/projects/{pid}/blueprints")
        assert del_resp.status_code == 200 and del_resp.json()["active"] is False
        get_after = client.get(f"/api/projects/{pid}/blueprints").json()
        assert get_after["active"] is False and get_after["calibration"] is None
        assert len(get_after["images"]) == 2


def test_lineart_border_text_stripping_10pct_error_and_open_contour_guard() -> None:
    ref_lineart = _make_lineart_planform(400, 400, wing_half_span=120, fuse_len=240, with_border_and_text=True)
    ext = extract_blueprint_mask(ref_lineart, image_kind="auto")
    assert ext["image_kind_used"] == "line_art"
    assert ext["contour_confidence"] == "high"
    bx0, by0, bx1, by1 = ext["bbox"]
    # Outer drawing border (0..399) and corner text MUST be stripped; aircraft sits in [80..320]
    assert 70 <= bx0 <= 90 and 310 <= bx1 <= 330
    assert 70 <= by0 <= 90 and 310 <= by1 <= 330

    # Render matching solid silhouette vs 10% narrower wing silhouette
    obs = ReferenceImageObservation(
        attachment_id="bp_top",
        view_type="top_ortho",
        camera_assumptions="Top orthographic line art",
        scale_anchors=[ScaleAnchor(
            point_a_uv=[0.5, 0.2], point_b_uv=[0.5, 0.8], axis="length",
            value_m=12.0, source="multi_view_calibrated", confirmed_by_human=True,
        )],
    )
    match_sil = Image.fromarray((~ext["mask"]).astype(np.uint8) * 255, mode="L").convert("RGB")
    diff_ok, _ = visual_diff(ref_lineart, _png_bytes(match_sil), obs, render_extent_m=[12.0, 12.0], image_kind="auto")
    assert diff_ok["image_kind_used"] == "line_art"
    assert diff_ok["contour_confidence"] == "high"
    assert diff_ok["chamfer_p90_norm"] <= 0.015
    assert diff_ok["scale_error_frac"] <= 0.02

    # 10% geometry error (wing span shrunk 10%, reported extent 10.8m vs 12.0m) MUST be caught!
    shrunk_ref = _make_lineart_planform(400, 400, wing_half_span=104, fuse_len=240, with_border_and_text=False)
    ext_shrunk = extract_blueprint_mask(shrunk_ref, image_kind="line_art")
    shrunk_sil = Image.fromarray((~ext_shrunk["mask"]).astype(np.uint8) * 255, mode="L").convert("RGB")
    diff_err, _ = visual_diff(ref_lineart, _png_bytes(shrunk_sil), obs, render_extent_m=[10.8, 12.0], image_kind="auto")
    assert diff_err["scale_error_frac"] >= 0.08
    assert diff_err["chamfer_p90_norm"] > 0.015

    # Open-contour leak guard -> contour_confidence='low' (non-blocking)
    open_img = _make_lineart_planform(400, 400, open_gap=True)
    ext_open = extract_blueprint_mask(open_img, image_kind="line_art")
    assert ext_open["contour_confidence"] == "low"


def test_blueprint_overlay_subpixel_alignment_unit_conversion_and_partial_model() -> None:
    # Blueprint in meters: top view shows box X=[0..10]m, Y=[-5..5]m at 0.05 m/px (200x200 box inside 400x400 image)
    bp_img = Image.new("RGB", (400, 400), (255, 255, 255))
    d = ImageDraw.Draw(bp_img)
    # In top_ortho: +Y right -> x_px = 200 + Y/0.05; -X up -> y_px = 100 + X/0.05 (datum at nose X=0, Y=0 -> px (200, 100))
    d.rectangle([(100, 100), (300, 300)], outline=(10, 10, 10), width=3)
    bp_png = _png_bytes(bp_img)

    cal = BlueprintCalibration(
        active=True,
        length_unit="m",
        uv_space="oriented_crop",
        views={
            "top_ortho": BlueprintViewCalibration(
                artifact_id="bpimg_1",
                crop=[0.0, 0.0, 1.0, 1.0],
                rotation_deg=0.0,
                flip_x=False,
                flip_y=False,
                anchor_a_uv=[0.5, 0.25],   # (200, 100) -> X=0
                anchor_b_uv=[0.5, 0.75],   # (200, 300) -> X=10m
                anchor_distance=10.0,
                datum_uv=[0.5, 0.25],
                datum_world=[0.0, 0.0, 0.0],
                image_kind="line_art",
                confirmed_by_human=True,
            ),
        },
    )
    # 1) Exact matching CAD model in FEET (10m = 32.8084 ft, +/-5m = +/-16.4042 ft) to verify m->ft unit conversion!
    ft = 1.0 / 0.3048
    box_ft = _make_box_part("WingBox", (0.0, -5.0 * ft, -1.0 * ft), (10.0 * ft, 5.0 * ft, 1.0 * ft))
    derived_ft = derive_calibration_metrics(cal, {"top_ortho": bp_png}, target_unit="ft")
    bp_b = derived_ft["blueprint_world_bounds"]
    # Union frame_bounds (simulating executor frame_bounds.mode='union')
    f_min = np.array([min(0.0, bp_b["min"][0]), min(-5.0 * ft, bp_b["min"][1]), -1.0 * ft], dtype=np.float64)
    f_max = np.array([max(10.0 * ft, bp_b["max"][0]), max(5.0 * ft, bp_b["max"][1]), 1.0 * ft], dtype=np.float64)
    center = 0.5 * (f_min + f_max)
    half = 0.5 * float(np.linalg.norm(f_max - f_min)) * 1.22
    xa, ya, za = camera_basis((0.0, 0.0, 1.0), (-1.0, 0.0, 0.0))
    tile = 256
    cad_tile = rasterize_tile([box_ft], center, half, xa, ya, za, tile, False, style="shaded", alpha_bg=True)
    cad_png = _png_bytes(cad_tile)
    frames = [{
        "view_type": "top_ortho", "tx": 0, "ty": 0, "tile_px": tile,
        "center": center.tolist(), "half": half, "x_axis": xa.tolist(), "y_axis": ya.tolist(),
    }]
    out_png, bp_diff, warns = composite_blueprint_overlay(
        cad_png, frames, cal, {"top_ortho": bp_png}, "ft", highlight_diff=True,
    )
    assert not warns
    top_m = bp_diff["views"]["top_ortho"]
    assert top_m["datum_aligned_iou"] >= 0.96, top_m
    assert top_m["chamfer_p90_norm"] <= 0.015, top_m
    with Image.open(io.BytesIO(out_png)) as out_img:
        assert out_img.size == (tile, tile)

    # 2) Partial fuselage-only model (Y=[-0.5..0.5]m) with union frame_bounds must NOT crop blueprint Y=[-5..5]m!
    fuse_only = _make_box_part("FuseOnly", (0.0, -0.5, -0.5), (10.0, 0.5, 0.5))
    derived_m = derive_calibration_metrics(cal, {"top_ortho": bp_png}, target_unit="m")
    bm = derived_m["blueprint_world_bounds"]
    # Union expands Y from [-0.5, 0.5] to full blueprint width [-10, 10]!
    u_min = np.array([min(0.0, bm["min"][0]), min(-0.5, bm["min"][1]), -0.5], dtype=np.float64)
    u_max = np.array([max(10.0, bm["max"][0]), max(0.5, bm["max"][1]), 0.5], dtype=np.float64)
    assert u_min[1] <= -5.0 and u_max[1] >= 5.0
    c2 = 0.5 * (u_min + u_max)
    h2 = 0.5 * float(np.linalg.norm(u_max - u_min)) * 1.22
    cad_partial = _png_bytes(rasterize_tile([fuse_only], c2, h2, xa, ya, za, tile, False, style="shaded", alpha_bg=True))
    _, partial_diff, _ = composite_blueprint_overlay(
        cad_partial,
        [{"view_type": "top_ortho", "tx": 0, "ty": 0, "tile_px": tile, "center": c2.tolist(), "half": h2, "x_axis": xa.tolist(), "y_axis": ya.tolist()}],
        cal, {"top_ortho": bp_png}, "m", highlight_diff=False,
    )
    # Full blueprint mask stays inside the tile and fuselage-only IoU is ~0.10 (reflecting missing wings, zero crop)
    assert 0.05 <= partial_diff["views"]["top_ortho"]["datum_aligned_iou"] <= 0.20


def test_vision_budget_ceiling_lifted_and_low_confidence_non_blocking(tmp_path) -> None:
    assert vision_max_rounds() == 6
    rep = VisualDiffReport(
        iteration=6,
        budget_limit=6,
        snapshot_sha256="a" * 64,
        render_artifact_ref="art_r",
        views=[{
            "attachment_id": "blueprint:top_ortho",
            "view_type": "top_ortho",
            "silhouette_iou": 0.4,
            "image_kind_used": "line_art",
            "contour_confidence": "low",
        }],
        geometry_confidence="low",
        converged=False,
        stop_reason="in_progress",
        contour_confidence_low=True,
    )
    assert rep.iteration == 6 and rep.budget_limit == 6

    # Verify vision_gate does NOT hard-block vsp_analyze when contour_confidence_low=True!
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        pid = client.post("/api/projects", json={"name": "Gate Test", "unit_system": "si"}).json()["id"]
        bp_png = _make_lineart_planform(400, 400, open_gap=True)
        img_art = client.post(
            f"/api/projects/{pid}/blueprints/upload",
            files={"file": ("open.png", bp_png, "image/png")},
        ).json()
        client.put(f"/api/projects/{pid}/blueprints", json={
            "active": True,
            "length_unit": "m",
            "uv_space": "oriented_crop",
            "views": {
                "top_ortho": {
                    "artifact_id": img_art["artifact_id"],
                    "crop": [0.0, 0.0, 1.0, 1.0],
                    "rotation_deg": 0.0,
                    "flip_x": False,
                    "flip_y": False,
                    "anchor_a_uv": [0.25, 0.3],
                    "anchor_b_uv": [0.75, 0.3],
                    "anchor_distance": 10.0,
                    "datum_uv": [0.5, 0.5],
                    "datum_world": [0.0, 0.0, 0.0],
                    "image_kind": "line_art",
                    "confirmed_by_human": True,
                },
            },
        })
        runtime = SimpleNamespace(state=state, store=state.a3store, _thread_id="thr_gate")
        vt = VisionTools(runtime, pid)
        extracted = vt.extract({"blueprint_ref": "active"})
        assert extracted.ok is True
        assert extracted.data["spec"]["scale_status"] == "confirmed_metric"
        spec_art = state.database.get_artifact(extracted.data["spec_ref"])
        assert spec_art is not None

        # Seed round 1 with contour_confidence_low=True -> require_visual_ready must return cleanly without raising!
        from app.agent3.persistence.schema import vision_round_scope
        scope = vision_round_scope(pid, spec_art.content_hash)
        entry = {"report": rep.model_dump(mode="json"), "candidate_ref": "cand_1"}
        with state.a3store._connect() as conn:
            conn.execute("INSERT INTO a3_vision_rounds VALUES (?, ?, ?)", (scope, 1, json.dumps(entry)))
        require_visual_ready(runtime, pid, "b" * 64)


def test_tightly_cropped_and_highres_lineart_and_disabled_low_conf_iou() -> None:
    # 1) Tightly cropped line-art aircraft touching top border (y=1) + corner text label -> MUST keep aircraft!
    img = Image.new("RGB", (400, 400), (255, 255, 255))
    d = ImageDraw.Draw(img)
    pts = [(200, 1), (222, 60), (360, 210), (360, 250), (220, 250), (212, 395),
           (188, 395), (180, 250), (40, 250), (40, 210), (178, 60)]
    d.polygon(pts, outline=(15, 15, 15), width=2)
    # Corner text cluster
    for tx in range(20, 74, 8):
        d.rectangle([(tx, 20), (tx + 5, 29)], fill=(20, 20, 20))
    ext = extract_blueprint_mask(_png_bytes(img), image_kind="auto")
    assert ext["image_kind_used"] == "line_art"
    assert ext["contour_confidence"] == "high"
    bx0, by0, bx1, by1 = ext["bbox"]
    assert bx0 <= 50 and bx1 >= 350 and by0 <= 10 and by1 >= 385

    # 2) High-res 3000x3000 blueprint with 1-2px vector stroke MUST survive block min-pooling!
    hi_img = Image.new("RGB", (3000, 3000), (255, 255, 255))
    hd = ImageDraw.Draw(hi_img)
    hd.polygon(
        [(1500, 400), (1650, 1100), (2600, 1600), (2600, 1850), (1620, 1820), (1580, 2600),
         (1420, 2600), (1380, 1820), (400, 1850), (400, 1600), (1350, 1100)],
        outline=(10, 10, 10),
        width=2,
    )
    ext_hi = extract_blueprint_mask(_png_bytes(hi_img), image_kind="auto")
    assert ext_hi["image_kind_used"] == "line_art"
    assert ext_hi["contour_confidence"] == "high"
    assert ext_hi["mask"].shape == (3000, 3000)

    # 3) Open-contour leak guard disables meaningless numeric datum_aligned_iou (returns None)!
    open_img = _make_lineart_planform(400, 400, open_gap=True)
    ext_open = extract_blueprint_mask(open_img, image_kind="line_art")
    assert ext_open["contour_confidence"] == "low"
    m_low = compute_aligned_mask_metrics(ext_open["mask"], ext_open["mask"], contour_confidence="low")
    assert m_low["datum_aligned_iou"] is None


def test_cross_project_isolation_and_bundle_export_import_blueprints(tmp_path) -> None:
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        pid_a = client.post("/api/projects", json={"name": "Proj A", "unit_system": "si"}).json()["id"]
        pid_b = client.post("/api/projects", json={"name": "Proj B", "unit_system": "si"}).json()["id"]
        top_png = _make_lineart_planform(400, 400)
        img_a = client.post(
            f"/api/projects/{pid_a}/blueprints/upload",
            files={"file": ("top.png", top_png, "image/png")},
        ).json()

        cal_payload = {
            "active": True,
            "length_unit": "m",
            "uv_space": "oriented_crop",
            "views": {
                "top_ortho": {
                    "artifact_id": img_a["artifact_id"],
                    "crop": [0.0, 0.0, 1.0, 1.0],
                    "rotation_deg": 0.0,
                    "flip_x": False,
                    "flip_y": False,
                    "anchor_a_uv": [0.5, 0.2],
                    "anchor_b_uv": [0.5, 0.8],
                    "anchor_distance": 12.0,
                    "datum_uv": [0.5, 0.2],
                    "datum_world": [0.0, 0.0, 0.0],
                    "image_kind": "auto",
                    "confirmed_by_human": True,
                },
            },
        }
        # Cross-project artifact ID theft MUST fail with 422!
        theft = client.put(f"/api/projects/{pid_b}/blueprints", json=cal_payload)
        assert theft.status_code == 422

        # Save on Project A, export bundle .zip, re-import into a new project -> GET /blueprints works seamlessly!
        assert client.put(f"/api/projects/{pid_a}/blueprints", json=cal_payload).status_code == 200
        exp = client.post(f"/api/projects/{pid_a}/bundle/export")
        assert exp.status_code == 200 and len(exp.content) > 100
        imp = client.post(
            "/api/projects/bundle/import",
            files={"file": ("proj_a.zip", exp.content, "application/zip")},
        )
        assert imp.status_code == 200, imp.text
        new_pid = imp.json()["project"]["id"]
        assert new_pid != pid_a
        bp_new = client.get(f"/api/projects/{new_pid}/blueprints")
        assert bp_new.status_code == 200, bp_new.text
        bp_json = bp_new.json()
        assert bp_json["active"] is True
        new_img_id = bp_json["calibration"]["views"]["top_ortho"]["artifact_id"]
        assert new_img_id != img_a["artifact_id"]
        assert bp_json["derived"]["views"]["top_ortho"]["oriented_size"] == [400, 400]


def test_orientation_transforms_side_front_overlay_render_tool_and_vision_diff(tmp_path) -> None:
    # 1) Verify orient_blueprint_image Crop -> Rotate CW -> Flip X -> Flip Y on an asymmetric marker image
    src = Image.new("RGB", (200, 100), (255, 255, 255))
    sd = ImageDraw.Draw(src)
    # Place red square in top-left of the right half (crop=[0.5, 0, 1.0, 1.0] -> 100x100 square with dot near (15, 15))
    sd.rectangle([(110, 10), (124, 24)], fill=(255, 0, 0))
    vcal_rot = BlueprintViewCalibration(
        artifact_id="a1", crop=[0.5, 0.0, 1.0, 1.0], rotation_deg=90.0, flip_x=True, flip_y=False,
        anchor_a_uv=[0.1, 0.5], anchor_b_uv=[0.9, 0.5], anchor_distance=10.0, datum_uv=[0.5, 0.5],
    )
    ori = orient_blueprint_image(_png_bytes(src), vcal_rot)
    assert ori.size == (100, 100)
    # (17, 17) -> rotate 90 CW -> (83, 17) -> flip_x -> (17, 17) (stays top-left!)
    arr = np.asarray(ori)
    assert arr[17, 17, 0] > 200 and arr[17, 17, 1] < 50

    # 2) Verify side_ortho (VIEW_LEFT: +X right, +Z up) and front_ortho (VIEW_FRONT: -Y right, +Z up) exact alignment!
    # Box X=[0..10], Y=[-4..4], Z=[-1..3] (length 10, span 8, height 4)
    box = _make_box_part("Airframe", (0.0, -4.0, -1.0), (10.0, 4.0, 3.0))
    # Side view: 0.05 m/px, datum=(0,0,0) at (100, 200) -> X=[0..10] => x=[100..300], Z=[-1..3] => y=[140..220]
    side_img = Image.new("RGB", (400, 300), (255, 255, 255))
    ImageDraw.Draw(side_img).rectangle([(100, 140), (300, 220)], outline=(10, 10, 10), width=3)
    side_png = _png_bytes(side_img)
    # Front view: 0.05 m/px, datum=(0,0,0) at (200, 200) -> -Y right: Y=[-4..4] => x=[120..280], Z=[-1..3] => y=[140..220]
    front_img = Image.new("RGB", (400, 300), (255, 255, 255))
    ImageDraw.Draw(front_img).rectangle([(120, 140), (280, 220)], outline=(10, 10, 10), width=3)
    front_png = _png_bytes(front_img)

    cal_sf = BlueprintCalibration(
        active=True, length_unit="m", uv_space="oriented_crop",
        views={
            "side_ortho": BlueprintViewCalibration(
                artifact_id="s1", anchor_a_uv=[0.25, 0.6667], anchor_b_uv=[0.75, 0.6667],
                anchor_distance=10.0, datum_uv=[0.25, 200.0 / 300.0], datum_world=[0.0, 0.0, 0.0],
                image_kind="line_art",
            ),
            "front_ortho": BlueprintViewCalibration(
                artifact_id="f1", anchor_a_uv=[0.3, 0.6667], anchor_b_uv=[0.7, 0.6667],
                anchor_distance=8.0, datum_uv=[0.5, 200.0 / 300.0], datum_world=[0.0, 0.0, 0.0],
                image_kind="line_art",
            ),
        },
    )
    center = np.array([5.0, 0.0, 1.0], dtype=np.float64)
    half = 10.0
    tile = 256
    xa_s, ya_s, za_s = camera_basis((0.0, -1.0, 0.0), (0.0, 0.0, 1.0))
    xa_f, ya_f, za_f = camera_basis((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    sheet = Image.new("RGBA", (tile * 2, tile), (0, 0, 0, 0))
    sheet.paste(rasterize_tile([box], center, half, xa_s, ya_s, za_s, tile, False, style="shaded", alpha_bg=True), (0, 0))
    sheet.paste(rasterize_tile([box], center, half, xa_f, ya_f, za_f, tile, False, style="shaded", alpha_bg=True), (tile, 0))
    frames = [
        {"view_type": "side_ortho", "tx": 0, "ty": 0, "tile_px": tile, "center": center.tolist(), "half": half, "x_axis": xa_s.tolist(), "y_axis": ya_s.tolist()},
        {"view_type": "front_ortho", "tx": tile, "ty": 0, "tile_px": tile, "center": center.tolist(), "half": half, "x_axis": xa_f.tolist(), "y_axis": ya_f.tolist()},
    ]
    _, sf_diff, sf_warns = composite_blueprint_overlay(
        _png_bytes(sheet), frames, cal_sf, {"side_ortho": side_png, "front_ortho": front_png}, "m",
    )
    assert not sf_warns
    assert sf_diff["views"]["side_ortho"]["datum_aligned_iou"] >= 0.96, sf_diff
    assert sf_diff["views"]["front_ortho"]["datum_aligned_iou"] >= 0.96, sf_diff

    # 3) End-to-end render_tool.execute(blueprint_overlay) + VisionTools.diff on blueprint:side_ortho!
    import base64
    import hashlib

    from app.agent3.design.common import ScopeError
    from app.agent3.design.render_tool import Annotations, RenderInput, RenderReceipt
    from app.agent3.design.render_tool import execute as render_execute

    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        pid = client.post("/api/projects", json={"name": "Render BP", "unit_system": "si"}).json()["id"]
        vsp_bytes = b"fake-vsp3-snapshot"
        snap_art = state.artifacts.create(
            artifact_id="snap_1", project_id=pid, artifact_type="design_candidate_vsp3",
            data=vsp_bytes, metadata={"label": "Model1"},
        )
        state.database.save_artifact(snap_art)

        # Fake DesignTools harness exercising real render_tool.execute
        sheet_bytes = _png_bytes(sheet)
        sheet_sha = hashlib.sha256(sheet_bytes).hexdigest()

        class _FakeTools:
            project_id = pid
            def __init__(self):
                self.state = state
                self.last_req = None
            def project_snapshot(self, ref):
                return snap_art
            def snapshot_label(self, item):
                return "Model1"
            def payload(self, item, api=None):
                return {"snapshot_sha256": item.content_hash}
            def browser(self, api, req, schema):
                self.last_req = req
                return RenderReceipt.model_validate({
                    "snapshot_sha256": snap_art.content_hash,
                    "width": tile * 2,
                    "height": tile,
                    "bounds": {"min": [0.0, -4.0, -1.0], "max": [10.0, 4.0, 3.0]},
                    "grid_spacing": 2.0,
                    "length_unit": "m",
                    "view_frames": frames,
                    "image": {
                        "name": "engineering-views.png",
                        "snapshot_sha256": sheet_sha,
                        "snapshot_base64": base64.b64encode(sheet_bytes).decode(),
                        "snapshot_size": len(sheet_bytes),
                    },
                })
            def _snapshot_bytes(self, prod):
                return base64.b64decode(prod.snapshot_base64)
            def save(self, kind, data, meta, parent=None):
                art = state.artifacts.create(
                    artifact_id=f"art_{hashlib.sha256(data).hexdigest()[:12]}",
                    project_id=pid, artifact_type=kind, data=data, metadata=meta, parent_artifact_id=parent,
                )
                return state.database.save_artifact(art)

        tools = _FakeTools()
        # Uncalibrated project raises BLUEPRINT_NOT_CALIBRATED
        try:
            render_execute(tools, RenderInput(snapshot_ref="snap_1", annotations=Annotations(length_unit="m", view_preset="blueprint_overlay")))
            raise AssertionError("Expected BLUEPRINT_NOT_CALIBRATED")
        except ScopeError as exc:
            assert exc.code == "BLUEPRINT_NOT_CALIBRATED"

        # Upload & calibrate side_ortho, then run render_tool.execute(blueprint_overlay)
        up_s = client.post(f"/api/projects/{pid}/blueprints/upload", files={"file": ("side.png", side_png, "image/png")}).json()
        client.put(f"/api/projects/{pid}/blueprints", json={
            "active": True, "length_unit": "m", "uv_space": "oriented_crop",
            "views": {
                "side_ortho": {
                    "artifact_id": up_s["artifact_id"],
                    "crop": [0.0, 0.0, 1.0, 1.0], "rotation_deg": 0.0, "flip_x": False, "flip_y": False,
                    "anchor_a_uv": [0.25, 200.0 / 300.0], "anchor_b_uv": [0.75, 200.0 / 300.0],
                    "anchor_distance": 10.0, "datum_uv": [0.25, 200.0 / 300.0], "datum_world": [0.0, 0.0, 0.0],
                    "image_kind": "line_art", "confirmed_by_human": True,
                },
            },
        })
        res = render_execute(tools, RenderInput(snapshot_ref="snap_1", annotations=Annotations(length_unit="m", view_preset="blueprint_overlay")))
        assert res.ok is True
        assert tools.last_req["alpha_bg"] is True
        assert tools.last_req["frame_bounds"]["mode"] == "union"
        assert tools.last_req["annotations"]["style"] == "shaded_wireframe"
        assert res.data["blueprint_diff"]["views"]["side_ortho"]["datum_aligned_iou"] >= 0.96

        # End-to-end VisionTools.extract + VisionTools.diff on blueprint:side_ortho!
        sil_side = rasterize_tile([box], center, half, xa_s, ya_s, za_s, tile, True, style="silhouette")
        sil_bytes = _png_bytes(sil_side)
        sil_art = state.artifacts.create(
            artifact_id="ren_side_1", project_id=pid, artifact_type="engineering_views_png",
            data=sil_bytes,
            metadata={
                "snapshot_sha256": snap_art.content_hash,
                "view_type": "side_ortho",
                "bounds": {"min": [0.0, -4.0, -1.0], "max": [10.0, 4.0, 3.0]},
                "length_unit": "m",
            },
        )
        state.database.save_artifact(sil_art)
        runtime = SimpleNamespace(state=state, store=state.a3store, _thread_id="thr_diff")
        vt = VisionTools(runtime, pid)
        ext_res = vt.extract({"blueprint_ref": "active"})
        diff_res = vt.diff({
            "spec_ref": ext_res.data["spec_ref"],
            "snapshot_ref": "snap_1",
            "render_refs": {"blueprint:side_ortho": "ren_side_1"},
        })
        assert diff_res.ok is True
        assert diff_res.data["converged"] is True
        assert diff_res.data["views"][0]["image_kind_used"] == "line_art"
        assert diff_res.data["views"][0]["chamfer_p90_norm"] <= 0.025

