"""Headless native orthographic & isometric 4-view PNG renderer for OpenVSP 3.55.0.

Provides contract-identical parity with ``web/frontend/src/viewport/renderEngineeringViews.ts``
without requiring a browser tab or WebGL GPU:
- Extracts per-geometry triangulated meshes (including symmetric copies) via OpenVSP EXPORT_OBJ.
- Extracts SS_CONTROL subsurface outlines (honoring LE_Flag and Surf_Type) via OpenVSP CompPnt01.
- Computes deterministic ``geometry_audit`` (per-surface detached parts, strictly opposite-side
  lateral asymmetry, overhangs, width ratios, per-part bounds) directly from native geometry.
- Rasterizes TOP / SIDE / FRONT / ISOMETRIC (or single-tile ``silhouette_view``) with an
  exact vectorized NumPy per-pixel barycentric Z-buffer and Pillow 2D engineering annotations.
"""
from __future__ import annotations

import importlib.util
import io
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import openvsp as vsp
from PIL import Image, ImageDraw, ImageFont

from native_worker.common import encode_product, finite

_MAX_VERTICES = 500_000
_MAX_GEOMS = 64
_MAX_CONTROL_POINTS = 100_000

_PALETTE_HEX = (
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

_LIGHT_DIR = np.array([2.0, -3.0, 5.0], dtype=np.float64)
_LIGHT_DIR /= np.linalg.norm(_LIGHT_DIR)
_SKY_RGB = np.array([1.0, 1.0, 1.0], dtype=np.float64)
_GROUND_RGB = np.array([0x64 / 255.0, 0x74 / 255.0, 0x8B / 255.0], dtype=np.float64)


def _hex_to_rgb01(hx: str) -> np.ndarray:
    h = hx.lstrip("#")
    return np.array([int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)], dtype=np.float64) / 255.0


def _hex_to_rgba(hx: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hx.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _round_n(val: float, digits: int = 3) -> float:
    return round(float(val), digits)


def _load_font(filename: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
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


def _parse_obj(path: Path, *, max_verts: int = _MAX_VERTICES) -> tuple[np.ndarray, np.ndarray]:
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    if not path.is_file():
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int32)
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    if len(verts) >= max_verts:
                        raise ValueError("Invalid or oversized native view mesh")
                    verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("f "):
                parts = line.split()[1:]
                if len(parts) < 3:
                    continue
                idx: list[int] = []
                n_v = len(verts)
                for tok in parts:
                    raw_i = int(tok.split("/")[0])
                    vi = raw_i - 1 if raw_i > 0 else n_v + raw_i
                    idx.append(vi)
                v0 = idx[0]
                for k in range(1, len(idx) - 1):
                    tris.append((v0, idx[k], idx[k + 1]))
    if not verts or not tris:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int32)
    v_arr = np.asarray(verts, dtype=np.float64)
    f_arr = np.asarray(tris, dtype=np.int32)
    return v_arr, f_arr


def _sample_control_patch(
    gid: str,
    s_idx: int,
    us: list[float],
    w_hinges: list[float],
    w_edge: float,
) -> list[tuple[np.ndarray, np.ndarray]]:
    hinge_pts: list[np.ndarray] = []
    edge_pts: list[np.ndarray] = []
    for u_val, w_h in zip(us, w_hinges):
        p_h = vsp.CompPnt01(gid, s_idx, u_val, w_h)
        p_e = vsp.CompPnt01(gid, s_idx, u_val, w_edge)
        vh = np.array([p_h.x(), p_h.y(), p_h.z()], dtype=np.float64)
        ve = np.array([p_e.x(), p_e.y(), p_e.z()], dtype=np.float64)
        if np.all(np.isfinite(vh)) and np.all(np.isfinite(ve)):
            hinge_pts.append(vh)
            edge_pts.append(ve)
    out: list[tuple[np.ndarray, np.ndarray]] = []
    if len(hinge_pts) >= 2 and len(edge_pts) >= 2:
        for k in range(len(hinge_pts) - 1):
            out.append((hinge_pts[k], hinge_pts[k + 1]))
            out.append((edge_pts[k], edge_pts[k + 1]))
        out.append((hinge_pts[0], edge_pts[0]))
        out.append((hinge_pts[-1], edge_pts[-1]))
    return out


def _extract_control_segments(geom_ids: list[str]) -> list[tuple[np.ndarray, np.ndarray]]:
    """Sample native SS_CONTROL boundaries honoring LE_Flag and Surf_Type across every copy."""
    segments: list[tuple[np.ndarray, np.ndarray]] = []
    total_pts = 0
    for gid in geom_ids:
        try:
            subsurfs = list(vsp.GetSubSurfIDVec(gid))
        except Exception:
            continue
        if not subsurfs:
            continue
        try:
            n_surfs = max(1, int(vsp.GetTotalNumSurfs(gid)))
        except Exception:
            n_surfs = 1
        for ss in subsurfs:
            try:
                if vsp.GetSubSurfType(ss) != vsp.SS_CONTROL:
                    continue
                u0_p = vsp.FindParm(ss, "UStart", "SS_Control")
                u1_p = vsp.FindParm(ss, "UEnd", "SS_Control")
                c0_p = vsp.FindParm(ss, "Length_C_Start", "SS_Control")
                c1_p = vsp.FindParm(ss, "Length_C_End", "SS_Control")
                le_p = vsp.FindParm(ss, "LE_Flag", "SS_Control")
                st_p = vsp.FindParm(ss, "Surf_Type", "SS_Control")
                if not u0_p or not u1_p or not c0_p:
                    continue
                u0 = float(vsp.GetParmVal(u0_p))
                u1 = float(vsp.GetParmVal(u1_p))
                c0 = float(vsp.GetParmVal(c0_p))
                c1 = float(vsp.GetParmVal(c1_p)) if c1_p else c0
                is_le = bool(int(round(float(vsp.GetParmVal(le_p))))) if le_p else False
                # SubSurface.h: UPPER_SURF = 0, LOWER_SURF = 1, BOTH_SURF = 2
                surf_type = int(round(float(vsp.GetParmVal(st_p)))) if st_p else 2
            except Exception:
                continue
            if not (0.0 <= u0 < u1 <= 1.0 and 0.0 < c0 <= 1.0 and 0.0 < c1 <= 1.0):
                continue
            n_steps = 8
            us = [u0 + (u1 - u0) * (k / n_steps) for k in range(n_steps + 1)]
            cs = [c0 + (c1 - c0) * (k / n_steps) for k in range(n_steps + 1)]
            # OpenVSP wing w parameterization: w=0.0 lower TE, w=0.5 LE, w=1.0 upper TE
            w_up_hinges = (
                [min(0.99, 0.5 + 0.5 * c) for c in cs]
                if is_le
                else [max(0.51, 1.0 - 0.5 * c) for c in cs]
            )
            w_lo_hinges = (
                [max(0.01, 0.5 - 0.5 * c) for c in cs]
                if is_le
                else [min(0.49, 0.5 * c) for c in cs]
            )
            w_up_edge = 0.5 if is_le else 1.0
            w_lo_edge = 0.5 if is_le else 0.0
            for s_idx in range(n_surfs):
                try:
                    if surf_type != 1:  # UPPER_SURF or BOTH_SURF
                        segs = _sample_control_patch(gid, s_idx, us, w_up_hinges, w_up_edge)
                        segments.extend(segs)
                        total_pts += 2 * len(segs)
                    if surf_type != 0:  # LOWER_SURF or BOTH_SURF
                        segs = _sample_control_patch(gid, s_idx, us, w_lo_hinges, w_lo_edge)
                        segments.extend(segs)
                        total_pts += 2 * len(segs)
                    if total_pts > _MAX_CONTROL_POINTS:
                        return segments
                except Exception:
                    continue
    return segments


def _native_surface_boxes(gid: str, fallback_min: np.ndarray, fallback_max: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """Read exact per-copy world AABBs from OpenVSP so symmetric copies never merge across Y=0."""
    boxes: list[tuple[np.ndarray, np.ndarray]] = []
    try:
        n_surfs = max(1, int(vsp.GetTotalNumSurfs(gid)))
    except Exception:
        n_surfs = 0
    for s_idx in range(n_surfs):
        try:
            lo = vsp.GetGeomBBoxMin(gid, s_idx, True)
            hi = vsp.GetGeomBBoxMax(gid, s_idx, True)
            b_min = np.array([float(lo.x()), float(lo.y()), float(lo.z())], dtype=np.float64)
            b_max = np.array([float(hi.x()), float(hi.y()), float(hi.z())], dtype=np.float64)
            if np.all(np.isfinite(b_min)) and np.all(np.isfinite(b_max)) and np.all(b_min <= b_max + 1e-9):
                boxes.append((b_min, np.maximum(b_min, b_max)))
        except Exception:
            continue
    return boxes or [(fallback_min, fallback_max)]


def _extract_parts(workdir: Path) -> tuple[list[dict[str, Any]], list[tuple[np.ndarray, np.ndarray]]]:
    # Match browser collectGeometryMeshes() (vsp::FindGeoms()) so part_count/audit match 1:1.
    all_geoms = list(vsp.FindGeoms())
    if not all_geoms:
        raise ValueError("No finite geometry to render")
    if len(all_geoms) > _MAX_GEOMS:
        raise ValueError(f"Model exceeds render limit of {_MAX_GEOMS} geometries")

    scratch_set = vsp.GetNumSets() - 1
    for other in all_geoms:
        vsp.SetSetFlag(other, scratch_set, False)
    parts: list[dict[str, Any]] = []
    total_verts = 0
    for idx, gid in enumerate(all_geoms):
        before = set(vsp.FindGeoms())
        vsp.SetSetFlag(gid, scratch_set, True)
        obj_path = workdir / f"_render_part_{idx}.obj"
        # Pass subsFlag=0 to avoid unnecessary SubTagTris tagging on every export.
        vsp.ExportFile(str(obj_path), scratch_set, vsp.EXPORT_OBJ, 0)
        vsp.SetSetFlag(gid, scratch_set, False)
        for extra in set(vsp.FindGeoms()) - before:
            vsp.DeleteGeom(extra)
        verts, tris = _parse_obj(obj_path, max_verts=_MAX_VERTICES - total_verts)
        obj_path.unlink(missing_ok=True)
        obj_path.with_suffix(".mtl").unlink(missing_ok=True)
        if verts.shape[0] == 0 or tris.shape[0] == 0:
            continue
        total_verts += int(verts.shape[0])
        if total_verts > _MAX_VERTICES or not np.all(np.isfinite(verts)):
            raise ValueError("Invalid or oversized native view mesh")
        if int(tris.max()) >= verts.shape[0] or int(tris.min()) < 0:
            raise ValueError("Invalid mesh triangle indices")
        raw_name = (vsp.GetGeomName(gid) or "").strip() or f"Part {len(parts) + 1}"
        try:
            geom_type = str(vsp.GetGeomTypeName(gid) or "")
        except Exception:
            geom_type = ""
        v_min = verts.min(axis=0)
        v_max = verts.max(axis=0)
        parts.append({
            "geom_id": gid,
            "name": raw_name,
            "type": geom_type,
            "verts": verts,
            "tris": tris,
            "min": v_min,
            "max": v_max,
            "surface_boxes": _native_surface_boxes(gid, v_min, v_max),
        })
    if not parts:
        raise ValueError("No finite geometry to render")
    controls = _extract_control_segments([p["geom_id"] for p in parts])
    return parts, controls


def _box_gap_3d(a_min: np.ndarray, a_max: np.ndarray, b_min: np.ndarray, b_max: np.ndarray) -> float:
    dx = max(0.0, float(b_min[0] - a_max[0]), float(a_min[0] - b_max[0]))
    dy = max(0.0, float(b_min[1] - a_max[1]), float(a_min[1] - b_max[1]))
    dz = max(0.0, float(b_min[2] - a_max[2]), float(a_min[2] - b_max[2]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _part_gap_3d(
    boxes_a: list[tuple[np.ndarray, np.ndarray]],
    boxes_b: list[tuple[np.ndarray, np.ndarray]],
) -> float:
    best = float("inf")
    for a_min, a_max in boxes_a:
        for b_min, b_max in boxes_b:
            g = _box_gap_3d(a_min, a_max, b_min, b_max)
            if g < best:
                best = g
    return best


def compute_geometry_audit(
    parts: list[dict[str, Any]],
    overall_min: np.ndarray,
    overall_max: np.ndarray,
) -> dict[str, Any]:
    """Deterministic geometry audit matching ``renderEngineeringViews.ts`` field-for-field."""
    detached_parts: list[dict[str, Any]] = []
    asymmetry_warnings: list[dict[str, Any]] = []
    envelope_overhangs: list[dict[str, Any]] = []
    width_ratios: dict[str, float] = {}

    for i, p in enumerate(parts):
        if len(parts) > 1:
            best_gap = float("inf")
            nearest = ""
            p_boxes = p.get("surface_boxes") or [(p["min"], p["max"])]
            for j, o in enumerate(parts):
                if i == j:
                    continue
                o_boxes = o.get("surface_boxes") or [(o["min"], o["max"])]
                g = _part_gap_3d(p_boxes, o_boxes)
                if g < best_gap:
                    best_gap = g
                    nearest = o["name"]
            if best_gap > 0.05:
                detached_parts.append({
                    "name": p["name"],
                    "min_gap_m": _round_n(best_gap, 3),
                    "nearest": nearest,
                })
        y_min = float(p["min"][1])
        y_max = float(p["max"][1])
        y_center = 0.5 * (y_min + y_max)
        if abs(y_center) > 0.05 and (y_min > 0.02 or y_max < -0.02):
            has_mirror = False
            for j, o in enumerate(parts):
                if j == i:
                    continue
                o_ymin = float(o["min"][1])
                o_ymax = float(o["max"][1])
                o_yc = 0.5 * (o_ymin + o_ymax)
                on_opposite_side = (
                    (o_ymax < 0.02 and o_yc < -0.05)
                    if y_center > 0
                    else (o_ymin > -0.02 and o_yc > 0.05)
                )
                if not on_opposite_side:
                    continue
                if abs(o_yc + y_center) < max(0.25, 0.15 * abs(y_center)):
                    has_mirror = True
                    break
            if not has_mirror:
                asymmetry_warnings.append({
                    "name": p["name"],
                    "y_center": _round_n(y_center, 3),
                    "side": "+Y" if y_center > 0 else "-Y",
                    "hint": 'Single-sided off-center part (no mirror copy on opposite side); pass sym="xz" if paired.',
                })

    centerline = [
        p
        for p in parts
        if any(
            float(b_min[1]) <= 0.05 and float(b_max[1]) >= -0.05
            for b_min, b_max in (p.get("surface_boxes") or [(p["min"], p["max"])])
        )
    ]
    non_wing_centerline = [p for p in centerline if str(p.get("type") or "").upper() != "WING"]
    fuse_part = next((p for p in non_wing_centerline if re.fullmatch(r"fuselage|body|机身", p["name"], re.I)), None)
    if fuse_part is None:
        fuse_cands = [
            p for p in non_wing_centerline
            if re.search(r"fuse|body|hull|机身", p["name"], re.I)
            and not re.search(r"canopy|cockpit|intake|inlet|chin|座舱|进气", p["name"], re.I)
        ]
        if fuse_cands:
            fuse_part = max(fuse_cands, key=lambda p: float(p["max"][0] - p["min"][0]))
        else:
            body_cands = [
                p for p in non_wing_centerline
                if re.fullmatch(r"FUSELAGE|POD|STACK|BODY", str(p.get("type") or ""), re.I)
                and not re.search(r"canopy|cockpit|intake|inlet|chin|座舱|进气", p["name"], re.I)
            ]
            if body_cands:
                fuse_part = max(body_cands, key=lambda p: float(p["max"][0] - p["min"][0]))
            elif non_wing_centerline and all(not p.get("type") for p in non_wing_centerline):
                non_wing_named = [
                    p for p in non_wing_centerline
                    if not re.search(r"wing|tail|fin|stab|canard|rudder|翼|尾", p["name"], re.I)
                ]
                if non_wing_named:
                    fuse_part = max(non_wing_named, key=lambda p: float(p["max"][0] - p["min"][0]))

    if fuse_part is not None:
        fuse_width = float(fuse_part["max"][1] - fuse_part["min"][1])
        for p in parts:
            if p is fuse_part:
                continue
            aft = max(0.0, float(p["max"][0] - fuse_part["max"][0]))
            fwd = max(0.0, float(fuse_part["min"][0] - p["min"][0]))
            if aft > 0.15 or fwd > 0.15:
                envelope_overhangs.append({
                    "name": p["name"],
                    "aft_overhang": _round_n(aft, 3),
                    "fwd_overhang": _round_n(fwd, 3),
                })
            if fuse_width > 1e-3 and re.search(r"canopy|cockpit|bubble|座舱", p["name"], re.I):
                width_ratios["canopy_to_fuselage_width"] = _round_n(
                    float(p["max"][1] - p["min"][1]) / fuse_width, 3
                )
            if fuse_width > 1e-3 and re.search(r"intake|inlet|chin|进气", p["name"], re.I):
                width_ratios["intake_to_fuselage_width"] = _round_n(
                    float(p["max"][1] - p["min"][1]) / fuse_width, 3
                )

    return {
        "part_count": len(parts),
        "part_names": [p["name"] for p in parts[:16]],
        "overall_bounds": {
            "min": [_round_n(overall_min[0], 3), _round_n(overall_min[1], 3), _round_n(overall_min[2], 3)],
            "max": [_round_n(overall_max[0], 3), _round_n(overall_max[1], 3), _round_n(overall_max[2], 3)],
        },
        "detached_parts": detached_parts[:8],
        "asymmetry_warnings": asymmetry_warnings[:8],
        "envelope_overhangs": envelope_overhangs[:8],
        "width_ratios": width_ratios,
        "part_bounds": [
            {
                "name": p["name"],
                "x": [_round_n(p["min"][0], 2), _round_n(p["max"][0], 2)],
                "y": [_round_n(p["min"][1], 2), _round_n(p["max"][1], 2)],
                "z": [_round_n(p["min"][2], 2), _round_n(p["max"][2], 2)],
            }
            for p in parts[:12]
        ],
    }


def _camera_basis(view_dir: tuple[float, float, float], up_vec: tuple[float, float, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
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


def _rasterize_tile(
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
            base_rgb = _hex_to_rgb01(_PALETTE_HEX[part_idx % len(_PALETTE_HEX)])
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


def _clip_segment_2d(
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
    clipped = _clip_segment_2d(p0[0], p0[1], p1[0], p1[1], -16.0, float(tile + 16))
    if clipped is not None:
        draw.line([(clipped[0], clipped[1]), (clipped[2], clipped[3])], fill=fill, width=width)


def _project_point(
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


def _format_spacing(val: float) -> str:
    if val <= 0:
        return "0"
    exp = math.floor(math.log10(abs(val)))
    dec = max(0, 2 - exp)
    return f"{val:.{dec}f}" if -4 <= exp <= 5 else f"{val:.2e}"


def _draw_overlays(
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
    ctrl_color = _hex_to_rgba("#e87916", 240)
    for p0, p1 in controls:
        sx0, sy0 = _project_point(p0, center, half, x_axis, y_axis, tile, 0, 0)
        sx1, sy1 = _project_point(p1, center, half, x_axis, y_axis, tile, 0, 0)
        _draw_clipped_line(draw, (sx0, sy0), (sx1, sy1), tile, fill=ctrl_color, width=1)

    # 3. Title & grid scale
    ink = _hex_to_rgba("#162333")
    draw.text((16, 10), view["name"], fill=ink, font=font_title)
    draw.text((16, tile - 28), f"grid {_format_spacing(spacing)} {length_unit}", fill=ink, font=font_small)

    # 4. CG & Neutral Point annotations
    ann_row = 0
    for label, key, color_hex in (("CG", "cg", "#ca3c28"), ("NP", "neutral_point", "#7c3aed")):
        pt = annotations.get(key)
        if pt is None:
            continue
        if not isinstance(pt, (list, tuple)) or len(pt) != 3 or not all(finite(v) for v in pt):
            raise ValueError("View annotation must have three finite native coordinates")
        px, py = _project_point(np.asarray(pt, dtype=np.float64), center, half, x_axis, y_axis, tile, 0, 0)
        col = _hex_to_rgba(color_hex)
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
        col = _hex_to_rgba(color_hex)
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
        swatch = _hex_to_rgba(_PALETTE_HEX[part_i % len(_PALETTE_HEX)])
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
        draw.text((tile - tw - 12, 11), stamp, fill=_hex_to_rgba("#334155"), font=font_mono)

    tile_crop = canvas.crop((x, y, x + tile, y + tile))
    composited = Image.alpha_composite(tile_crop, overlay)
    canvas.paste(composited, (x, y))

    border_draw = ImageDraw.Draw(canvas)
    border_draw.rectangle([(x, y), (x + tile - 1, y + tile - 1)], outline=_hex_to_rgba("#cbd5e1"), width=1)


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

    parts, controls = _extract_parts(workdir)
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

    font_title = _load_font("DejaVuSans.ttf", 14)
    font_small = _load_font("DejaVuSans.ttf", 12)
    font_mono = _load_font("DejaVuSansMono.ttf", 11)

    part_names = [p["name"] for p in parts]
    provenance = {
        "model_label": str(args.get("model_name") or "").strip(),
        "snapshot_ref": str(args.get("snapshot_ref") or "").strip(),
        "snapshot_sha256": snapshot_sha,
    }

    for idx, view in enumerate(views):
        tx = (idx % 2) * tile
        ty = (idx // 2) * tile
        x_axis, y_axis, z_axis = _camera_basis(view["dir"], view["up"])
        tile_img = _rasterize_tile(parts, center, half, x_axis, y_axis, z_axis, tile, bool(silhouette))
        canvas.paste(tile_img, (tx, ty))
        if not silhouette:
            _draw_overlays(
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
