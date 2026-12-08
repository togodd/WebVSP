"""Vectorized NumPy barycentric Z-buffer rasterizer & Pillow 2D engineering overlays.

Zero OpenVSP dependency so rasterization, clipping, projection, and annotations can be
tested and reused independently of the native OpenVSP runtime.
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

PALETTE_HEX = (
    "#527f9c",
    "#ad684d",
    "#62865a",
    "#8669a6",
    "#aa872f",
    "#487f80",
    "#b55d78",
    "#5c6f82",
    "#3d8b6e",
    "#8c6d46",
)

_LIGHT_DIR = np.array([2.0, -3.0, 5.0], dtype=np.float64)
_LIGHT_DIR /= np.linalg.norm(_LIGHT_DIR)
_SKY_RGB = np.array([1.0, 1.0, 1.0], dtype=np.float64)
_GROUND_RGB = np.array([0x64 / 255.0, 0x74 / 255.0, 0x8B / 255.0], dtype=np.float64)


def _is_finite(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def hex_to_rgb01(hx: str) -> np.ndarray:
    h = hx.lstrip("#")
    return np.array([int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)], dtype=np.float64) / 255.0


def hex_to_rgba(hx: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hx.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def load_font(filename: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: list[Path] = []
    spec = importlib.util.find_spec("matplotlib")
    if spec is not None and spec.origin:
        candidates.append(Path(spec.origin).parent / "mpl-data" / "fonts" / "ttf" / filename)
    candidates.extend([
        Path("/usr/share/fonts/truetype/dejavu") / filename,
        Path("/usr/share/fonts/dejavu") / filename,
    ])
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def camera_basis(
    view_dir: tuple[float, float, float], up_vec: tuple[float, float, float]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Right-handed camera basis matching Three.js OrthographicCamera.lookAt."""
    z_axis = np.asarray(view_dir, dtype=np.float64)
    z_axis /= np.linalg.norm(z_axis)
    up = np.asarray(up_vec, dtype=np.float64)
    x_axis = np.cross(up, z_axis)
    x_axis /= np.linalg.norm(x_axis)
    y_axis = np.cross(z_axis, x_axis)
    return x_axis, y_axis, z_axis


def _rasterize_vectorized_bucket(
    indices: np.ndarray,
    grid_size: int,
    x0: np.ndarray,
    y0: np.ndarray,
    z0: np.ndarray,
    x1: np.ndarray,
    y1: np.ndarray,
    z1: np.ndarray,
    x2: np.ndarray,
    y2: np.ndarray,
    z2: np.ndarray,
    ix0: np.ndarray,
    ix1: np.ndarray,
    iy0: np.ndarray,
    iy1: np.ndarray,
    inv_a: np.ndarray,
    colors: np.ndarray,
    z_buf: np.ndarray,
    color_buf: np.ndarray,
    *,
    chunk: int = 4096,
    eps: float = -1e-6,
) -> None:
    """Exact vectorized barycentric Z-buffer over a fixed (grid_size x grid_size) bbox bucket."""
    ox = np.arange(grid_size, dtype=np.int32)[None, None, :]  # (1, 1, G)
    oy = np.arange(grid_size, dtype=np.int32)[None, :, None]  # (1, G, 1)
    for start in range(0, indices.size, chunk):
        mi = indices[start : start + chunk]
        xs_i = ix0[mi][:, None, None] + ox  # (M, 1, G)
        ys_i = iy0[mi][:, None, None] + oy  # (M, G, 1)
        in_box = (xs_i <= ix1[mi][:, None, None]) & (ys_i <= iy1[mi][:, None, None])
        xs = xs_i.astype(np.float64) + 0.5
        ys = ys_i.astype(np.float64) + 0.5

        ax0, ay0 = x0[mi][:, None, None], y0[mi][:, None, None]
        ax1, ay1 = x1[mi][:, None, None], y1[mi][:, None, None]
        ax2, ay2 = x2[mi][:, None, None], y2[mi][:, None, None]
        ia = inv_a[mi][:, None, None]

        w0 = ((ax2 - ax1) * (ys - ay1) - (ay2 - ay1) * (xs - ax1)) * ia
        w1 = ((ax0 - ax2) * (ys - ay2) - (ay0 - ay2) * (xs - ax2)) * ia
        w2 = 1.0 - w0 - w1
        inside = in_box & (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
        if not np.any(inside):
            continue
        m_idx, r_idx, c_idx = np.nonzero(inside)
        px_hit = ix0[mi[m_idx]] + c_idx
        py_hit = iy0[mi[m_idx]] + r_idx
        z_hit = (
            w0[m_idx, r_idx, c_idx] * z0[mi[m_idx]]
            + w1[m_idx, r_idx, c_idx] * z1[mi[m_idx]]
            + w2[m_idx, r_idx, c_idx] * z2[mi[m_idx]]
        ).astype(np.float32)
        np.maximum.at(z_buf, (py_hit, px_hit), z_hit)
        won = z_hit >= z_buf[py_hit, px_hit]
        if np.any(won):
            color_buf[py_hit[won], px_hit[won]] = colors[mi[m_idx[won]]]


def rasterize_tile(
    parts: list[dict[str, Any]],
    center: np.ndarray,
    half: float,
    x_axis: np.ndarray,
    y_axis: np.ndarray,
    z_axis: np.ndarray,
    tile: int,
    silhouette: bool,
) -> Image.Image:
    """Exact vectorized NumPy per-pixel barycentric Z-buffer with two-sided lighting."""
    bg_rgb = (255, 255, 255) if silhouette else (245, 247, 250)
    color_buf = np.empty((tile, tile, 3), dtype=np.uint8)
    color_buf[:, :] = bg_rgb
    z_buf = np.full((tile, tile), -np.inf, dtype=np.float32)

    rot = np.vstack([x_axis, y_axis, z_axis])  # (3, 3)
    inv_half = 1.0 / half
    half_tile = 0.5 * tile

    sx0_all: list[np.ndarray] = []
    sy0_all: list[np.ndarray] = []
    sz0_all: list[np.ndarray] = []
    sx1_all: list[np.ndarray] = []
    sy1_all: list[np.ndarray] = []
    sz1_all: list[np.ndarray] = []
    sx2_all: list[np.ndarray] = []
    sy2_all: list[np.ndarray] = []
    sz2_all: list[np.ndarray] = []
    rgb_all: list[np.ndarray] = []

    for part_idx, part in enumerate(parts):
        verts = part["verts"]
        tris = part["tris"]
        rel = verts - center
        cam = rel @ rot.T

        px = (cam[:, 0] * inv_half + 1.0) * half_tile
        py = (1.0 - cam[:, 1] * inv_half) * half_tile
        pz = cam[:, 2].astype(np.float32)

        t0 = tris[:, 0]
        t1 = tris[:, 1]
        t2 = tris[:, 2]

        x0, y0, z0 = px[t0], py[t0], pz[t0]
        x1, y1, z1 = px[t1], py[t1], pz[t1]
        x2, y2, z2 = px[t2], py[t2], pz[t2]

        area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        bmin_x = np.minimum(np.minimum(x0, x1), x2)
        bmax_x = np.maximum(np.maximum(x0, x1), x2)
        bmin_y = np.minimum(np.minimum(y0, y1), y2)
        bmax_y = np.maximum(np.maximum(y0, y1), y2)
        keep = (
            (np.abs(area2) > 1e-4)
            & (bmax_x >= 0.0)
            & (bmin_x < tile)
            & (bmax_y >= 0.0)
            & (bmin_y < tile)
        )
        if not np.any(keep):
            continue

        k_idx = np.nonzero(keep)[0]
        if silhouette:
            tri_rgb = np.zeros((k_idx.size, 3), dtype=np.uint8)
        else:
            v0 = verts[t0[k_idx]]
            v1 = verts[t1[k_idx]]
            v2 = verts[t2[k_idx]]
            normals = np.cross(v1 - v0, v2 - v0)
            n_len = np.linalg.norm(normals, axis=1, keepdims=True)
            normals = np.divide(normals, np.maximum(n_len, 1e-12))
            facing = (normals @ z_axis) < 0.0
            normals[facing] *= -1.0
            hemi_t = np.clip(0.5 + 0.5 * normals[:, 2], 0.0, 1.0)[:, None]
            hemi = _GROUND_RGB * (1.0 - hemi_t) + _SKY_RGB * hemi_t
            ndotl = np.maximum(0.0, normals @ _LIGHT_DIR)[:, None]
            shade = np.clip(0.76 * hemi + 0.42 * ndotl, 0.0, 1.08)
            base_rgb = hex_to_rgb01(PALETTE_HEX[part_idx % len(PALETTE_HEX)])
            lit = np.clip(base_rgb * shade, 0.0, 1.0)
            tri_rgb = np.clip(np.round(lit * 255.0), 0, 255).astype(np.uint8)

        sx0_all.append(x0[k_idx])
        sy0_all.append(y0[k_idx])
        sz0_all.append(z0[k_idx])
        sx1_all.append(x1[k_idx])
        sy1_all.append(y1[k_idx])
        sz1_all.append(z1[k_idx])
        sx2_all.append(x2[k_idx])
        sy2_all.append(y2[k_idx])
        sz2_all.append(z2[k_idx])
        rgb_all.append(tri_rgb)

    if not sx0_all:
        return Image.fromarray(color_buf, mode="RGB").convert("RGBA")

    x0 = np.concatenate(sx0_all)
    y0 = np.concatenate(sy0_all)
    z0 = np.concatenate(sz0_all)
    x1 = np.concatenate(sx1_all)
    y1 = np.concatenate(sy1_all)
    z1 = np.concatenate(sz1_all)
    x2 = np.concatenate(sx2_all)
    y2 = np.concatenate(sy2_all)
    z2 = np.concatenate(sz2_all)
    colors = np.concatenate(rgb_all, axis=0)

    area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
    flip = area2 < 0.0
    if np.any(flip):
        x1_f, x2_f = x1[flip].copy(), x2[flip].copy()
        y1_f, y2_f = y1[flip].copy(), y2[flip].copy()
        z1_f, z2_f = z1[flip].copy(), z2[flip].copy()
        x1[flip], x2[flip] = x2_f, x1_f
        y1[flip], y2[flip] = y2_f, y1_f
        z1[flip], z2[flip] = z2_f, z1_f
        area2[flip] = -area2[flip]

    # Clip in float64 BEFORE casting to int32 so extreme focus_geoms zoom never overflows int32.
    ix0 = np.clip(np.floor(np.minimum(np.minimum(x0, x1), x2)), 0.0, float(tile - 1)).astype(np.int32)
    ix1 = np.clip(np.ceil(np.maximum(np.maximum(x0, x1), x2)) - 1.0, 0.0, float(tile - 1)).astype(np.int32)
    iy0 = np.clip(np.floor(np.minimum(np.minimum(y0, y1), y2)), 0.0, float(tile - 1)).astype(np.int32)
    iy1 = np.clip(np.ceil(np.maximum(np.maximum(y0, y1), y2)) - 1.0, 0.0, float(tile - 1)).astype(np.int32)

    valid_box = (ix1 >= ix0) & (iy1 >= iy0)
    bw = ix1 - ix0
    bh = iy1 - iy0
    inv_a = 1.0 / area2
    eps = -1e-6

    # Bucket 1: small triangles (<= 2x2 px) — exact vectorized 2x2 barycentric Z-buffer (zero pinholes)
    small_mask = valid_box & (bw <= 1) & (bh <= 1)
    if np.any(small_mask):
        _rasterize_vectorized_bucket(
            np.nonzero(small_mask)[0], 2,
            x0, y0, z0, x1, y1, z1, x2, y2, z2,
            ix0, ix1, iy0, iy1, inv_a, colors, z_buf, color_buf,
            chunk=16384, eps=eps,
        )

    # Bucket 2: medium triangles (<= 7x7 px) — exact vectorized 7x7 barycentric Z-buffer
    med_mask = valid_box & ~small_mask & (bw <= 6) & (bh <= 6)
    if np.any(med_mask):
        _rasterize_vectorized_bucket(
            np.nonzero(med_mask)[0], 7,
            x0, y0, z0, x1, y1, z1, x2, y2, z2,
            ix0, ix1, iy0, iy1, inv_a, colors, z_buf, color_buf,
            chunk=4096, eps=eps,
        )

    # Bucket 3: large triangles (> 7x7 px) — tight per-triangle NumPy slice
    big_indices = np.nonzero(valid_box & ~small_mask & ~med_mask)[0]
    if big_indices.size > 0:
        px_centers = np.arange(tile, dtype=np.float64) + 0.5
        py_centers = np.arange(tile, dtype=np.float64) + 0.5

        for i in big_indices.tolist():
            ax0, ay0, az0 = float(x0[i]), float(y0[i]), float(z0[i])
            ax1, ay1, az1 = float(x1[i]), float(y1[i]), float(z1[i])
            ax2, ay2, az2 = float(x2[i]), float(y2[i]), float(z2[i])
            bx0, bx1 = int(ix0[i]), int(ix1[i]) + 1
            by0, by1 = int(iy0[i]), int(iy1[i]) + 1
            ia = float(inv_a[i])

            xs = px_centers[bx0:bx1][None, :]
            ys = py_centers[by0:by1][:, None]

            w0 = ((ax2 - ax1) * (ys - ay1) - (ay2 - ay1) * (xs - ax1)) * ia
            w1 = ((ax0 - ax2) * (ys - ay2) - (ay0 - ay2) * (xs - ax2)) * ia
            w2 = 1.0 - w0 - w1

            inside = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
            if not np.any(inside):
                continue

            z_interp = (w0 * az0 + w1 * az1 + w2 * az2).astype(np.float32)
            z_slice = z_buf[by0:by1, bx0:bx1]
            hit = inside & (z_interp > z_slice)
            if np.any(hit):
                z_slice[hit] = z_interp[hit]
                color_buf[by0:by1, bx0:bx1][hit] = colors[i]

    return Image.fromarray(color_buf, mode="RGB").convert("RGBA")


def clip_segment_2d(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    lo: float,
    hi: float,
) -> tuple[float, float, float, float] | None:
    """Liang-Barsky clip to [lo, hi] x [lo, hi] so Pillow draw.line never steps over huge offscreen lengths."""
    if not (math.isfinite(x0) and math.isfinite(y0) and math.isfinite(x1) and math.isfinite(y1)):
        return None
    dx = x1 - x0
    dy = y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - lo), (dx, hi - x0), (-dy, y0 - lo), (dy, hi - y0)):
        if p == 0.0:
            if q < 0.0:
                return None
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    return (x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy)


def _draw_clipped_line(
    draw: ImageDraw.ImageDraw,
    p0: tuple[float, float],
    p1: tuple[float, float],
    tile: int,
    fill: tuple[int, int, int, int],
    width: int = 1,
) -> None:
    clipped = clip_segment_2d(p0[0], p0[1], p1[0], p1[1], -16.0, float(tile + 16))
    if clipped is not None:
        draw.line([(clipped[0], clipped[1]), (clipped[2], clipped[3])], fill=fill, width=width)


def project_point(
    pt: np.ndarray,
    center: np.ndarray,
    half: float,
    x_axis: np.ndarray,
    y_axis: np.ndarray,
    tile: int,
    ox: int,
    oy: int,
) -> tuple[float, float]:
    rel = pt - center
    nx = float(np.dot(rel, x_axis)) / half
    ny = float(np.dot(rel, y_axis)) / half
    return ox + (nx + 1.0) * tile * 0.5, oy + (1.0 - ny) * tile * 0.5


def format_spacing(val: float) -> str:
    if val <= 0:
        return "0"
    exp = math.floor(math.log10(abs(val)))
    dec = max(0, 2 - exp)
    return f"{val:.{dec}f}" if -4 <= exp <= 5 else f"{val:.2e}"


def draw_overlays(
    canvas: Image.Image,
    index: int,
    view: dict[str, Any],
    x: int,
    y: int,
    tile: int,
    center: np.ndarray,
    half: float,
    x_axis: np.ndarray,
    y_axis: np.ndarray,
    z_axis: np.ndarray,
    spacing: float,
    length_unit: str,
    annotations: dict[str, Any],
    part_names: list[str],
    controls: list[tuple[np.ndarray, np.ndarray]],
    provenance: dict[str, str],
    font_title: Any,
    font_small: Any,
    font_mono: Any,
) -> None:
    """Composite grid, control outlines, annotations, axes triad, legend, and provenance stamp onto a tile."""
    overlay = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    # 1. Grid lines matching renderEngineeringViews.ts
    grid_px = spacing / (2.0 * half) * tile
    if grid_px >= 4.0:
        grid_color = (90, 110, 130, 46)
        offset = (tile * 0.5) % grid_px
        while offset < tile:
            pos = int(round(offset))
            draw.line([(pos, 0), (pos, tile)], fill=grid_color, width=1)
            draw.line([(0, pos), (tile, pos)], fill=grid_color, width=1)
            offset += grid_px

    # 2. Control surface outlines (#e87916)
    ctrl_color = hex_to_rgba("#e87916", 240)
    for p0, p1 in controls:
        sx0, sy0 = project_point(p0, center, half, x_axis, y_axis, tile, 0, 0)
        sx1, sy1 = project_point(p1, center, half, x_axis, y_axis, tile, 0, 0)
        _draw_clipped_line(draw, (sx0, sy0), (sx1, sy1), tile, fill=ctrl_color, width=1)

    # 3. Title & grid scale
    ink = hex_to_rgba("#162333")
    draw.text((16, 10), view["name"], fill=ink, font=font_title)
    draw.text((16, tile - 28), f"grid {format_spacing(spacing)} {length_unit}", fill=ink, font=font_small)

    # 4. CG & Neutral Point annotations
    ann_row = 0
    for label, key, color_hex in (("CG", "cg", "#ca3c28"), ("NP", "neutral_point", "#7c3aed")):
        pt = annotations.get(key)
        if pt is None:
            continue
        if not isinstance(pt, (list, tuple)) or len(pt) != 3 or not all(_is_finite(v) for v in pt):
            raise ValueError("View annotation must have three finite native coordinates")
        px, py = project_point(np.asarray(pt, dtype=np.float64), center, half, x_axis, y_axis, tile, 0, 0)
        col = hex_to_rgba(color_hex)
        if -16.0 <= px <= tile + 16.0 and -16.0 <= py <= tile + 16.0:
            draw.ellipse([(px - 5, py - 5), (px + 5, py + 5)], fill=col)
        lx = tile - 108
        ly = 48 + ann_row * 22
        ann_row += 1
        _draw_clipped_line(draw, (px, py), (lx - 6, ly - 4), tile, fill=col, width=1)
        draw.rectangle([(lx - 4, ly - 14), (lx + 104, ly + 6)], fill=(245, 247, 250, 235))
        draw.text((lx, ly - 11), f"{label} (provided)", fill=col, font=font_small)

    # 5. Projected +X/+Y/+Z axes triad
    ax_ox, ax_oy = tile - 70, tile - 65
    for label, vec, color_hex in (
        ("+X", (1.0, 0.0, 0.0), "#b93a36"),
        ("+Y", (0.0, 1.0, 0.0), "#39713c"),
        ("+Z", (0.0, 0.0, 1.0), "#295ea4"),
    ):
        v = np.asarray(vec, dtype=np.float64)
        dx = float(np.dot(v, x_axis)) * 32.0
        dy = -float(np.dot(v, y_axis)) * 32.0
        dz = float(np.dot(v, z_axis))
        col = hex_to_rgba(color_hex)
        if math.hypot(dx, dy) < 2.0:
            draw.ellipse([(ax_ox - 4, ax_oy - 4), (ax_ox + 4, ax_oy + 4)], outline=col, width=1)
            sym = "⊗" if dz < 0 else "⊙"
            draw.text((ax_ox + 8, ax_oy + 4), f"{label} {sym}", fill=col, font=font_small)
        else:
            ang = math.atan2(dy, dx)
            ex, ey = ax_ox + dx, ax_oy + dy
            draw.line([(ax_ox, ax_oy), (ex, ey)], fill=col, width=1)
            draw.line(
                [(ex - 7.0 * math.cos(ang - 0.5), ey - 7.0 * math.sin(ang - 0.5)), (ex, ey)],
                fill=col,
                width=1,
            )
            draw.line(
                [(ex - 7.0 * math.cos(ang + 0.5), ey - 7.0 * math.sin(ang + 0.5)), (ex, ey)],
                fill=col,
                width=1,
            )
            draw.text((ex + 4, ey - 13), label, fill=col, font=font_small)

    # 6. Part legend (top-left, max 12 parts)
    for part_i, raw_name in enumerate(part_names[:12]):
        swatch = hex_to_rgba(PALETTE_HEX[part_i % len(PALETTE_HEX)])
        sy = 44 + part_i * 16
        draw.rectangle([(16, sy), (26, sy + 10)], fill=swatch)
        disp = f"{raw_name[:21]}…" if len(raw_name) > 22 else raw_name
        draw.text((32, sy - 2), disp, fill=ink, font=font_small)

    # 7. Non-overlapping provenance stamp on SIDE · X/Z (index == 1) top-right
    if index == 1 and any(provenance.values()):
        tag_parts: list[str] = []
        if provenance.get("model_label"):
            tag_parts.append(provenance["model_label"][:18])
        if provenance.get("snapshot_ref"):
            tag_parts.append(f"ref:{provenance['snapshot_ref'][:8]}")
        if provenance.get("snapshot_sha256"):
            tag_parts.append(f"sha:{provenance['snapshot_sha256'][:8]}")
        stamp = " · ".join(tag_parts)
        max_stamp_w = max(80, tile - 124)
        bbox = draw.textbbox((0, 0), stamp, font=font_mono)
        while len(stamp) > 8 and (bbox[2] - bbox[0]) > max_stamp_w:
            stamp = f"{stamp[:-2]}…"
            bbox = draw.textbbox((0, 0), stamp, font=font_mono)
        tw = min(bbox[2] - bbox[0], max_stamp_w)
        draw.rectangle([(tile - tw - 18, 8), (tile - 6, 26)], fill=(245, 247, 250, 224))
        draw.text((tile - tw - 12, 11), stamp, fill=hex_to_rgba("#334155"), font=font_mono)

    tile_crop = canvas.crop((x, y, x + tile, y + tile))
    composited = Image.alpha_composite(tile_crop, overlay)
    canvas.paste(composited, (x, y))

    border_draw = ImageDraw.Draw(canvas)
    border_draw.rectangle([(x, y), (x + tile - 1, y + tile - 1)], outline=hex_to_rgba("#cbd5e1"), width=1)
