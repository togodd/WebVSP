"""Canonical calibrated 3-view blueprint geometry, orientation, consistency & inverse-affine compositing.

Pure engineering SSOT with zero upward dependencies on app.api or app.agent3.
All view orientations match ops_render.py, renderEngineeringViews.ts, and OpenVSP Background3D.cpp:
  - top_ortho   <-> VIEW_TOP   : x_axis = (0,  1, 0) [+Y right], y_axis = (-1, 0, 0) [-X nose up]
  - side_ortho  <-> VIEW_LEFT  : x_axis = (1,  0, 0) [+X right], y_axis = ( 0, 0, 1) [+Z up]
  - front_ortho <-> VIEW_FRONT : x_axis = (0, -1, 0) [-Y right], y_axis = ( 0, 0, 1) [+Z up]
"""
from __future__ import annotations

import io
import json
import math
from typing import Annotated, Any, Literal

import numpy as np
from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engineering.vision import (
    ImageKind,
    compute_aligned_mask_metrics,
    extract_blueprint_mask,
)

MAX_BLUEPRINT_BYTES = 10 * 1024 * 1024
MAX_BLUEPRINT_PIXELS = 16_777_216
ALLOWED_VIEWS = ('top_ortho', 'side_ortho', 'front_ortho')
OrthoViewKey = Literal['top_ortho', 'side_ortho', 'front_ortho']
LengthUnit = Literal['m', 'ft', 'native']

# Exact world basis vectors per canonical orthographic view (matches Background3D.cpp & ops_render.py).
VIEW_BASIS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
    'top_ortho': ((0.0, 1.0, 0.0), (-1.0, 0.0, 0.0)),
    'side_ortho': ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    'front_ortho': ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
}

_UNIT_TO_METERS: dict[str, float] = {'m': 1.0, 'ft': 0.3048, 'native': 1.0}


def unit_scale_factor(src_unit: str, dst_unit: str) -> tuple[float, str | None]:
    """Convert lengths from src_unit to dst_unit; return (factor, optional_warning)."""
    if src_unit == dst_unit:
        return 1.0, None
    if src_unit == 'native' or dst_unit == 'native':
        return 1.0, (
            f"Blueprint unit '{src_unit}' vs model unit '{dst_unit}' involves 'native' units; "
            "assumed 1:1 scale factor."
        )
    return _UNIT_TO_METERS[src_unit] / _UNIT_TO_METERS[dst_unit], None


UVCoord = Annotated[list[Annotated[float, Field(ge=0.0, le=1.0)]], Field(min_length=2, max_length=2)]
CropBox = Annotated[list[Annotated[float, Field(ge=0.0, le=1.0)]], Field(min_length=4, max_length=4)]
Vec3 = Annotated[list[float], Field(min_length=3, max_length=3)]


class BlueprintViewCalibration(BaseModel):
    model_config = ConfigDict(extra='forbid')

    artifact_id: str = Field(min_length=1, max_length=128)
    crop: CropBox = Field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])
    rotation_deg: float = Field(default=0.0, ge=-360.0, le=360.0)
    flip_x: bool = False
    flip_y: bool = False
    anchor_a_uv: UVCoord
    anchor_b_uv: UVCoord
    anchor_distance: float = Field(gt=0.0, le=1e5)
    datum_uv: UVCoord
    datum_world: Vec3 = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    image_kind: ImageKind = 'auto'
    confirmed_by_human: bool = True

    @model_validator(mode='after')
    def _validate_geometry(self) -> BlueprintViewCalibration:
        cl, ct, cr, cb = self.crop
        if not (0.0 <= cl < cr <= 1.0 and 0.0 <= ct < cb <= 1.0):
            raise ValueError('crop requires 0 <= left < right <= 1 and 0 <= top < bottom <= 1')
        if not all(math.isfinite(v) for v in self.datum_world):
            raise ValueError('datum_world coordinates must be finite')
        if math.hypot(self.anchor_b_uv[0] - self.anchor_a_uv[0], self.anchor_b_uv[1] - self.anchor_a_uv[1]) < 1e-4:
            raise ValueError('anchor_a_uv and anchor_b_uv must be distinct points')
        return self


class BlueprintCalibration(BaseModel):
    model_config = ConfigDict(extra='forbid')

    active: bool = True
    length_unit: LengthUnit = 'm'
    uv_space: Literal['oriented_crop'] = 'oriented_crop'
    views: dict[OrthoViewKey, BlueprintViewCalibration] = Field(default_factory=dict)

    @model_validator(mode='after')
    def _validate_active(self) -> BlueprintCalibration:
        if self.active and not self.views:
            raise ValueError('Active blueprint calibration must specify at least one orthographic view')
        return self


def normalize_blueprint_upload(raw_bytes: bytes) -> tuple[bytes, int, int]:
    """Validate uploaded PNG/JPEG/WEBP image bytes and re-encode as canonical PNG."""
    if not raw_bytes:
        raise ValueError('BLUEPRINT_EMPTY: uploaded image is empty')
    if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
        raise ValueError(f'BLUEPRINT_TOO_LARGE: image exceeds {MAX_BLUEPRINT_BYTES // (1024 * 1024)} MiB limit')
    try:
        with Image.open(io.BytesIO(raw_bytes), formats=['PNG', 'JPEG', 'WEBP']) as img:
            w, h = img.size
            if w < 8 or h < 8:
                raise ValueError('BLUEPRINT_TOO_SMALL: image must be at least 8x8 pixels')
            if w * h > MAX_BLUEPRINT_PIXELS:
                raise ValueError('BLUEPRINT_TOO_LARGE: image exceeds 16 megapixels')
            rgba = img.convert('RGBA')
            bg = Image.new('RGBA', (w, h), (255, 255, 255, 255))
            flat = Image.alpha_composite(bg, rgba).convert('RGB')
            buf = io.BytesIO()
            flat.save(buf, format='PNG', compress_level=4)
            return buf.getvalue(), w, h
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f'BLUEPRINT_INVALID_IMAGE: unsupported or corrupt PNG/JPEG/WEBP ({exc})') from exc


def orient_blueprint_image(
    raw_bytes: bytes,
    view: BlueprintViewCalibration,
) -> Image.Image:
    """Apply canonical order Crop -> Rotate CW -> Flip X -> Flip Y to match uv_space='oriented_crop'."""
    with Image.open(io.BytesIO(raw_bytes), formats=['PNG', 'JPEG', 'WEBP']) as src:
        rgba = src.convert('RGBA')
        bg = Image.new('RGBA', src.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, rgba).convert('RGB')
        w, h = img.size
        cl, ct, cr, cb = view.crop
        x0 = max(0, min(w - 1, int(round(cl * w))))
        y0 = max(0, min(h - 1, int(round(ct * h))))
        x1 = max(x0 + 1, min(w, int(round(cr * w))))
        y1 = max(y0 + 1, min(h, int(round(cb * h))))
        if (x1 - x0) < 4 or (y1 - y0) < 4:
            raise ValueError('BLUEPRINT_CROP_TOO_SMALL: cropped view must be at least 4x4 pixels')
        img = img.crop((x0, y0, x1, y1))

        # rotation_deg is clockwise (matching Canvas2D ctx.rotate); Pillow rotate() is CCW.
        rot = float(view.rotation_deg) % 360.0
        if abs(rot - 90.0) < 1e-6:
            img = img.transpose(Image.Transpose.ROTATE_270)
        elif abs(rot - 180.0) < 1e-6:
            img = img.transpose(Image.Transpose.ROTATE_180)
        elif abs(rot - 270.0) < 1e-6:
            img = img.transpose(Image.Transpose.ROTATE_90)
        elif rot > 1e-6:
            img = img.rotate(-rot, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 255, 255))

        if view.flip_x:
            img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if view.flip_y:
            img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        return img


def derive_calibration_metrics(
    calibration: BlueprintCalibration,
    view_raw_bytes: dict[str, bytes],
    *,
    target_unit: str | None = None,
) -> dict[str, Any]:
    """Compute per-view units_per_pixel, world bounds, oriented dimensions, and <=3% cross-view consistency."""
    dst_unit = target_unit or calibration.length_unit
    u_factor, unit_warning = unit_scale_factor(calibration.length_unit, dst_unit)

    per_view: dict[str, dict[str, Any]] = {}
    axis_min: list[float | None] = [None, None, None]
    axis_max: list[float | None] = [None, None, None]
    # Track measured foreground extents along world axes (X=0, Y=1, Z=2) for cross-view consistency.
    fg_axis_extents: dict[int, list[tuple[str, float]]] = {0: [], 1: [], 2: []}

    for vkey, vcal in calibration.views.items():
        raw = view_raw_bytes.get(vkey)
        if raw is None:
            raise ValueError(f"Missing image bytes for blueprint view '{vkey}' ({vcal.artifact_id})")
        oriented = orient_blueprint_image(raw, vcal)
        ow, oh = oriented.size
        d_px = math.hypot(
            (vcal.anchor_b_uv[0] - vcal.anchor_a_uv[0]) * ow,
            (vcal.anchor_b_uv[1] - vcal.anchor_a_uv[1]) * oh,
        )
        if d_px < 4.0:
            raise ValueError(f"View '{vkey}' scale anchors are too close ({d_px:.2f} px < 4 px)")
        upp_cal = float(vcal.anchor_distance / d_px)
        upp_dst = upp_cal * u_factor

        bx = np.asarray(VIEW_BASIS[vkey][0], dtype=np.float64)
        by = np.asarray(VIEW_BASIS[vkey][1], dtype=np.float64)
        datum_w = np.asarray(vcal.datum_world, dtype=np.float64) * u_factor
        ix0 = float(vcal.datum_uv[0] * ow)
        iy0 = float(vcal.datum_uv[1] * oh)

        # Foreground extent extraction for cross-view <=3% consistency AND tight framing bounds.
        fg_extent_world: list[float] | None = None
        contour_conf: str | None = None
        image_kind_used: str | None = None
        frame_px_box: tuple[float, float, float, float] = (0.0, 0.0, float(ow), float(oh))
        try:
            buf = io.BytesIO()
            oriented.save(buf, format='PNG', compress_level=1)
            ext = extract_blueprint_mask(buf.getvalue(), image_kind=vcal.image_kind)
            fx0, fy0, fx1, fy1 = ext['bbox']
            fw_w = (fx1 - fx0) * upp_dst
            fh_w = (fy1 - fy0) * upp_dst
            fg_extent_world = [round(fw_w, 4), round(fh_w, 4)]
            contour_conf = ext['contour_confidence']
            image_kind_used = ext['image_kind_used']
            if contour_conf != 'low':
                ax_x = int(np.argmax(np.abs(bx)))
                ax_y = int(np.argmax(np.abs(by)))
                fg_axis_extents[ax_x].append((vkey, fw_w))
                fg_axis_extents[ax_y].append((vkey, fh_w))
                # Frame blueprint_overlay around the actual aircraft envelope (+6% pad), NOT wide blank sheet margins.
                pad_x = max(4.0, 0.06 * float(fx1 - fx0))
                pad_y = max(4.0, 0.06 * float(fy1 - fy0))
                frame_px_box = (
                    max(0.0, float(fx0) - pad_x),
                    max(0.0, float(fy0) - pad_y),
                    min(float(ow), float(fx1) + pad_x),
                    min(float(oh), float(fy1) + pad_y),
                )
        except ValueError:
            pass

        # World coordinates of the 4 framing corners (aircraft envelope when extracted, else oriented crop).
        bx0_f, by0_f, bx1_f, by1_f = frame_px_box
        corners_w = np.array([
            datum_w + (cx - ix0) * upp_dst * bx + (iy0 - cy) * upp_dst * by
            for cx, cy in ((bx0_f, by0_f), (bx1_f, by0_f), (bx0_f, by1_f), (bx1_f, by1_f))
        ], dtype=np.float64)
        c_min = corners_w.min(axis=0)
        c_max = corners_w.max(axis=0)
        for ax in range(3):
            if abs(bx[ax]) > 0.5 or abs(by[ax]) > 0.5:
                axis_min[ax] = float(c_min[ax]) if axis_min[ax] is None else min(axis_min[ax], float(c_min[ax]))
                axis_max[ax] = float(c_max[ax]) if axis_max[ax] is None else max(axis_max[ax], float(c_max[ax]))

        per_view[vkey] = {
            'artifact_id': vcal.artifact_id,
            'oriented_size': [ow, oh],
            'units_per_pixel': round(upp_dst, 6),
            'width_world': round(ow * upp_dst, 4),
            'height_world': round(oh * upp_dst, 4),
            'datum_px': [round(ix0, 2), round(iy0, 2)],
            'datum_world': [round(float(v), 4) for v in datum_w],
            'length_unit': dst_unit,
            **({'foreground_extent_world': fg_extent_world} if fg_extent_world is not None else {}),
            **({'image_kind_used': image_kind_used} if image_kind_used is not None else {}),
            **({'contour_confidence': contour_conf} if contour_conf is not None else {}),
        }

    # Cross-view consistency check (<= 3% tolerance on shared world axes: X=length, Y=span, Z=height).
    axis_labels = {0: 'length (X)', 1: 'span (Y)', 2: 'height (Z)'}
    checks: list[dict[str, Any]] = []
    consistency_warnings: list[str] = []
    if unit_warning:
        consistency_warnings.append(unit_warning)
    max_mismatch = 0.0
    for ax in (0, 1, 2):
        entries = fg_axis_extents[ax]
        if len(entries) < 2:
            continue
        for idx_a in range(len(entries)):
            for idx_b in range(idx_a + 1, len(entries)):
                va, ea = entries[idx_a]
                vb, eb = entries[idx_b]
                denom = max(ea, eb, 1e-9)
                mismatch = abs(ea - eb) / denom
                max_mismatch = max(max_mismatch, mismatch)
                ok = mismatch <= 0.03
                checks.append({
                    'axis': axis_labels[ax],
                    'view_a': va,
                    'extent_a': round(ea, 4),
                    'view_b': vb,
                    'extent_b': round(eb, 4),
                    'rel_diff': round(mismatch, 4),
                    'within_3pct': ok,
                })
                if not ok:
                    consistency_warnings.append(
                        f"Cross-view {axis_labels[ax]} mismatch {mismatch * 100:.1f}% (>3%): "
                        f"{va}={ea:.3f} vs {vb}={eb:.3f} {dst_unit}."
                    )

    return {
        'length_unit': dst_unit,
        'views': per_view,
        'blueprint_world_bounds': {'min': axis_min, 'max': axis_max},
        'consistency': {
            'ok': all(c['within_3pct'] for c in checks),
            'max_mismatch_frac': round(max_mismatch, 4),
            'checks': checks,
            'warnings': consistency_warnings,
        },
    }


def _inverse_affine_coeffs(
    frame: dict[str, Any],
    view_cal: BlueprintViewCalibration,
    oriented_size: tuple[int, int],
    upp_model: float,
    datum_world_model: np.ndarray,
) -> tuple[float, float, float, float, float, float]:
    """Derive exact Pillow AFFINE (A, B, C, D, E, F) mapping tile pixel (ox, oy) -> blueprint (ix, iy)."""
    vtype = str(frame['view_type'])
    bx = np.asarray(VIEW_BASIS[vtype][0], dtype=np.float64)
    by = np.asarray(VIEW_BASIS[vtype][1], dtype=np.float64)
    ex = np.asarray(frame['x_axis'], dtype=np.float64)
    ey = np.asarray(frame['y_axis'], dtype=np.float64)
    center = np.asarray(frame['center'], dtype=np.float64)
    half = float(frame['half'])
    tile_px = float(frame['tile_px'])
    ow, oh = oriented_size

    k = (2.0 * half) / (tile_px * upp_model)
    axx = float(np.dot(ex, bx))
    ayx = float(np.dot(ey, bx))
    axy = float(np.dot(ex, by))
    ayy = float(np.dot(ey, by))

    dc = center - datum_world_model
    ix0 = float(view_cal.datum_uv[0] * ow)
    iy0 = float(view_cal.datum_uv[1] * oh)

    a = k * axx
    b = -k * ayx
    c = ix0 + float(np.dot(dc, bx)) / upp_model + 0.5 * k * tile_px * (-axx + ayx)

    d = -k * axy
    e = k * ayy
    f = iy0 - float(np.dot(dc, by)) / upp_model + 0.5 * k * tile_px * (axy - ayy)
    return (a, b, c, d, e, f)


def composite_blueprint_overlay(
    cad_rgba_png: bytes,
    view_frames: list[dict[str, Any]],
    calibration: BlueprintCalibration,
    view_raw_bytes: dict[str, bytes],
    model_length_unit: str,
    *,
    highlight_diff: bool = False,
) -> tuple[bytes, dict[str, Any], list[str]]:
    """Composite world-aligned calibrated blueprints underneath transparent CAD RGBA tiles.

    Returns ``(composited_png_bytes, blueprint_diff_dict, warnings)``.
    """
    warnings: list[str] = []
    u_factor, unit_warn = unit_scale_factor(calibration.length_unit, model_length_unit)
    if unit_warn:
        warnings.append(unit_warn)

    with Image.open(io.BytesIO(cad_rgba_png), formats=['PNG']) as cad_img:
        cad_rgba = cad_img.convert('RGBA')
        out_w, out_h = cad_rgba.size

    canvas = Image.new('RGBA', (out_w, out_h), (245, 247, 250, 255))
    diff_views: dict[str, dict[str, Any]] = {}

    for frame in view_frames:
        vtype = str(frame.get('view_type') or '')
        tx = int(frame['tx'])
        ty = int(frame['ty'])
        tile_px = int(frame['tile_px'])
        cad_tile = cad_rgba.crop((tx, ty, tx + tile_px, ty + tile_px))

        if vtype in calibration.views and vtype in VIEW_BASIS and vtype in view_raw_bytes:
            vcal = calibration.views[vtype]
            oriented = orient_blueprint_image(view_raw_bytes[vtype], vcal)
            ow, oh = oriented.size
            d_px = math.hypot(
                (vcal.anchor_b_uv[0] - vcal.anchor_a_uv[0]) * ow,
                (vcal.anchor_b_uv[1] - vcal.anchor_a_uv[1]) * oh,
            )
            if d_px < 4.0:
                warnings.append(f"Skipped blueprint overlay on {vtype}: degenerate scale anchor.")
                base_tile = Image.new('RGBA', (tile_px, tile_px), (245, 247, 250, 255))
                merged = Image.alpha_composite(base_tile, cad_tile)
                canvas.paste(merged, (tx, ty))
                continue

            upp_model = (vcal.anchor_distance / d_px) * u_factor
            datum_w_model = np.asarray(vcal.datum_world, dtype=np.float64) * u_factor
            coeffs = _inverse_affine_coeffs(frame, vcal, (ow, oh), upp_model, datum_w_model)

            warped_bp = oriented.transform(
                (tile_px, tile_px),
                Image.Transform.AFFINE,
                coeffs,
                resample=Image.Resampling.BICUBIC,
                fillcolor=(248, 250, 252),
            )
            # Lightly soften pure-black blueprint strokes (blend 22% toward white) so CAD lines remain crisp.
            bp_arr = np.asarray(warped_bp, dtype=np.float32)
            bp_soft = np.clip(np.rint(bp_arr * 0.78 + 255.0 * 0.22), 0, 255).astype(np.uint8)
            base_tile = Image.fromarray(bp_soft, mode='RGB').convert('RGBA')

            # Compute world-datum-aligned quantitative metrics by extracting the clean mask in
            # oriented crop space and warping that exact boolean mask with the identical affine coeffs.
            cad_arr = np.asarray(cad_tile)
            cad_mask = cad_arr[:, :, 3] > 24
            try:
                ori_buf = io.BytesIO()
                oriented.save(ori_buf, format='PNG', compress_level=1)
                bp_ext = extract_blueprint_mask(ori_buf.getvalue(), image_kind=vcal.image_kind)
                bp_mask_ori = Image.fromarray((bp_ext['mask'].astype(np.uint8) * 255), mode='L')
                bp_mask_tile = bp_mask_ori.transform(
                    (tile_px, tile_px),
                    Image.Transform.AFFINE,
                    coeffs,
                    resample=Image.Resampling.NEAREST,
                    fillcolor=0,
                )
                bp_mask = np.asarray(bp_mask_tile) > 127
                metrics = compute_aligned_mask_metrics(
                    bp_mask, cad_mask, contour_confidence=bp_ext['contour_confidence'],
                )
                diff_views[vtype] = {
                    'image_kind_used': bp_ext['image_kind_used'],
                    **metrics,
                }
                if highlight_diff:
                    ov = np.zeros((tile_px, tile_px, 4), dtype=np.uint8)
                    ov[bp_mask & (~cad_mask)] = [220, 38, 38, 90]   # blueprint-only red tint
                    ov[cad_mask & (~bp_mask)] = [37, 99, 235, 90]   # CAD-only blue tint
                    base_tile = Image.alpha_composite(base_tile, Image.fromarray(ov, mode='RGBA'))
            except ValueError as exc:
                warnings.append(f"Quantitative diff skipped on {vtype}: {exc}")

            merged = Image.alpha_composite(base_tile, cad_tile)
            draw = ImageDraw.Draw(merged, 'RGBA')
            draw.rectangle([(6, 6), (220, 26)], fill=(15, 23, 42, 200))
            draw.text((12, 10), f"{vtype.upper()} · BLUEPRINT OVERLAY", fill=(248, 250, 252, 255))
            draw.rectangle([(0, 0), (tile_px - 1, tile_px - 1)], outline=(148, 163, 184, 255), width=1)
            canvas.paste(merged, (tx, ty))
        else:
            base_tile = Image.new('RGBA', (tile_px, tile_px), (245, 247, 250, 255))
            merged = Image.alpha_composite(base_tile, cad_tile)
            draw = ImageDraw.Draw(merged, 'RGBA')
            tag = 'ISOMETRIC 3D' if vtype in {'iso_3d', 'isometric'} else f"{vtype.upper()} (UNCALIBRATED)"
            draw.rectangle([(6, 6), (210, 26)], fill=(15, 23, 42, 175))
            draw.text((12, 10), tag, fill=(248, 250, 252, 255))
            draw.rectangle([(0, 0), (tile_px - 1, tile_px - 1)], outline=(203, 213, 225, 255), width=1)
            canvas.paste(merged, (tx, ty))

    out_buf = io.BytesIO()
    canvas.convert('RGB').save(out_buf, format='PNG', compress_level=4)

    chamfers = [v['chamfer_p90_norm'] for v in diff_views.values() if v.get('chamfer_p90_norm') is not None]
    ious = [v['datum_aligned_iou'] for v in diff_views.values() if v.get('datum_aligned_iou') is not None]
    any_low_conf = any(v.get('contour_confidence') == 'low' for v in diff_views.values())
    summary_diff = {
        'views': diff_views,
        'calibrated_view_count': len(diff_views),
        'worst_chamfer_p90_norm': round(max(chamfers), 4) if chamfers else None,
        'worst_datum_aligned_iou': round(min(ious), 4) if ious else None,
        'contour_confidence_low': any_low_conf,
        'highlight_diff': highlight_diff,
    }
    return out_buf.getvalue(), summary_diff, warnings


def load_project_blueprint(
    database: Any,
    artifacts: Any,
    project_id: str,
    *,
    blueprint_ref: str | None = None,
) -> tuple[Any, BlueprintCalibration, dict[str, bytes]] | None:
    """Resolve the active (or explicitly referenced) project blueprint calibration & view PNG bytes.

    Respects append-only ``{"active": false}`` tombstone versions. Returns ``None`` when no active
    blueprint calibration exists for ``project_id``.
    """
    cal_art = None
    if blueprint_ref and blueprint_ref != 'active':
        item = database.get_artifact(blueprint_ref)
        if item is None or item.project_id != project_id or item.type != 'blueprint_calibration_json':
            raise ValueError(f"BLUEPRINT_NOT_FOUND: calibration artifact '{blueprint_ref}' not found in project")
        cal_art = item
    else:
        cals = [a for a in database.list_artifacts(project_id) if a.type == 'blueprint_calibration_json']
        if not cals:
            return None
        cal_art = cals[-1]

    raw_json = json.loads(artifacts.read_bytes(cal_art.content_hash))
    if not isinstance(raw_json, dict) or not raw_json.get('active', False):
        return None
    calibration = BlueprintCalibration.model_validate(raw_json)
    view_bytes: dict[str, bytes] = {}
    for vkey, vcal in calibration.views.items():
        img_art = database.get_artifact(vcal.artifact_id)
        if img_art is None or img_art.project_id != project_id or img_art.type != 'blueprint_image_png':
            raise ValueError(
                f"BLUEPRINT_IMAGE_MISSING: artifact '{vcal.artifact_id}' for view '{vkey}' not found in project"
            )
        view_bytes[vkey] = artifacts.read_bytes(img_art.content_hash)
    return cal_art, calibration, view_bytes

