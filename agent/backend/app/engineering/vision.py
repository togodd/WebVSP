"""Deterministic clean orthographic measurements. No inferred engineering physics.

Input is a dark, filled silhouette on a light background. Sheets/photographs require
an explicit per-view observation/crop; no automatic camera or scale inference.
"""
from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageDraw

from app.engineering.domain.vision import ReferenceImageObservation, ReferenceVisualSpec

MAX_PIXELS = 4_194_304


def silhouette(data: bytes, observation: ReferenceImageObservation | None = None):
    with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG', 'WEBP']) as image:
        if image.width * image.height > MAX_PIXELS:
            raise ValueError('VISION_IMAGE_BOUND: use an image of at most 4 megapixels')
        # Composite transparency against white before thresholding.
        rgba = image.convert('RGBA')
        background = Image.new('RGBA', image.size, 'white')
        gray = Image.alpha_composite(background, rgba).convert('L')
        full_size = gray.size
        transform = observation.alignment_transform if observation else {}
        left, top = transform.get('crop_left', 0), transform.get('crop_top', 0)
        right, bottom = transform.get('crop_right', 1), transform.get('crop_bottom', 1)
        gray = gray.crop((int(left * gray.width), int(top * gray.height),
                          int(right * gray.width), int(bottom * gray.height)))
        if transform.get('flip_x'):
            gray = gray.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if transform.get('flip_y'):
            gray = gray.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        if transform.get('rotation_deg', 0):
            gray = gray.rotate(transform['rotation_deg'], resample=Image.Resampling.NEAREST,
                               expand=True, fillcolor=255)
        mask = np.array(gray) < 128
        # Close the foreground's enclosed interior, retaining exterior gaps between parts.
        # Padding guarantees a background seed even when the crop touches the shape.
        flood = Image.new('L', (gray.width + 2, gray.height + 2), 0)
        flood.paste(Image.fromarray(mask.astype('uint8') * 255), (1, 1))
        ImageDraw.floodfill(flood, (0, 0), 128)
        mask = np.array(flood)[1:-1, 1:-1] != 128
    ys, xs = np.nonzero(mask)
    if len(xs) < 4:
        raise ValueError('VISION_EMPTY_FOREGROUND: expected a dark filled silhouette')
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    return mask, bbox, full_size


def reference_extract(data: bytes, observation: ReferenceImageObservation) -> dict:
    if observation.view_type not in {'top_ortho', 'side_ortho', 'front_ortho', 'sketch'}:
        raise ValueError('VISION_PROJECTION_REQUIRED: split sheets or calibrate perspective first')
    mask, (x0, y0, x1, y1), full = silhouette(data, observation)
    h, w = mask.shape
    # Top convention: nose up, span horizontal. Side/front: native +Z up.
    leading, trailing = [], []
    stations = {}
    for fraction in np.linspace(0, 1, 17):
        x = min(x1 - 1, x0 + int(fraction * (x1 - x0 - 1)))
        rows = np.flatnonzero(mask[:, x])
        if rows.size:
            leading.append([x / w, float(rows[0]) / h])
            trailing.append([x / w, float(rows[-1] + 1) / h])
            stations[f'{fraction:.4f}'] = float(rows[-1] - rows[0] + 1) / (y1 - y0)
    metric_scales = []
    for anchor in observation.scale_anchors:
        if anchor.value_m is not None:
            distance = math.hypot((anchor.point_b_uv[0] - anchor.point_a_uv[0]) * full[0],
                                  (anchor.point_b_uv[1] - anchor.point_a_uv[1]) * full[1])
            metric_scales.append(anchor.value_m / distance)
    if metric_scales and max(metric_scales) / min(metric_scales) > 1.05:
        raise ValueError('VISION_SCALE_CONFLICT: anchors disagree by more than 5%')
    scale = float(np.mean(metric_scales)) if metric_scales else None
    anchors = [a for a in observation.scale_anchors if a.value_m is not None]
    status = ('confirmed_metric' if all(a.confirmed_by_human for a in anchors) else 'assumed_metric') if anchors else 'unscaled_proportional'
    spec = ReferenceVisualSpec(images=[observation], scale_status=status,
        normalized_geometry={'bbox_width_to_height': (x1 - x0) / (y1 - y0)},
        unobservable_items=['aerodynamics', 'propulsion', 'structure', 'radar_cross_section'])
    return {'spec': spec.model_dump(mode='json'), 'bbox_px': [x0, y0, x1, y1],
            'foreground_pixels': int(mask.sum()), 'leading_edge_uv': leading,
            'trailing_edge_uv': trailing, 'station_chord_ratios': stations,
            'meters_per_pixel': scale,
            'extent_m': [(x1 - x0) * scale, (y1 - y0) * scale] if scale else None,
            'method': 'pillow_numpy_dark_mask_128_closed_outline_crop_isotropic_v1',
            'measurement_scope': 'Filled silhouette; crop excludes labels and scale bar; edges in transformed crop UV.'}


def _normalized(mask, bbox, tile=512):
    """Isotropic bbox alignment preserves aspect ratio; absolute scale is separate."""
    x0, y0, x1, y1 = bbox
    cropped = Image.fromarray(mask[y0:y1, x0:x1].astype('uint8') * 255)
    factor = (tile - 4) / max(cropped.size)
    resized = cropped.resize((max(1, round(cropped.width * factor)), max(1, round(cropped.height * factor))),
                             Image.Resampling.NEAREST)
    result = Image.new('L', (tile, tile))
    result.paste(resized, ((tile - resized.width) // 2, (tile - resized.height) // 2))
    return np.array(result) > 0


def visual_diff(reference: bytes, render: bytes, observation: ReferenceImageObservation,
                *, render_extent_m: list[float] | None = None) -> tuple[dict, bytes]:
    measured = reference_extract(reference, observation)
    a, abox, _ = silhouette(reference, observation)
    b, bbox, _ = silhouette(render)
    a, b = _normalized(a, abox), _normalized(b, bbox)
    iou = float(np.count_nonzero(a & b) / np.count_nonzero(a | b))
    scale_error = None
    if measured['extent_m'] is not None:
        if render_extent_m is None or len(render_extent_m) != 2 or not all(math.isfinite(v) and v > 0 for v in render_extent_m):
            raise ValueError('VISION_RENDER_SCALE_REQUIRED: verified metric render extents required')
        scale_error = max(abs(actual / expected - 1) for actual, expected in zip(render_extent_m, measured['extent_m']))
    rgb = np.full((*a.shape, 3), 255, dtype='uint8')
    rgb[a & ~b] = [220, 40, 40]  # reference-only red
    rgb[b & ~a] = [40, 80, 220]  # candidate-only blue
    rgb[a & b] = [95, 95, 115]
    output = io.BytesIO()
    Image.fromarray(rgb).save(output, format='PNG')
    ref_ratio = (abox[2] - abox[0]) / (abox[3] - abox[1])
    render_ratio = (bbox[2] - bbox[0]) / (bbox[3] - bbox[1])
    return {'attachment_id': observation.attachment_id, 'view_type': observation.view_type,
            'silhouette_iou': iou, 'scale_error_frac': scale_error,
            'proportion_deltas': {'bbox_width_to_height': render_ratio - ref_ratio}}, output.getvalue()
