"""Headless native orthographic & isometric 4-view PNG renderer orchestrator for OpenVSP 3.55.0.

Provides contract-identical parity with ``web/frontend/src/viewport/renderEngineeringViews.ts``
without requiring a browser tab or WebGL GPU by coordinating:
- ``render_extract``: OpenVSP mesh/subsurface extraction via EXPORT_OBJ & CompPnt01.
- ``render_audit``: deterministic geometry audit (detached parts, asymmetry, overhangs, ratios).
- ``render_raster``: vectorized NumPy barycentric Z-buffer & Pillow 2D engineering annotations.
"""
from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from native_worker.common import encode_product
from native_worker.render_audit import compute_geometry_audit
from native_worker.render_extract import extract_parts
from native_worker.render_raster import (
    camera_basis,
    draw_overlays,
    load_font,
    rasterize_tile,
)

_ALL_VIEWS = (
    {"name": "TOP · X/Y · nose −X up", "dir": (0.0, 0.0, 1.0), "up": (-1.0, 0.0, 0.0)},
    {"name": "SIDE · X/Z", "dir": (0.0, -1.0, 0.0), "up": (0.0, 0.0, 1.0)},
    {"name": "FRONT · Y/Z", "dir": (-1.0, 0.0, 0.0), "up": (0.0, 0.0, 1.0)},
    {"name": "ISOMETRIC", "dir": (1.0, -1.0, 1.0), "up": (0.0, 0.0, 1.0)},
)

_SILHOUETTE_INDEX = {
    "top_ortho": 0,
    "side_ortho": 1,
    "front_ortho": 2,
}


def run_render_views(snapshot_sha: str, args: dict[str, Any], workdir: Path) -> dict[str, Any]:
    """Render 4 orthographic/isometric views (or 1 silhouette view) from the loaded OpenVSP model."""
    annotations = dict(args.get("annotations") or {})
    length_unit = str(annotations.get("length_unit") or "m")
    if length_unit not in {"m", "ft", "native"}:
        raise ValueError(f"Unsupported length_unit: {length_unit}")
    silhouette = annotations.get("silhouette_view")
    if silhouette is not None and silhouette not in _SILHOUETTE_INDEX:
        raise ValueError(f"Unsupported silhouette_view: {silhouette}")

    raw_tile = args.get("tile")
    if raw_tile is None:
        tile = 512
    else:
        if isinstance(raw_tile, bool) or not isinstance(raw_tile, int):
            raise ValueError("View tile must be an integer 256–1024 pixels")
        tile = raw_tile
    if tile < 256 or tile > 1024:
        raise ValueError("View tile must be 256–1024 pixels")

    parts, controls = extract_parts(workdir)
    overall_min = np.min(np.vstack([p["min"] for p in parts]), axis=0)
    overall_max = np.max(np.vstack([p["max"] for p in parts]), axis=0)
    geometry_audit = compute_geometry_audit(parts, overall_min, overall_max)

    warnings: list[str] = []
    frame_min, frame_max = overall_min.copy(), overall_max.copy()
    focus = annotations.get("focus_geoms")
    if isinstance(focus, list) and focus:
        wanted = {str(item).strip().lower() for item in focus if str(item).strip()}
        matched = [p for p in parts if p["name"].lower() in wanted]
        if matched:
            frame_min = np.min(np.vstack([p["min"] for p in matched]), axis=0)
            frame_max = np.max(np.vstack([p["max"] for p in matched]), axis=0)
        elif wanted:
            warnings.append(f"focus_geoms matched no geometry ({', '.join(map(str, focus))}); framed full model instead.")

    center = 0.5 * (frame_min + frame_max)
    extent = frame_max - frame_min
    radius = 0.5 * float(np.linalg.norm(extent))
    if not math.isfinite(radius) or radius <= 0.0:
        raise ValueError("No finite geometry to render")

    half = radius * 1.22
    raw = 2.0 * half / 8.0
    magnitude = 10.0 ** math.floor(math.log10(raw))
    spacing = next((v for v in (1.0, 2.0, 5.0, 10.0) if v * magnitude >= raw), 10.0) * magnitude

    views = [_ALL_VIEWS[_SILHOUETTE_INDEX[silhouette]]] if silhouette else list(_ALL_VIEWS)
    out_size = tile if silhouette else tile * 2
    bg_rgba = (255, 255, 255, 255) if silhouette else (245, 247, 250, 255)
    canvas = Image.new("RGBA", (out_size, out_size), bg_rgba)

    font_title = load_font("DejaVuSans.ttf", 14)
    font_small = load_font("DejaVuSans.ttf", 12)
    font_mono = load_font("DejaVuSansMono.ttf", 11)

    part_names = [p["name"] for p in parts]
    provenance = {
        "model_label": str(args.get("model_name") or "").strip(),
        "snapshot_ref": str(args.get("snapshot_ref") or "").strip(),
        "snapshot_sha256": snapshot_sha,
    }

    for idx, view in enumerate(views):
        tx = (idx % 2) * tile
        ty = (idx // 2) * tile
        x_axis, y_axis, z_axis = camera_basis(view["dir"], view["up"])
        tile_img = rasterize_tile(parts, center, half, x_axis, y_axis, z_axis, tile, bool(silhouette))
        canvas.paste(tile_img, (tx, ty))
        if not silhouette:
            draw_overlays(
                canvas,
                idx,
                view,
                tx,
                ty,
                tile,
                center,
                half,
                x_axis,
                y_axis,
                z_axis,
                spacing,
                length_unit,
                annotations,
                part_names,
                controls,
                provenance,
                font_title,
                font_small,
                font_mono,
            )

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="PNG", compress_level=4)
    png_bytes = buf.getvalue()

    receipt: dict[str, Any] = {
        "snapshot_sha256": snapshot_sha,
        "width": out_size,
        "height": out_size,
        "bounds": {
            "min": [float(overall_min[0]), float(overall_min[1]), float(overall_min[2])],
            "max": [float(overall_max[0]), float(overall_max[1]), float(overall_max[2])],
        },
        "grid_spacing": float(spacing),
        "length_unit": length_unit,
        "warnings": warnings,
        "geometry_audit": geometry_audit,
        "image": encode_product("engineering-views.png", png_bytes),
    }
    if silhouette:
        receipt["view_type"] = silhouette
    return receipt
