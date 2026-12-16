"""Deterministic orthographic silhouette & line-art measurements. No inferred engineering physics.

Supports both clean filled silhouettes and real engineering 3-view line-art drawings
(with automatic border-frame/text stripping, morphological closing + exterior flood-fill,
open-contour leak guard, and bidirectional outer-contour Chamfer distance).
"""
from __future__ import annotations

import io
import math
from typing import Any, Literal

import numpy as np
from PIL import Image
from scipy.ndimage import (
    binary_closing,
    binary_erosion,
    binary_fill_holes,
    distance_transform_edt,
    label,
)

MAX_PIXELS = 16_777_216
_WORK_MAX_DIM = 512
ImageKind = Literal['auto', 'line_art', 'silhouette']


def _otsu_threshold(gray: np.ndarray) -> int:
    """Fast 256-bin Otsu threshold on a uint8 grayscale image."""
    hist = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    total = float(hist.sum())
    if total <= 0:
        return 128
    bins = np.arange(256, dtype=np.float64)
    cum_w = np.cumsum(hist)
    cum_m = np.cumsum(hist * bins)
    total_m = cum_m[-1]
    w_bg = cum_w
    w_fg = total - cum_w
    valid = (w_bg > 0) & (w_fg > 0)
    if not np.any(valid):
        return 128
    m_bg = np.where(valid, cum_m / np.maximum(w_bg, 1.0), 0.0)
    m_fg = np.where(valid, (total_m - cum_m) / np.maximum(w_fg, 1.0), 0.0)
    between = np.where(valid, w_bg * w_fg * (m_bg - m_fg) ** 2, -1.0)
    return int(np.argmax(between))


def _disk_struct(radius: int) -> np.ndarray:
    r = max(1, int(radius))
    yy, xx = np.ogrid[-r : r + 1, -r : r + 1]
    return (xx * xx + yy * yy) <= (r * r)


def _min_pool_downsample(gray: np.ndarray, target_h: int, target_w: int) -> np.ndarray:
    """Block min-pool grayscale image to (target_h, target_w) so 1-2px dark vector strokes stay unbroken."""
    h, w = gray.shape
    r_idx = np.clip(np.linspace(0, h, target_h + 1, dtype=np.int32)[:-1], 0, h - 1)
    c_idx = np.clip(np.linspace(0, w, target_w + 1, dtype=np.int32)[:-1], 0, w - 1)
    pooled_rows = np.minimum.reduceat(gray, r_idx, axis=0)
    return np.minimum.reduceat(pooled_rows, c_idx, axis=1)


def _strip_border_frames(raw_dark: np.ndarray) -> np.ndarray:
    """Remove drawing borders, concentric frames, title blocks, and detached straight dimension rules."""
    h, w = raw_dark.shape
    if h < 8 or w < 8:
        return raw_dark
    cleaned = raw_dark.copy()
    struct8 = np.ones((3, 3), dtype=bool)
    comp, n_comp = label(cleaned, structure=struct8)
    if n_comp <= 0:
        return cleaned
    # Scale border band to catch 1-3% inset single/double CAD borders & panel dividers on 2000-4000px sheets.
    band = max(4, min(14, int(round(0.032 * min(w, h)))))
    for cid in range(1, n_comp + 1):
        m = comp == cid
        ys, xs = np.nonzero(m)
        if xs.size == 0:
            continue
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        bw = x1 - x0 + 1
        bh = y1 - y0 + 1
        fill_density = float(xs.size) / max(float(bw * bh), 1.0)
        # Detached razor-thin straight horizontal/vertical dimension bars or centerlines anywhere in crop.
        if min(bw, bh) <= 4 and max(bw, bh) >= max(24, int(0.22 * max(w, h))) and max(bw, bh) >= 18 * max(min(bw, bh), 1):
            cleaned[m] = False
            continue
        touch_l = x0 <= band
        touch_r = x1 >= w - 1 - band
        touch_t = y0 <= band
        touch_b = y1 >= h - 1 - band
        n_edges = int(touch_l) + int(touch_r) + int(touch_t) + int(touch_b)
        if n_edges == 0:
            continue
        in_border_band = (xs <= band) | (xs >= w - 1 - band) | (ys <= band) | (ys >= h - 1 - band)
        border_frac = float(np.count_nonzero(in_border_band)) / float(xs.size)
        # Outer drawing border / double frame / title-block box hugging >=2 edges.
        if n_edges >= 2 and border_frac >= 0.40 and (bw >= 0.50 * w or bh >= 0.50 * h) and fill_density < 0.25:
            cleaned[m] = False
            continue
        # Corner title-block box hugging two adjacent borders (compact rectangular hollow frame in corner).
        if n_edges >= 2 and border_frac >= 0.22 and bw <= 0.45 * w and bh <= 0.35 * h and fill_density < 0.30:
            cleaned[m] = False
            continue
        # Thin straight axis-aligned edge rule / frame divider near any border.
        thin_limit = max(6, int(0.06 * min(w, h)))
        if border_frac >= 0.60 and min(bw, bh) <= thin_limit and (bw >= 0.40 * w or bh >= 0.40 * h):
            cleaned[m] = False
    return cleaned


def _decode_gray(data: bytes) -> tuple[np.ndarray, tuple[int, int]]:
    with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG', 'WEBP']) as image:
        if image.width * image.height > MAX_PIXELS:
            raise ValueError('VISION_IMAGE_BOUND: use an image of at most 16 megapixels')
        rgba = image.convert('RGBA')
        background = Image.new('RGBA', image.size, 'white')
        gray = Image.alpha_composite(background, rgba).convert('L')
        return np.asarray(gray, dtype=np.uint8), gray.size


def extract_blueprint_mask(
    data: bytes,
    *,
    image_kind: ImageKind = 'auto',
) -> dict[str, Any]:
    """Extract outer envelope mask from either solid silhouette or engineering line-art blueprint.

    Returns ``mask`` (bool HxW at oriented image size), ``bbox`` (x0,y0,x1,y1), ``full_size``,
    ``image_kind_used`` ('silhouette' | 'line_art'), ``contour_confidence`` ('high' | 'medium' | 'low'),
    and ``fill_ratio``.
    """
    gray_orig, full_size = _decode_gray(data)
    orig_h, orig_w = gray_orig.shape
    if orig_h < 4 or orig_w < 4:
        raise ValueError('VISION_EMPTY_FOREGROUND: image dimensions too small')

    # Handle classic dark-background cyanotypes transparently.
    base_arr = gray_orig
    if float(np.median(base_arr)) < 96.0:
        base_arr = (255 - base_arr).astype(np.uint8)

    # Normalize working resolution to max 512px:
    # - For line_art/auto, block min-pool preserves 1-2px dark strokes on 2000-4000px blueprints;
    # - For explicit silhouette, NEAREST preserves crisp silhouette boundaries with zero dilation.
    scale_factor = 1.0
    nw, nh = orig_w, orig_h
    work_arr = base_arr
    if max(orig_h, orig_w) > _WORK_MAX_DIM:
        scale_factor = _WORK_MAX_DIM / float(max(orig_h, orig_w))
        nw = max(4, int(round(orig_w * scale_factor)))
        nh = max(4, int(round(orig_h * scale_factor)))
        if image_kind == 'silhouette':
            work_img = Image.fromarray(base_arr, mode='L').resize((nw, nh), Image.Resampling.NEAREST)
            work_arr = np.asarray(work_img, dtype=np.uint8)
        else:
            work_arr = _min_pool_downsample(base_arr, nh, nw)

    wh, ww = work_arr.shape
    if int(work_arr.max()) - int(work_arr.min()) < 16:
        raise ValueError('VISION_EMPTY_FOREGROUND: uniform image with no foreground contrast')

    t_otsu = _otsu_threshold(work_arr)
    # Keep classic <128 behavior for clean silhouettes while capturing anti-aliased strokes up to Otsu.
    t_thresh = min(224, max(128, t_otsu))
    raw_dark = work_arr < t_thresh
    if int(np.count_nonzero(raw_dark)) < 4:
        raise ValueError('VISION_EMPTY_FOREGROUND: expected a dark silhouette or line-art drawing')

    # Classify line_art vs silhouette cleanly via morphological erosion interior ratio on frame-stripped strokes.
    stripped_probe = _strip_border_frames(raw_dark)
    if int(np.count_nonzero(stripped_probe)) < 4:
        stripped_probe = raw_dark

    if image_kind == 'auto':
        eroded = binary_erosion(stripped_probe, structure=np.ones((3, 3), dtype=bool), iterations=2)
        interior_ratio = float(np.count_nonzero(eroded)) / max(float(np.count_nonzero(stripped_probe)), 1.0)
        eff_kind: Literal['silhouette', 'line_art'] = 'line_art' if interior_ratio < 0.25 else 'silhouette'
    else:
        eff_kind = image_kind

    contour_confidence: Literal['high', 'medium', 'low'] = 'high'
    if eff_kind == 'silhouette':
        # If auto-detected silhouette on a high-res image, re-sample with NEAREST so min-pool adds 0px dilation.
        if scale_factor < 1.0 and image_kind == 'auto':
            near_arr = np.asarray(
                Image.fromarray(base_arr, mode='L').resize((nw, nh), Image.Resampling.NEAREST),
                dtype=np.uint8,
            )
            near_t = min(224, max(128, _otsu_threshold(near_arr)))
            raw_dark = near_arr < near_t
        work_mask = binary_fill_holes(raw_dark)
        ys, xs = np.nonzero(work_mask)
        if xs.size < 4:
            raise ValueError('VISION_EMPTY_FOREGROUND: expected a dark filled silhouette')
        bx0, by0, bx1, by1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        fill_ratio = float(np.count_nonzero(work_mask)) / max(float((bx1 - bx0) * (by1 - by0)), 1.0)
    else:
        # Line-art anti-interference pipeline:
        # 1) Strip border-touching frames/title-blocks;
        # 2) Small-radius morphological closing (2-4 px at 512px scale);
        # 3) Exterior border flood-fill (binary_fill_holes);
        # 4) Drop small detached text/dimension-arrow clusters;
        # 5) Open-contour leak guard (filled_area / bbox_area < 0.06 -> contour_confidence='low').
        strokes = stripped_probe
        # When block min-pooling already downsampled a hi-res CAD sheet, radius 2 closes stroke
        # gaps cleanly without bridging nearby dimension lines/annotations into wingtips.
        close_r = 2 if scale_factor < 1.0 else max(2, min(3, int(round(max(wh, ww) / 200.0))))
        closed = binary_closing(strokes, structure=_disk_struct(close_r))
        filled_all = binary_fill_holes(closed)

        # Keep primary aircraft envelope(s), discarding small detached text labels and dimension ticks.
        comp, n_comp = label(filled_all, structure=np.ones((3, 3), dtype=bool))
        if n_comp > 1:
            comp_areas = np.bincount(comp.ravel())
            comp_areas[0] = 0
            max_area = int(comp_areas.max())
            # Keep main body + any substantial detached view component (>=12% of main area), drop text specks.
            keep_ids = np.flatnonzero(comp_areas >= max(40, int(0.12 * max_area)))
            if keep_ids.size > 0:
                work_mask = np.isin(comp, keep_ids)
                closed_kept = closed & work_mask
            else:
                work_mask = filled_all
                closed_kept = closed
        else:
            work_mask = filled_all
            closed_kept = closed

        ys, xs = np.nonzero(work_mask)
        if xs.size < 4:
            raise ValueError('VISION_EMPTY_FOREGROUND: expected a line-art aircraft contour')
        bx0, by0, bx1, by1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        bbox_area = max(float((bx1 - bx0) * (by1 - by0)), 1.0)
        filled_area = float(np.count_nonzero(work_mask))
        closed_area = max(float(np.count_nonzero(closed_kept)), 1.0)
        fill_ratio = filled_area / bbox_area
        closure_gain = filled_area / closed_area
        if fill_ratio < 0.06:
            contour_confidence = 'low'
        elif fill_ratio < 0.11 and closure_gain < 1.18:
            contour_confidence = 'low'
        elif closure_gain < 1.25 and fill_ratio < 0.18:
            contour_confidence = 'medium'

    # Map mask back to oriented image resolution if downsampled for closing.
    if scale_factor < 1.0:
        up = Image.fromarray((work_mask.astype(np.uint8) * 255), mode='L').resize(
            (orig_w, orig_h), Image.Resampling.NEAREST
        )
        final_mask = np.asarray(up) > 0
    else:
        final_mask = work_mask

    fys, fxs = np.nonzero(final_mask)
    if fxs.size < 4:
        raise ValueError('VISION_EMPTY_FOREGROUND: expected a dark foreground shape')
    bbox = (int(fxs.min()), int(fys.min()), int(fxs.max()) + 1, int(fys.max()) + 1)
    return {
        'mask': final_mask,
        'bbox': bbox,
        'full_size': full_size,
        'image_kind_used': eff_kind,
        'contour_confidence': contour_confidence,
        'fill_ratio': round(fill_ratio, 4),
    }


def _outer_contour(mask: np.ndarray) -> np.ndarray:
    """1-pixel outer boundary of a boolean mask."""
    if not np.any(mask):
        return np.zeros_like(mask, dtype=bool)
    eroded = binary_erosion(mask, structure=np.ones((3, 3), dtype=bool), border_value=0)
    contour = mask & (~eroded)
    return contour if np.any(contour) else mask


def _station_profile_deltas(mask_ref: np.ndarray, mask_cad: np.ndarray, n_stations: int = 17) -> dict[str, float]:
    """Compute 17-station normalized width/height/LE/TE deltas between aligned masks."""
    ys_r, xs_r = np.nonzero(mask_ref)
    if xs_r.size < 4:
        return {}
    x0, x1 = int(xs_r.min()), int(xs_r.max()) + 1
    y0, y1 = int(ys_r.min()), int(ys_r.max()) + 1
    span_x = max(x1 - x0, 1)
    span_y = max(y1 - y0, 1)
    w_deltas: list[float] = []
    le_deltas: list[float] = []
    te_deltas: list[float] = []
    for frac in np.linspace(0.05, 0.95, n_stations):
        col = min(mask_ref.shape[1] - 1, x0 + int(frac * (span_x - 1)))
        rr = np.flatnonzero(mask_ref[:, col])
        if rr.size == 0:
            continue
        ref_h = float(rr[-1] - rr[0] + 1) / span_y
        rc = np.flatnonzero(mask_cad[:, col])
        if rc.size == 0:
            # Blueprint present at this station while CAD has no coverage -> full span miss.
            w_deltas.append(ref_h)
            continue
        cad_h = float(rc[-1] - rc[0] + 1) / span_y
        w_deltas.append(abs(cad_h - ref_h))
        le_deltas.append(abs(float(rc[0] - rr[0])) / span_y)
        te_deltas.append(abs(float(rc[-1] - rr[-1])) / span_y)
    if not w_deltas:
        return {}
    return {
        'stations_evaluated': float(len(w_deltas)),
        'max_station_span_delta': round(max(w_deltas), 4),
        'mean_station_span_delta': round(float(np.mean(w_deltas)), 4),
        **({'max_le_delta': round(max(le_deltas), 4)} if le_deltas else {}),
        **({'max_te_delta': round(max(te_deltas), 4)} if te_deltas else {}),
    }


def compute_aligned_mask_metrics(
    mask_ref: np.ndarray,
    mask_cad: np.ndarray,
    *,
    contour_confidence: Literal['high', 'medium', 'low'] = 'high',
    world_aligned: bool = True,
) -> dict[str, Any]:
    """Compute world-datum-aligned IoU, symmetric outer-contour Chamfer, scale error, and 17-station deltas.

    When ``contour_confidence == 'low'`` (open-contour leak guard), ``datum_aligned_iou`` is explicitly
    disabled (``None``) so distorted leaked fill masks never mislead the LLM or vision gate.
    """
    if mask_ref.shape != mask_cad.shape:
        raise ValueError('Aligned masks must share identical (H, W) dimensions')
    union = int(np.count_nonzero(mask_ref | mask_cad))
    inter = int(np.count_nonzero(mask_ref & mask_cad))
    datum_iou = float(inter / union) if union > 0 else 0.0

    ys_r, xs_r = np.nonzero(mask_ref)
    ys_c, xs_c = np.nonzero(mask_cad)
    scale_error_frac: float | None = None
    ref_diag = float(math.hypot(mask_ref.shape[1], mask_ref.shape[0]))
    if xs_r.size >= 4 and xs_c.size >= 4:
        rw, rh = float(xs_r.max() - xs_r.min() + 1), float(ys_r.max() - ys_r.min() + 1)
        cw, ch = float(xs_c.max() - xs_c.min() + 1), float(ys_c.max() - ys_c.min() + 1)
        ref_diag = max(math.hypot(rw, rh), 1.0)
        scale_error_frac = round(max(abs(cw / max(rw, 1.0) - 1.0), abs(ch / max(rh, 1.0) - 1.0)), 4)

    c_ref = _outer_contour(mask_ref)
    c_cad = _outer_contour(mask_cad)
    chamfer_med: float | None = None
    chamfer_p90: float | None = None
    if np.any(c_ref) and np.any(c_cad):
        dt_cad = distance_transform_edt(~c_cad)
        dt_ref = distance_transform_edt(~c_ref)
        d_r2c = dt_cad[c_ref]
        d_c2r = dt_ref[c_cad]
        both = np.concatenate([d_r2c, d_c2r]) / ref_diag
        chamfer_med = round(float(np.median(both)), 4)
        chamfer_p90 = round(float(np.percentile(both, 90)), 4)

    station_deltas = _station_profile_deltas(mask_ref, mask_cad)
    return {
        'datum_aligned_iou': (
            None if (contour_confidence == 'low' or not world_aligned) else round(datum_iou, 4)
        ),
        'chamfer_median_norm': chamfer_med,
        'chamfer_p90_norm': chamfer_p90,
        'scale_error_frac': scale_error_frac,
        'contour_confidence': contour_confidence,
        'station_deltas': station_deltas,
    }
