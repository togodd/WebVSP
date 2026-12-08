"""Native OpenVSP mesh, surface-box, and SS_CONTROL extraction for 4-view rendering."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import openvsp as vsp

MAX_VERTICES = 500_000
MAX_GEOMS = 64
MAX_CONTROL_POINTS = 100_000


def parse_obj(path: Path, *, max_verts: int = MAX_VERTICES) -> tuple[np.ndarray, np.ndarray]:
    """Parse an OpenVSP EXPORT_OBJ mesh into bounded (vertices, triangles) NumPy arrays."""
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
    for u_val, w_h in zip(us, w_hinges, strict=False):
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
                    if total_pts > MAX_CONTROL_POINTS:
                        return segments
                except Exception:
                    continue
    return segments


def _native_surface_boxes(
    gid: str, fallback_min: np.ndarray, fallback_max: np.ndarray
) -> list[tuple[np.ndarray, np.ndarray]]:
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


def extract_parts(workdir: Path) -> tuple[list[dict[str, Any]], list[tuple[np.ndarray, np.ndarray]]]:
    """Export each native geometry to triangulated meshes and extract SS_CONTROL outlines."""
    # Match browser collectGeometryMeshes() (vsp::FindGeoms()) so part_count/audit match 1:1.
    all_geoms = list(vsp.FindGeoms())
    if not all_geoms:
        raise ValueError("No finite geometry to render")
    if len(all_geoms) > MAX_GEOMS:
        raise ValueError(f"Model exceeds render limit of {MAX_GEOMS} geometries")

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
        verts, tris = parse_obj(obj_path, max_verts=MAX_VERTICES - total_verts)
        obj_path.unlink(missing_ok=True)
        obj_path.with_suffix(".mtl").unlink(missing_ok=True)
        if verts.shape[0] == 0 or tris.shape[0] == 0:
            continue
        total_verts += int(verts.shape[0])
        if total_verts > MAX_VERTICES or not np.all(np.isfinite(verts)):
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
