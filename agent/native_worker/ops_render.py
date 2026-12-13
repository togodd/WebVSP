"""Headless native orthographic, detail 3/4, X-Ray, wireframe, & section-sheet renderer for OpenVSP 3.55.0.

Provides contract-identical parity with ``web/frontend/src/viewport/renderEngineeringViews.ts``
without requiring a browser tab or WebGL GPU by coordinating:
- ``render_extract``: OpenVSP mesh, feature/XSec lines, set membership, polarity & SS_CONTROL extraction.
- ``render_audit``: scale-aware geometry, seam, mesh-quality, & pure-mesh section-slice audits.
- ``render_raster``: vectorized NumPy barycentric Z-buffer, WBOIT X-Ray, depth-tested lines & Pillow overlays.
"""
from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from native_worker.common import encode_product
from native_worker.render_audit import (
    compute_geometry_audit,
    compute_mesh_quality,
    compute_seam_audit,
    compute_section_slices,
    sample_top_surface,
)
from native_worker.render_extract import extract_parts
from native_worker.render_raster import (
    camera_basis,
    camera_from_angles,
    draw_overlays,
    hex_to_rgba,
    load_font,
    rasterize_tile,
    render_section_sheet,
)

_ORTHO_VIEWS = (
    {"view_type": "top_ortho", "name": "TOP · X/Y · nose −X up", "dir": (0.0, 0.0, 1.0), "up": (-1.0, 0.0, 0.0), "roll": 0.0},
    {"view_type": "side_ortho", "name": "SIDE · X/Z", "dir": (0.0, -1.0, 0.0), "up": (0.0, 0.0, 1.0), "roll": 0.0},
    {"view_type": "front_ortho", "name": "FRONT · Y/Z", "dir": (-1.0, 0.0, 0.0), "up": (0.0, 0.0, 1.0), "roll": 0.0},
    {"view_type": "isometric", "name": "ISOMETRIC", "dir": (1.0, -1.0, 1.0), "up": (0.0, 0.0, 1.0), "roll": 0.0},
)

_DETAIL_VIEWS = (
    {
        "view_type": "front_34",
        "name": "FRONT 3/4 · az −35° el 18°",
        "dir": camera_from_angles(-35.0, 18.0)[0],
        "up": camera_from_angles(-35.0, 18.0)[1],
        "roll": 0.0,
    },
    {
        "view_type": "rear_34",
        "name": "REAR 3/4 · az 145° el 20°",
        "dir": camera_from_angles(145.0, 20.0)[0],
        "up": camera_from_angles(145.0, 20.0)[1],
        "roll": 0.0,
    },
    {
        "view_type": "belly_34",
        "name": "BELLY 3/4 · az −40° el −25°",
        "dir": camera_from_angles(-40.0, -25.0)[0],
        "up": camera_from_angles(-40.0, -25.0)[1],
        "roll": 0.0,
    },
    {
        "view_type": "front_ortho",
        "name": "FRONT · Y/Z",
        "dir": (-1.0, 0.0, 0.0),
        "up": (0.0, 0.0, 1.0),
        "roll": 0.0,
    },
)

_SILHOUETTE_INDEX = {
    "top_ortho": 0,
    "side_ortho": 1,
    "front_ortho": 2,
}

_VALID_PRESETS = {"ortho_4view", "detail_4view", "section_sheet", "blueprint_overlay"}
_VALID_STYLES = {"shaded", "shaded_wireframe", "xray", "silhouette"}
_VALID_AREA_REFS = {"none", "sears_haack"}
_VALID_AUDIT_LEVELS = {"fast", "detailed"}


def _match_part_selector(part: dict[str, Any], wanted: set[str]) -> bool:
    if part["name"].lower() in wanted:
        return True
    return any(str(s).strip().lower() in wanted for s in (part.get("sets") or ()))


def _resolve_views(
    silhouette: str | None,
    camera: dict[str, Any] | None,
    view_preset: str,
) -> tuple[list[dict[str, Any]], bool]:
    if silhouette is not None:
        return [_ORTHO_VIEWS[_SILHOUETTE_INDEX[silhouette]]], True
    if camera is not None:
        az = float(camera["azimuth_deg"])
        el = float(camera["elevation_deg"])
        roll = float(camera.get("roll_deg", 0.0))
        if not (math.isfinite(az) and math.isfinite(el) and math.isfinite(roll)):
            raise ValueError("Custom camera angles must be finite numbers")
        vdir, vup, vroll = camera_from_angles(az, el, roll)
        return [{
            "view_type": "custom_camera",
            "name": f"CAMERA · az {az:.0f}° el {el:.0f}°",
            "dir": vdir,
            "up": vup,
            "roll": vroll,
        }], True
    if view_preset == "detail_4view":
        return list(_DETAIL_VIEWS), False
    if view_preset == "section_sheet":
        return [], True
    return list(_ORTHO_VIEWS), False


def run_render_views(snapshot_sha: str, args: dict[str, Any], workdir: Path) -> dict[str, Any]:
    """Render engineering views (4-view, detail 3/4, custom camera, X-Ray, wireframe, or section sheet)."""
    annotations = dict(args.get("annotations") or {})
    length_unit = str(annotations.get("length_unit") or "m")
    if length_unit not in {"m", "ft", "native"}:
        raise ValueError(f"Unsupported length_unit: {length_unit}")
    silhouette = annotations.get("silhouette_view")
    if silhouette is not None and silhouette not in _SILHOUETTE_INDEX:
        raise ValueError(f"Unsupported silhouette_view: {silhouette}")

    view_preset = str(annotations.get("view_preset") or "ortho_4view")
    if view_preset not in _VALID_PRESETS:
        raise ValueError(f"Unsupported view_preset: {view_preset}")

    camera = annotations.get("camera")
    if camera is not None and not isinstance(camera, dict):
        raise ValueError("camera annotation must be an object with azimuth_deg and elevation_deg")

    style = str(annotations.get("style") or ("silhouette" if silhouette else "shaded"))
    if style not in _VALID_STYLES:
        raise ValueError(f"Unsupported render style: {style}")
    if silhouette is not None:
        style = "silhouette"

    area_ruling_ref = str(annotations.get("area_ruling_ref") or "none")
    if area_ruling_ref not in _VALID_AREA_REFS:
        raise ValueError(f"Unsupported area_ruling_ref: {area_ruling_ref}")

    audit_level = str(annotations.get("audit_level") or "fast")
    if audit_level not in _VALID_AUDIT_LEVELS:
        raise ValueError(f"Unsupported audit_level: {audit_level}")

    show_feature_lines = (
        bool(annotations["show_feature_lines"])
        if annotations.get("show_feature_lines") is not None
        else (style != "silhouette")
    )
    show_xsecs = (
        bool(annotations["show_xsecs"])
        if annotations.get("show_xsecs") is not None
        else (style == "shaded_wireframe")
    )
    alpha_bg = bool(args.get("alpha_bg", False))

    views, is_single_view = _resolve_views(silhouette, camera, view_preset)
    warnings: list[str] = []

    raw_tile = args.get("tile") if args.get("tile") is not None else annotations.get("tile")
    if raw_tile is None:
        tile = 768 if view_preset == "section_sheet" else 512
    else:
        if isinstance(raw_tile, bool) or not isinstance(raw_tile, int):
            raise ValueError("View tile must be an integer 256–1024 pixels")
        tile = raw_tile
    if tile < 256 or tile > 1024:
        raise ValueError("View tile must be 256–1024 pixels")
    if not is_single_view and tile > 768:
        warnings.append(f"Clamped 2x2 grid tile from {tile} to 768 px to stay within 1536x1536 budget.")
        tile = 768

    need_lines = (view_preset != "section_sheet") and (style != "silhouette")
    raw_exclude = annotations.get("exclude_geoms")
    exclude_list = raw_exclude if isinstance(raw_exclude, list) and raw_exclude else None
    parts, controls = extract_parts(
        workdir,
        extract_features=need_lines and show_feature_lines,
        extract_xsecs=need_lines and show_xsecs,
        exclude_geoms=exclude_list,
        warnings_out=warnings,
    )

    overall_min = np.min(np.vstack([p["min"] for p in parts]), axis=0)
    overall_max = np.max(np.vstack([p["max"] for p in parts]), axis=0)
    geometry_audit = compute_geometry_audit(parts, overall_min, overall_max)
    if not is_single_view and view_preset == 'ortho_4view':
        top = sample_top_surface(parts, overall_min, overall_max)
        if top is not None:
            geometry_audit['top_surface'] = top

    seam_audit: dict[str, Any] | None = None
    mesh_quality: dict[str, Any] | None = None
    slice_audit: dict[str, Any] | None = None
    slice_plot_data: dict[str, Any] | None = None

    if audit_level == "detailed" or view_preset == "section_sheet":
        slice_audit, slice_plot_data = compute_section_slices(
            parts, n_stations=32, grid_res=512, area_ruling_ref=area_ruling_ref,
        )
    if audit_level == "detailed":
        mesh_quality = compute_mesh_quality(parts)
    if audit_level == "detailed" or (1 < len(parts) <= 16):
        seam_audit = compute_seam_audit(parts, overall_min, overall_max)

    # Highlight set (matching part names OR Set names) for X-Ray opaque interior highlighting.
    highlight_indices: set[int] = set()
    highlight_names: set[str] = set()
    raw_hi = annotations.get("highlight_geoms")
    if isinstance(raw_hi, list) and raw_hi:
        hi_wanted = {str(item).strip().lower() for item in raw_hi if str(item).strip()}
        for idx, p in enumerate(parts):
            if _match_part_selector(p, hi_wanted):
                highlight_indices.add(idx)
                highlight_names.add(p["name"].lower())
        if not highlight_indices:
            warnings.append(f"highlight_geoms matched no active geometry ({', '.join(map(str, raw_hi))}).")

    # Framing bounds: explicit frame_bounds (P2-C blueprint_overlay exact or union) > focus_geoms > overall_bounds.
    frame_min, frame_max = overall_min.copy(), overall_max.copy()
    raw_fb = args.get("frame_bounds")
    used_fb = False
    if isinstance(raw_fb, dict) and isinstance(raw_fb.get("min"), list) and isinstance(raw_fb.get("max"), list):
        fb_mode = str(raw_fb.get("mode") or "exact").strip().lower()
        raw_lo = raw_fb["min"]
        raw_hi = raw_fb["max"]
        if len(raw_lo) == 3 and len(raw_hi) == 3:
            if fb_mode == "union":
                any_axis = False
                u_min = overall_min.copy()
                u_max = overall_max.copy()
                for ax in range(3):
                    lo_v, hi_v = raw_lo[ax], raw_hi[ax]
                    if lo_v is None or hi_v is None:
                        continue
                    try:
                        lo_f, hi_f = float(lo_v), float(hi_v)
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(lo_f) and math.isfinite(hi_f) and lo_f <= hi_f:
                        u_min[ax] = min(float(u_min[ax]), lo_f)
                        u_max[ax] = max(float(u_max[ax]), hi_f)
                        any_axis = True
                if any_axis and float(np.linalg.norm(u_max - u_min)) > 1e-9:
                    frame_min, frame_max = u_min, u_max
                    used_fb = True
            else:
                try:
                    fb_lo = np.asarray(raw_lo, dtype=np.float64)
                    fb_hi = np.asarray(raw_hi, dtype=np.float64)
                    if (
                        fb_lo.shape == (3,)
                        and fb_hi.shape == (3,)
                        and np.all(np.isfinite(fb_lo))
                        and np.all(np.isfinite(fb_hi))
                        and np.all(fb_lo <= fb_hi)
                        and float(np.linalg.norm(fb_hi - fb_lo)) > 1e-9
                    ):
                        frame_min, frame_max = fb_lo, fb_hi
                        used_fb = True
                except (TypeError, ValueError):
                    pass
    if not used_fb:
        focus = annotations.get("focus_geoms")
        if isinstance(focus, list) and focus:
            wanted = {str(item).strip().lower() for item in focus if str(item).strip()}
            matched = [p for p in parts if _match_part_selector(p, wanted)]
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

    font_title = load_font("DejaVuSans.ttf", 14)
    font_small = load_font("DejaVuSans.ttf", 12)
    font_mono = load_font("DejaVuSansMono.ttf", 11)
    provenance = {
        "model_label": str(args.get("model_name") or "").strip(),
        "snapshot_ref": str(args.get("snapshot_ref") or "").strip(),
        "snapshot_sha256": snapshot_sha,
    }
    view_frames: list[dict[str, Any]] = []

    if view_preset == "section_sheet":
        out_size = tile
        canvas = render_section_sheet(
            slice_plot_data or {}, length_unit, out_size, provenance, font_title, font_small, font_mono,
        )
    else:
        out_size = tile if is_single_view else tile * 2
        if alpha_bg:
            bg_rgba = (0, 0, 0, 0)
        elif style == "silhouette":
            bg_rgba = (255, 255, 255, 255)
        else:
            bg_rgba = (245, 247, 250, 255)
        canvas = Image.new("RGBA", (out_size, out_size), bg_rgba)
        part_names = [p["name"] for p in parts]

        # Assemble active depth-tested line layers (feature lines + optional XSec rings).
        line_layers: list[tuple[np.ndarray, tuple[int, int, int, int], bool]] = []
        if style != "silhouette":
            if show_xsecs:
                xs_chunks = [p["xsec_segments"] for p in parts if p.get("xsec_segments") is not None and p["xsec_segments"].shape[0] > 0]
                if xs_chunks:
                    xs_col = (51, 65, 85, 115) if style == "xray" else (51, 65, 85, 130)
                    line_layers.append((np.concatenate(xs_chunks, axis=0), xs_col, style != "xray"))
            if show_feature_lines:
                fl_chunks = [p["feature_segments"] for p in parts if p.get("feature_segments") is not None and p["feature_segments"].shape[0] > 0]
                if fl_chunks:
                    if style == "shaded_wireframe":
                        fl_col = hex_to_rgba("#0f172a", 230)
                    elif style == "xray":
                        fl_col = hex_to_rgba("#1e293b", 150)
                    else:
                        fl_col = hex_to_rgba("#1e293b", 135)
                    line_layers.append((np.concatenate(fl_chunks, axis=0), fl_col, style != "xray"))

        stamp_idx = 0 if is_single_view else 1
        for idx, view in enumerate(views):
            tx = (idx % 2) * tile
            ty = (idx // 2) * tile
            x_axis, y_axis, z_axis = camera_basis(view["dir"], view["up"], float(view.get("roll", 0.0)))
            tile_img = rasterize_tile(
                parts,
                center,
                half,
                x_axis,
                y_axis,
                z_axis,
                tile,
                bool(silhouette or style == "silhouette"),
                style=style,
                alpha_bg=alpha_bg,
                highlight_indices=highlight_indices,
                line_layers=line_layers,
            )
            canvas.paste(tile_img, (tx, ty))
            view_frames.append({
                "view_type": view["view_type"],
                "tx": int(tx),
                "ty": int(ty),
                "tile_px": int(tile),
                "center": [float(center[0]), float(center[1]), float(center[2])],
                "half": float(half),
                "x_axis": [float(x_axis[0]), float(x_axis[1]), float(x_axis[2])],
                "y_axis": [float(y_axis[0]), float(y_axis[1]), float(y_axis[2])],
            })
            if style != "silhouette" and not alpha_bg:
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
                    stamp_tile_index=stamp_idx,
                    highlight_names=highlight_names if style == "xray" else None,
                    highlight_indices=highlight_indices if style == "xray" else None,
                )

    buf = io.BytesIO()
    if alpha_bg:
        canvas.save(buf, format="PNG", compress_level=4)
    else:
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
        "view_frames": view_frames,
        "image": encode_product("engineering-views.png", png_bytes),
    }
    if silhouette:
        receipt["view_type"] = silhouette
    if seam_audit is not None:
        receipt["seam_audit"] = seam_audit
    if mesh_quality is not None:
        receipt["mesh_quality"] = mesh_quality
    if slice_audit is not None:
        receipt["slice_audit"] = slice_audit
    return receipt
