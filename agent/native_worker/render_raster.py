"""Vectorized NumPy barycentric Z-buffer / WBOIT X-Ray rasterizer & Pillow 2D overlays.

Zero OpenVSP dependency so rasterization, clipping, projection, X-Ray WBOIT,
depth-tested feature/XSec wireframes, section sheets, and annotations can be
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

HIGHLIGHT_HEX = (
    "#e11d48",
    "#ea580c",
    "#d97706",
    "#059669",
    "#2563eb",
    "#7c3aed",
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
    view_dir: tuple[float, float, float], up_vec: tuple[float, float, float], roll_deg: float = 0.0
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Right-handed camera basis matching Three.js OrthographicCamera.lookAt (+ optional roll)."""
    z_axis = np.asarray(view_dir, dtype=np.float64)
    z_norm = float(np.linalg.norm(z_axis))
    if z_norm <= 1e-12:
        raise ValueError("Camera direction vector must be nonzero")
    z_axis /= z_norm
    up = np.asarray(up_vec, dtype=np.float64)
    x_axis = np.cross(up, z_axis)
    x_norm = float(np.linalg.norm(x_axis))
    if x_norm <= 1e-9:
        # Gimbal fallback when view_dir is parallel to up_vec (e.g. +/-Z or +/-X).
        for fallback_up in (np.array([-1.0, 0.0, 0.0], dtype=np.float64), np.array([0.0, 1.0, 0.0], dtype=np.float64)):
            x_axis = np.cross(fallback_up, z_axis)
            x_norm = float(np.linalg.norm(x_axis))
            if x_norm > 1e-9:
                break
    x_axis /= x_norm
    y_axis = np.cross(z_axis, x_axis)
    if roll_deg:
        rad = math.radians(float(roll_deg))
        c, s = math.cos(rad), math.sin(rad)
        rx = c * x_axis + s * y_axis
        ry = -s * x_axis + c * y_axis
        x_axis, y_axis = rx, ry
    return x_axis, y_axis, z_axis


def camera_from_angles(
    azimuth_deg: float, elevation_deg: float, roll_deg: float = 0.0
) -> tuple[tuple[float, float, float], tuple[float, float, float], float]:
    """Convert aircraft spherical angles to (dir, up, roll_deg).

    az=0, el=0 -> front (-1, 0, 0); az=-90, el=0 -> port side (0, -1, 0);
    az=-35, el=18 -> front-port 3/4; az=145, el=20 -> rear-starboard 3/4;
    az=-40, el=-25 -> belly-front 3/4.
    """
    az = math.radians(float(azimuth_deg))
    el = math.radians(float(elevation_deg))
    ce = math.cos(el)
    view_dir = (-ce * math.cos(az), ce * math.sin(az), math.sin(el))
    up_vec = (-1.0, 0.0, 0.0) if abs(float(elevation_deg)) > 89.0 else (0.0, 0.0, 1.0)
    return view_dir, up_vec, float(roll_deg)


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
    alpha_buf: np.ndarray,
    *,
    chunk: int = 4096,
    eps: float = -1e-6,
) -> None:
    """Exact vectorized opaque barycentric Z-buffer over a fixed (grid_size x grid_size) bbox bucket."""
    ox = np.arange(grid_size, dtype=np.int32)[None, None, :]
    oy = np.arange(grid_size, dtype=np.int32)[None, :, None]
    for start in range(0, indices.size, chunk):
        mi = indices[start : start + chunk]
        xs_i = ix0[mi][:, None, None] + ox
        ys_i = iy0[mi][:, None, None] + oy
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
            py_w, px_w = py_hit[won], px_hit[won]
            color_buf[py_w, px_w] = colors[mi[m_idx[won]]]
            alpha_buf[py_w, px_w] = 255


def _rasterize_wboit_bucket(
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
    colors_f32: np.ndarray,
    opaque_z_buf: np.ndarray,
    accum_rgb: np.ndarray,
    accum_a: np.ndarray,
    reveal: np.ndarray,
    xray_z_buf: np.ndarray,
    *,
    alpha_val: float = 0.30,
    z_scale: float = 1.0,
    chunk: int = 4096,
    eps: float = -1e-6,
) -> None:
    """Vectorized Weighted Blended OIT bucket with strict z_hit > opaque_z_buf depth culling."""
    ox = np.arange(grid_size, dtype=np.int32)[None, None, :]
    oy = np.arange(grid_size, dtype=np.int32)[None, :, None]
    one_minus_a = np.float32(1.0 - alpha_val)
    for start in range(0, indices.size, chunk):
        mi = indices[start : start + chunk]
        xs_i = ix0[mi][:, None, None] + ox
        ys_i = iy0[mi][:, None, None] + oy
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
        # Depth-reject outer skin fragments behind opaque highlighted internals (matches WebGL depthTest:true).
        vis = z_hit > opaque_z_buf[py_hit, px_hit]
        if not np.any(vis):
            continue
        py_v = py_hit[vis]
        px_v = px_hit[vis]
        zv = z_hit[vis]
        np.maximum.at(xray_z_buf, (py_v, px_v), zv)
        # Mild front-biased WBOIT weight so near skin dominates far skin cleanly.
        z_norm = np.clip(0.5 + 0.5 * (zv / max(z_scale, 1e-6)), 0.0, 1.0)
        weight = (alpha_val * (0.25 + 1.5 * z_norm * z_norm)).astype(np.float32)
        rgb_v = colors_f32[mi[m_idx[vis]]]
        np.add.at(accum_rgb, (py_v, px_v), rgb_v * (weight * alpha_val)[:, None])
        np.add.at(accum_a, (py_v, px_v), weight * alpha_val)
        np.multiply.at(reveal, (py_v, px_v), one_minus_a)


def _prepare_projected_triangles(
    parts: list[dict[str, Any]],
    part_indices: list[int],
    center: np.ndarray,
    half: float,
    x_axis: np.ndarray,
    y_axis: np.ndarray,
    z_axis: np.ndarray,
    tile: int,
    *,
    silhouette: bool,
    palette: tuple[str, ...],
) -> tuple[np.ndarray, ...] | None:
    rot = np.vstack([x_axis, y_axis, z_axis])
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

    for color_slot, part_idx in enumerate(part_indices):
        part = parts[part_idx]
        verts = part["verts"]
        tris = part["tris"]
        rel = verts - center
        cam = rel @ rot.T

        px = (cam[:, 0] * inv_half + 1.0) * half_tile
        py = (1.0 - cam[:, 1] * inv_half) * half_tile
        pz = cam[:, 2].astype(np.float32)

        t0, t1, t2 = tris[:, 0], tris[:, 1], tris[:, 2]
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
            base_rgb = hex_to_rgb01(palette[(part_idx if palette is PALETTE_HEX else color_slot) % len(palette)])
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
        return None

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

    ix0 = np.clip(np.floor(np.minimum(np.minimum(x0, x1), x2)), 0.0, float(tile - 1)).astype(np.int32)
    ix1 = np.clip(np.ceil(np.maximum(np.maximum(x0, x1), x2)) - 1.0, 0.0, float(tile - 1)).astype(np.int32)
    iy0 = np.clip(np.floor(np.minimum(np.minimum(y0, y1), y2)), 0.0, float(tile - 1)).astype(np.int32)
    iy1 = np.clip(np.ceil(np.maximum(np.maximum(y0, y1), y2)) - 1.0, 0.0, float(tile - 1)).astype(np.int32)
    valid_box = (ix1 >= ix0) & (iy1 >= iy0)
    inv_a = 1.0 / area2
    return (x0, y0, z0, x1, y1, z1, x2, y2, z2, ix0, ix1, iy0, iy1, valid_box, inv_a, colors)


def _rasterize_opaque_pass(
    prepared: tuple[np.ndarray, ...],
    tile: int,
    z_buf: np.ndarray,
    color_buf: np.ndarray,
    alpha_buf: np.ndarray,
) -> None:
    x0, y0, z0, x1, y1, z1, x2, y2, z2, ix0, ix1, iy0, iy1, valid_box, inv_a, colors = prepared
    bw = ix1 - ix0
    bh = iy1 - iy0
    eps = -1e-6

    small_mask = valid_box & (bw <= 1) & (bh <= 1)
    if np.any(small_mask):
        _rasterize_vectorized_bucket(
            np.nonzero(small_mask)[0], 2,
            x0, y0, z0, x1, y1, z1, x2, y2, z2,
            ix0, ix1, iy0, iy1, inv_a, colors, z_buf, color_buf, alpha_buf,
            chunk=16384, eps=eps,
        )

    med_mask = valid_box & ~small_mask & (bw <= 6) & (bh <= 6)
    if np.any(med_mask):
        _rasterize_vectorized_bucket(
            np.nonzero(med_mask)[0], 7,
            x0, y0, z0, x1, y1, z1, x2, y2, z2,
            ix0, ix1, iy0, iy1, inv_a, colors, z_buf, color_buf, alpha_buf,
            chunk=4096, eps=eps,
        )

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
                alpha_buf[by0:by1, bx0:bx1][hit] = 255


def _rasterize_wboit_pass(
    prepared: tuple[np.ndarray, ...],
    tile: int,
    half: float,
    opaque_z_buf: np.ndarray,
    accum_rgb: np.ndarray,
    accum_a: np.ndarray,
    reveal: np.ndarray,
    xray_z_buf: np.ndarray,
    *,
    alpha_val: float = 0.30,
) -> None:
    x0, y0, z0, x1, y1, z1, x2, y2, z2, ix0, ix1, iy0, iy1, valid_box, inv_a, colors = prepared
    colors_f32 = colors.astype(np.float32)
    bw = ix1 - ix0
    bh = iy1 - iy0
    eps = -1e-6

    small_mask = valid_box & (bw <= 1) & (bh <= 1)
    if np.any(small_mask):
        _rasterize_wboit_bucket(
            np.nonzero(small_mask)[0], 2,
            x0, y0, z0, x1, y1, z1, x2, y2, z2,
            ix0, ix1, iy0, iy1, inv_a, colors_f32, opaque_z_buf,
            accum_rgb, accum_a, reveal, xray_z_buf,
            alpha_val=alpha_val, z_scale=half, chunk=16384, eps=eps,
        )

    med_mask = valid_box & ~small_mask & (bw <= 6) & (bh <= 6)
    if np.any(med_mask):
        _rasterize_wboit_bucket(
            np.nonzero(med_mask)[0], 7,
            x0, y0, z0, x1, y1, z1, x2, y2, z2,
            ix0, ix1, iy0, iy1, inv_a, colors_f32, opaque_z_buf,
            accum_rgb, accum_a, reveal, xray_z_buf,
            alpha_val=alpha_val, z_scale=half, chunk=4096, eps=eps,
        )

    big_indices = np.nonzero(valid_box & ~small_mask & ~med_mask)[0]
    if big_indices.size > 0:
        px_centers = np.arange(tile, dtype=np.float64) + 0.5
        py_centers = np.arange(tile, dtype=np.float64) + 0.5
        one_minus_a = np.float32(1.0 - alpha_val)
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
            vis = inside & (z_interp > opaque_z_buf[by0:by1, bx0:bx1])
            if not np.any(vis):
                continue
            xz_slice = xray_z_buf[by0:by1, bx0:bx1]
            xz_slice[vis] = np.maximum(xz_slice[vis], z_interp[vis])
            zv = z_interp[vis]
            z_norm = np.clip(0.5 + 0.5 * (zv / max(half, 1e-6)), 0.0, 1.0)
            weight = (alpha_val * (0.25 + 1.5 * z_norm * z_norm)).astype(np.float32)
            accum_rgb[by0:by1, bx0:bx1][vis] += colors_f32[i] * (weight * alpha_val)[:, None]
            accum_a[by0:by1, bx0:bx1][vis] += weight * alpha_val
            reveal[by0:by1, bx0:bx1][vis] *= one_minus_a


def _draw_depth_tested_lines(
    color_buf: np.ndarray,
    alpha_buf: np.ndarray,
    z_buf: np.ndarray,
    segs_3d: np.ndarray,
    rgba: tuple[int, int, int, int],
    center: np.ndarray,
    half: float,
    x_axis: np.ndarray,
    y_axis: np.ndarray,
    z_axis: np.ndarray,
    tile: int,
    *,
    depth_test: bool = True,
    z_bias_frac: float = 0.008,
) -> None:
    """Rasterize 3D line segments (N, 2, 3) with exact Z-buffer occlusion testing."""
    if segs_3d.shape[0] == 0:
        return
    rot = np.vstack([x_axis, y_axis, z_axis])
    inv_half = 1.0 / half
    half_tile = 0.5 * tile
    pts = (segs_3d.reshape(-1, 3) - center) @ rot.T
    pts = pts.reshape(-1, 2, 3)

    x0 = (pts[:, 0, 0] * inv_half + 1.0) * half_tile
    y0 = (1.0 - pts[:, 0, 1] * inv_half) * half_tile
    z0 = pts[:, 0, 2]
    x1 = (pts[:, 1, 0] * inv_half + 1.0) * half_tile
    y1 = (1.0 - pts[:, 1, 1] * inv_half) * half_tile
    z1 = pts[:, 1, 2]

    # Quick screen-bounds reject
    in_view = (
        (np.maximum(x0, x1) >= 0.0)
        & (np.minimum(x0, x1) < tile)
        & (np.maximum(y0, y1) >= 0.0)
        & (np.minimum(y0, y1) < tile)
    )
    if not np.any(in_view):
        return
    idx_keep = np.nonzero(in_view)[0]
    line_rgb = np.array(rgba[:3], dtype=np.float32)
    la = float(rgba[3]) / 255.0
    inv_la = 1.0 - la
    z_bias = float(z_bias_frac * half)

    for i in idx_keep.tolist():
        sx0, sy0, sz0 = float(x0[i]), float(y0[i]), float(z0[i])
        sx1, sy1, sz1 = float(x1[i]), float(y1[i]), float(z1[i])
        t_pair = _clip_segment_t(sx0, sy0, sx1, sy1, 0.0, float(tile - 1))
        if t_pair is None:
            continue
        ta, tb = t_pair
        cx0 = sx0 + ta * (sx1 - sx0)
        cy0 = sy0 + ta * (sy1 - sy0)
        cz0 = sz0 + ta * (sz1 - sz0)
        cx1 = sx0 + tb * (sx1 - sx0)
        cy1 = sy0 + tb * (sy1 - sy0)
        cz1 = sz0 + tb * (sz1 - sz0)
        steps = max(1, int(math.ceil(max(abs(cx1 - cx0), abs(cy1 - cy0)))))
        if steps > tile * 2:
            steps = tile * 2
        ts = np.linspace(0.0, 1.0, steps + 1, dtype=np.float64)
        px = np.clip(np.floor(cx0 + ts * (cx1 - cx0)).astype(np.int32), 0, tile - 1)
        py = np.clip(np.floor(cy0 + ts * (cy1 - cy0)).astype(np.int32), 0, tile - 1)
        pz = (cz0 + ts * (cz1 - cz0)).astype(np.float32)
        if depth_test:
            vis = (pz + z_bias) >= z_buf[py, px]
            if not np.any(vis):
                continue
            px, py = px[vis], py[vis]
        if la >= 0.999:
            color_buf[py, px] = rgba[:3]
            alpha_buf[py, px] = 255
        else:
            # Exact straight-RGBA Porter-Duff OVER (preserves straight RGB over transparent & X-Ray backgrounds).
            dst_rgb = color_buf[py, px].astype(np.float32)
            dst_a = alpha_buf[py, px].astype(np.float32) * (1.0 / 255.0)
            out_a = la + dst_a * inv_la
            safe_a = np.maximum(out_a, 1e-6)
            out_rgb = (line_rgb[None, :] * la + dst_rgb * (dst_a * inv_la)[:, None]) / safe_a[:, None]
            color_buf[py, px] = np.clip(np.rint(out_rgb), 0, 255).astype(np.uint8)
            alpha_buf[py, px] = np.clip(np.rint(out_a * 255.0), 0, 255).astype(np.uint8)


def rasterize_tile(
    parts: list[dict[str, Any]],
    center: np.ndarray,
    half: float,
    x_axis: np.ndarray,
    y_axis: np.ndarray,
    z_axis: np.ndarray,
    tile: int,
    silhouette: bool,
    *,
    style: str = "shaded",
    alpha_bg: bool = False,
    highlight_indices: set[int] | None = None,
    line_layers: list[tuple[np.ndarray, tuple[int, int, int, int], bool]] | None = None,
) -> Image.Image:
    """Exact vectorized NumPy per-pixel barycentric Z-buffer / WBOIT X-Ray rasterizer."""
    eff_style = "silhouette" if silhouette else style
    bg_rgb = (255, 255, 255) if eff_style == "silhouette" else (245, 247, 250)
    color_buf = np.empty((tile, tile, 3), dtype=np.uint8)
    color_buf[:, :] = (0, 0, 0) if alpha_bg else bg_rgb
    alpha_buf = np.zeros((tile, tile), dtype=np.uint8) if alpha_bg else np.full((tile, tile), 255, dtype=np.uint8)
    z_buf = np.full((tile, tile), -np.inf, dtype=np.float32)

    all_indices = list(range(len(parts)))
    if eff_style == "xray":
        hi_set = highlight_indices or set()
        opaque_idx = [i for i in all_indices if i in hi_set]
        trans_idx = [i for i in all_indices if i not in hi_set]
        if opaque_idx:
            prep_op = _prepare_projected_triangles(
                parts, opaque_idx, center, half, x_axis, y_axis, z_axis, tile,
                silhouette=False, palette=HIGHLIGHT_HEX,
            )
            if prep_op is not None:
                _rasterize_opaque_pass(prep_op, tile, z_buf, color_buf, alpha_buf)
        xray_z_buf = z_buf.copy()
        if trans_idx:
            prep_tr = _prepare_projected_triangles(
                parts, trans_idx, center, half, x_axis, y_axis, z_axis, tile,
                silhouette=False, palette=PALETTE_HEX,
            )
            if prep_tr is not None:
                accum_rgb = np.zeros((tile, tile, 3), dtype=np.float32)
                accum_a = np.zeros((tile, tile), dtype=np.float32)
                reveal = np.ones((tile, tile), dtype=np.float32)
                _rasterize_wboit_pass(
                    prep_tr, tile, half, z_buf, accum_rgb, accum_a, reveal, xray_z_buf, alpha_val=0.30,
                )
                has_tr = accum_a > 1e-6
                if np.any(has_tr):
                    avg_rgb = accum_rgb[has_tr] / np.maximum(accum_a[has_tr], 1e-6)[:, None]
                    rev = reveal[has_tr][:, None]
                    src_cov = 1.0 - rev
                    dst_rgb = color_buf[has_tr].astype(np.float32)
                    if alpha_bg:
                        dst_a = (alpha_buf[has_tr].astype(np.float32) / 255.0)[:, None]
                        out_a = src_cov + dst_a * rev
                        out_rgb = np.divide(
                            avg_rgb * src_cov + dst_rgb * dst_a * rev,
                            np.maximum(out_a, 1e-6),
                        )
                        color_buf[has_tr] = np.clip(np.rint(out_rgb), 0, 255).astype(np.uint8)
                        alpha_buf[has_tr] = np.clip(np.rint(out_a[:, 0] * 255.0), 0, 255).astype(np.uint8)
                    else:
                        out_rgb = avg_rgb * src_cov + dst_rgb * rev
                        color_buf[has_tr] = np.clip(np.rint(out_rgb), 0, 255).astype(np.uint8)
        line_z_buf = xray_z_buf
    else:
        prep = _prepare_projected_triangles(
            parts, all_indices, center, half, x_axis, y_axis, z_axis, tile,
            silhouette=(eff_style == "silhouette"), palette=PALETTE_HEX,
        )
        if prep is not None:
            _rasterize_opaque_pass(prep, tile, z_buf, color_buf, alpha_buf)
        line_z_buf = z_buf

    if line_layers and eff_style != "silhouette":
        for segs_3d, rgba, do_depth in line_layers:
            _draw_depth_tested_lines(
                color_buf, alpha_buf, line_z_buf, segs_3d, rgba,
                center, half, x_axis, y_axis, z_axis, tile,
                depth_test=do_depth,
            )

    rgba_buf = np.dstack([color_buf, alpha_buf])
    return Image.fromarray(rgba_buf, mode="RGBA")


def _clip_segment_t(
    x0: float, y0: float, x1: float, y1: float, lo: float, hi: float
) -> tuple[float, float] | None:
    """Liang-Barsky clip returning parametric (t0, t1) in [0, 1] so Z can be interpolated accurately."""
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
    return (t0, t1)


def clip_segment_2d(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    lo: float,
    hi: float,
) -> tuple[float, float, float, float] | None:
    """Liang-Barsky clip to [lo, hi] x [lo, hi] so Pillow draw.line never steps over huge offscreen lengths."""
    t_pair = _clip_segment_t(x0, y0, x1, y1, lo, hi)
    if t_pair is None:
        return None
    t0, t1 = t_pair
    dx = x1 - x0
    dy = y1 - y0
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
    *,
    stamp_tile_index: int = 1,
    highlight_names: set[str] | None = None,
    highlight_indices: set[int] | None = None,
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
    hi_slot = 0
    for part_i, raw_name in enumerate(part_names[:12]):
        is_hi = (
            (part_i in highlight_indices)
            if highlight_indices is not None
            else bool(highlight_names and raw_name.lower() in highlight_names)
        )
        if is_hi:
            swatch = hex_to_rgba(HIGHLIGHT_HEX[hi_slot % len(HIGHLIGHT_HEX)])
            hi_slot += 1
        else:
            swatch = hex_to_rgba(PALETTE_HEX[part_i % len(PALETTE_HEX)])
        sy = 44 + part_i * 16
        draw.rectangle([(16, sy), (26, sy + 10)], fill=swatch)
        disp = f"{raw_name[:21]}…" if len(raw_name) > 22 else raw_name
        if is_hi:
            disp = f"★ {disp}"
        draw.text((32, sy - 2), disp, fill=ink, font=font_small)

    # 7. Non-overlapping provenance stamp
    if index == stamp_tile_index and any(provenance.values()):
        tag_parts: list[str] = []
        if provenance.get("model_label"):
            tag_parts.append(provenance["model_label"][:18])
        if provenance.get("snapshot_ref"):
            tag_parts.append(f"ref:{provenance['snapshot_ref'][:8]}")
        if provenance.get("snapshot_sha256"):
            tag_parts.append(f"sha:{provenance['snapshot_sha256'][:8]}")
        stamp = " · ".join(tag_parts)
        lbl_bbox = draw.textbbox((16, 10), view["name"], font=font_title)
        max_stamp_w = max(80, tile - int(lbl_bbox[2]) - 28)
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


def _station_ramp_rgba(frac: float, is_negative: bool = False) -> tuple[int, int, int, int]:
    """Cool-to-warm station ramp: nose (#1d4ed8) -> mid (#0d9488) -> tail (#dc2626)."""
    if is_negative:
        return (234, 88, 12, 220)
    t = max(0.0, min(1.0, float(frac)))
    if t < 0.5:
        u = t * 2.0
        r = int(round(29 + u * (13 - 29)))
        g = int(round(78 + u * (148 - 78)))
        b = int(round(216 + u * (136 - 216)))
    else:
        u = (t - 0.5) * 2.0
        r = int(round(13 + u * (220 - 13)))
        g = int(round(148 + u * (38 - 148)))
        b = int(round(136 + u * (38 - 136)))
    return (r, g, b, 215)


def render_section_sheet(
    plot_data: dict[str, Any],
    length_unit: str,
    size: int,
    provenance: dict[str, str],
    font_title: Any,
    font_small: Any,
    font_mono: Any,
) -> Image.Image:
    """Render 2-panel pure-mesh X-station cross-section contour stack + A(x) area distribution sheet."""
    canvas = Image.new("RGBA", (size, size), (245, 247, 250, 255))
    draw = ImageDraw.Draw(canvas, "RGBA")
    ink = hex_to_rgba("#162333")
    muted = hex_to_rgba("#475569")
    border = hex_to_rgba("#cbd5e1")
    split_y = int(round(size * 0.55))

    # --- Top Panel: Overlaid X-Station Cross-Section Contours (Y horizontal, Z vertical) ---
    draw.rectangle([(0, 0), (size - 1, split_y - 1)], fill=(250, 252, 255, 255), outline=border, width=1)
    draw.text((16, 10), "SECTION SHEET · X-STATION CROSS-SECTIONS (Y/Z)", fill=ink, font=font_title)

    stations = plot_data.get("stations") or []
    all_yz: list[np.ndarray] = []
    for st in stations:
        for _, _, segs in st.get("segments") or []:
            if segs.shape[0] > 0:
                all_yz.append(segs.reshape(-1, 2))

    pad_l, pad_r, pad_t, pad_b = 58, 28, 42, 34
    box_w = max(64, size - pad_l - pad_r)
    box_h = max(64, split_y - pad_t - pad_b)

    if all_yz:
        pts_all = np.vstack(all_yz)
        y_lo, y_hi = float(pts_all[:, 0].min()), float(pts_all[:, 0].max())
        z_lo, z_hi = float(pts_all[:, 1].min()), float(pts_all[:, 1].max())
        cy, cz = 0.5 * (y_lo + y_hi), 0.5 * (z_lo + z_hi)
        span_y = max(y_hi - y_lo, 1e-6)
        span_z = max(z_hi - z_lo, 1e-6)
        scale = min(box_w / (span_y * 1.12), box_h / (span_z * 1.12))
        ox = pad_l + box_w * 0.5
        oy = pad_t + box_h * 0.5
        # Subtle axes at Y=0 and Z=0
        y0_px = ox + (0.0 - cy) * scale
        z0_px = oy - (0.0 - cz) * scale
        if pad_l <= y0_px <= size - pad_r:
            draw.line([(y0_px, pad_t), (y0_px, split_y - pad_b)], fill=(148, 163, 184, 100), width=1)
        if pad_t <= z0_px <= split_y - pad_b:
            draw.line([(pad_l, z0_px), (size - pad_r, z0_px)], fill=(148, 163, 184, 100), width=1)
        n_st = max(1, len(stations) - 1)
        for st_idx, st in enumerate(stations):
            frac = st_idx / n_st
            for _, is_neg, segs in st.get("segments") or []:
                col = _station_ramp_rgba(frac, is_negative=is_neg)
                sx0 = ox + (segs[:, 0, 0] - cy) * scale
                sy0 = oy - (segs[:, 0, 1] - cz) * scale
                sx1 = ox + (segs[:, 1, 0] - cy) * scale
                sy1 = oy - (segs[:, 1, 1] - cz) * scale
                for k in range(segs.shape[0]):
                    draw.line([(float(sx0[k]), float(sy0[k])), (float(sx1[k]), float(sy1[k]))], fill=col, width=1)
        draw.text(
            (pad_l, split_y - 24),
            f"Y: [{y_lo:.2f}, {y_hi:.2f}] {length_unit}   Z: [{z_lo:.2f}, {z_hi:.2f}] {length_unit}   (Blue=Nose → Teal=Mid → Red=Tail)",
            fill=muted,
            font=font_small,
        )
    else:
        draw.text((pad_l, pad_t + 20), "No cross-section intersections found.", fill=muted, font=font_small)

    # Provenance stamp top-right
    if any(provenance.values()):
        parts_tag = [
            provenance.get("model_label", "")[:18],
            f"ref:{provenance['snapshot_ref'][:8]}" if provenance.get("snapshot_ref") else "",
            f"sha:{provenance['snapshot_sha256'][:8]}" if provenance.get("snapshot_sha256") else "",
        ]
        stamp = " · ".join(p for p in parts_tag if p)
        bb = draw.textbbox((0, 0), stamp, font=font_mono)
        tw = bb[2] - bb[0]
        draw.rectangle([(size - tw - 20, 8), (size - 8, 26)], fill=(245, 247, 250, 230))
        draw.text((size - tw - 14, 11), stamp, fill=muted, font=font_mono)

    # --- Bottom Panel: Cross-Sectional Area Distribution A(x) (+ Optional Sears-Haack) ---
    draw.rectangle([(0, split_y), (size - 1, size - 1)], fill=(255, 255, 255, 255), outline=border, width=1)
    sh_areas = plot_data.get("sh_areas")
    title_bot = (
        f"AREA DISTRIBUTION A(x) vs SEARS-HAACK ({length_unit}²)"
        if sh_areas
        else f"CROSS-SECTIONAL AREA DISTRIBUTION A(x) ({length_unit}²)"
    )
    draw.text((16, split_y + 10), title_bot, fill=ink, font=font_title)

    xs = plot_data.get("xs") or []
    areas = plot_data.get("areas") or []
    x_min = float(plot_data.get("x_min", 0.0))
    x_max = float(plot_data.get("x_max", 1.0))
    span_x = max(x_max - x_min, 1e-6)
    max_a = max(
        max(areas, default=0.0),
        max(sh_areas, default=0.0) if sh_areas else 0.0,
        1e-6,
    )

    p_l, p_r, p_t, p_b = 64, 28, split_y + 40, size - 44
    pw = max(64, size - p_l - p_r)
    ph = max(48, p_b - p_t)

    # Axes & horizontal gridlines
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        gy = p_b - frac * ph
        draw.line([(p_l, gy), (size - p_r, gy)], fill=(226, 232, 240, 255), width=1)
        draw.text((8, gy - 6), f"{max_a * frac:.2g}", fill=muted, font=font_mono)
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        gx = p_l + frac * pw
        draw.line([(gx, p_t), (gx, p_b)], fill=(226, 232, 240, 255), width=1)
        draw.text((gx - 14, p_b + 6), f"{x_min + frac * span_x:.2f}", fill=muted, font=font_mono)
    draw.rectangle([(p_l, p_t), (size - p_r, p_b)], outline=(148, 163, 184, 255), width=1)

    if xs and areas:
        curve_pts = [
            (p_l + ((xv - x_min) / span_x) * pw, p_b - (av / max_a) * ph)
            for xv, av in zip(xs, areas, strict=False)
        ]
        poly = [(curve_pts[0][0], float(p_b)), *curve_pts, (curve_pts[-1][0], float(p_b))]
        draw.polygon(poly, fill=(59, 130, 246, 48))
        draw.line(curve_pts, fill=(15, 23, 42, 255), width=2)
        if sh_areas:
            sh_pts = [
                (p_l + ((xv - x_min) / span_x) * pw, p_b - (sv / max_a) * ph)
                for xv, sv in zip(xs, sh_areas, strict=False)
            ]
            # Dashed red Sears-Haack reference envelope
            for k in range(len(sh_pts) - 1):
                if k % 2 == 0:
                    draw.line([sh_pts[k], sh_pts[k + 1]], fill=(220, 38, 38, 235), width=2)
            sh_info = plot_data.get("sears_haack") or {}
            pk_x = sh_info.get("peak_dev_x")
            if pk_x is not None:
                px_pk = p_l + ((float(pk_x) - x_min) / span_x) * pw
                draw.line([(px_pk, p_t), (px_pk, p_b)], fill=(220, 38, 38, 140), width=1)
                draw.text(
                    (min(px_pk + 4, size - 200), p_t + 4),
                    f"peak Δ @ x={pk_x:.2f} ({sh_info.get('peak_dev_ratio', 0):+.0%})",
                    fill=(185, 28, 28, 255),
                    font=font_mono,
                )

    vol = float(plot_data.get("volume", 0.0))
    a_mx = float(plot_data.get("max_area", 0.0))
    sh_info = plot_data.get("sears_haack")
    footer = f"X ({length_unit}) · V_est={vol:.3f} {length_unit}³ · A_max={a_mx:.3f} {length_unit}²"
    if isinstance(sh_info, dict):
        footer += f" · SH L2_err={sh_info.get('sears_haack_l2_rel_err', 0):.1%}"
    draw.text((p_l, size - 22), footer, fill=ink, font=font_small)
    return canvas
