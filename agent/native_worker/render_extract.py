"""Native OpenVSP mesh, surface-box, polarity, feature/XSec lines, and SS_CONTROL extraction."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import openvsp as vsp

MAX_VERTICES = 500_000
MAX_GEOMS = 64
MAX_CONTROL_POINTS = 100_000
MAX_LINE_SEGMENTS = 60_000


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


def extract_control_segments(geom_ids: list[str]) -> list[tuple[np.ndarray, np.ndarray]]:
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


def _extract_feature_segments(gid: str, budget: int) -> np.ndarray:
    """Extract mirrored native feature line segments (N, 2, 3) via vsp.MirrorFeatureLines."""
    empty = np.zeros((0, 2, 3), dtype=np.float64)
    if budget <= 0 or not callable(getattr(vsp, "MirrorFeatureLines", None)):
        return empty
    try:
        raw = vsp.MirrorFeatureLines(gid)
    except Exception:
        return empty
    n_pts = len(raw) - (len(raw) % 2)
    if n_pts < 2:
        return empty
    arr = np.empty((n_pts, 3), dtype=np.float64)
    for i in range(n_pts):
        p = raw[i]
        arr[i, 0] = p.x()
        arr[i, 1] = p.y()
        arr[i, 2] = p.z()
    segs = arr.reshape(-1, 2, 3)
    finite_mask = np.all(np.isfinite(segs), axis=(1, 2))
    len_sq = np.sum((segs[:, 1, :] - segs[:, 0, :]) ** 2, axis=1)
    keep = finite_mask & (len_sq > 1e-12)
    segs = segs[keep]
    if segs.shape[0] > budget:
        segs = segs[:budget]
    return segs


def _extract_xsec_segments(gid: str, budget: int) -> np.ndarray:
    """Extract native U-station cross-section rings and key W curves (N, 2, 3) via GetUWTess01 + CompVecPnt01."""
    empty = np.zeros((0, 2, 3), dtype=np.float64)
    if budget <= 0:
        return empty
    if not (callable(getattr(vsp, "GetUWTess01", None)) and callable(getattr(vsp, "CompVecPnt01", None))):
        return empty
    try:
        n_surfs = int(vsp.GetTotalNumSurfs(gid))
    except Exception:
        return empty
    if n_surfs <= 0:
        return empty
    chunks: list[np.ndarray] = []
    used = 0
    for s_idx in range(n_surfs):
        if used >= budget:
            break
        try:
            u_tess, w_tess = vsp.GetUWTess01(gid, s_idx)
        except Exception:
            continue
        u_list = [float(u) for u in u_tess]
        w_list = [float(w) for w in w_tess]
        if len(u_list) < 2 or len(w_list) < 2:
            continue
        # Subsample dense U stations so rings remain crisp and fast (max ~20 rings per surface).
        u_step = max(1, len(u_list) // 18)
        u_indices = list(range(0, len(u_list), u_step))
        if (len(u_list) - 1) not in u_indices:
            u_indices.append(len(u_list) - 1)
        u_sub = [u_list[i] for i in u_indices]
        # Query all U-ring points in one CompVecPnt01 batch call per surface!
        u_query = []
        w_query = []
        for u_val in u_sub:
            u_query.extend([u_val] * len(w_list))
            w_query.extend(w_list)
        try:
            pts = vsp.CompVecPnt01(gid, s_idx, u_query, w_query)
        except Exception:
            continue
        nu, nw = len(u_sub), len(w_list)
        if len(pts) != nu * nw:
            continue
        grid = np.empty((nu, nw, 3), dtype=np.float64)
        for idx, p in enumerate(pts):
            r, c = divmod(idx, nw)
            grid[r, c, 0] = p.x()
            grid[r, c, 1] = p.y()
            grid[r, c, 2] = p.z()
        # U-rings (constant U along W)
        p0 = grid[:, :-1, :].reshape(-1, 3)
        p1 = grid[:, 1:, :].reshape(-1, 3)
        segs = np.stack([p0, p1], axis=1)
        # Plus 4 cardinal W longitudinal curves (0, 0.25, 0.5, 0.75) along U
        w_pick = sorted({0, nw // 4, nw // 2, (3 * nw) // 4, nw - 1})
        if nu >= 2 and w_pick:
            sub_g = grid[:, w_pick, :]
            lp0 = sub_g[:-1, :, :].reshape(-1, 3)
            lp1 = sub_g[1:, :, :].reshape(-1, 3)
            segs = np.concatenate([segs, np.stack([lp0, lp1], axis=1)], axis=0)
        finite_mask = np.all(np.isfinite(segs), axis=(1, 2))
        len_sq = np.sum((segs[:, 1, :] - segs[:, 0, :]) ** 2, axis=1)
        segs = segs[finite_mask & (len_sq > 1e-12)]
        rem = budget - used
        if segs.shape[0] > rem:
            segs = segs[:rem]
        if segs.shape[0] > 0:
            chunks.append(segs)
            used += int(segs.shape[0])
    return np.concatenate(chunks, axis=0) if chunks else empty


def _geom_set_membership(scratch_set: int) -> dict[str, list[str]]:
    """Map geom_id -> lowercase user set names (excluding temporary scratch_set)."""
    mapping: dict[str, list[str]] = {}
    first = int(getattr(vsp, "SET_FIRST_USER", 3))
    try:
        n_sets = int(vsp.GetNumSets())
    except Exception:
        return mapping
    for s_idx in range(first, n_sets):
        if s_idx == scratch_set:
            continue
        try:
            sname = str(vsp.GetSetName(s_idx) or "").strip()
            if not sname:
                continue
            members = list(vsp.GetGeomSetAtIndex(s_idx))
        except Exception:
            continue
        for gid in members:
            mapping.setdefault(gid, []).append(sname)
    return mapping


def _geom_polarity(gid: str) -> tuple[bool, bool]:
    """Return (is_all_negative, has_mixed_polarity) via GetGeomVSPSurfCfdType across all main surfaces."""
    cfd_neg = int(getattr(vsp, "CFD_NEGATIVE", 1))
    try:
        n_main = int(vsp.GetNumMainSurfs(gid))
        if n_main > 0:
            types = [int(vsp.GetGeomVSPSurfCfdType(gid, s)) for s in range(n_main)]
            all_neg = all(t == cfd_neg for t in types)
            any_neg = any(t == cfd_neg for t in types)
            return all_neg, (any_neg and not all_neg)
    except Exception:
        pass
    try:
        pid = vsp.FindParm(gid, "Negative_Volume_Flag", "Negative_Volume_Props")
        if pid and float(vsp.GetParmVal(pid)) > 0.5:
            return True, False
    except Exception:
        pass
    return False, False


def _native_surface_boxes(
    gid: str, fallback_min: np.ndarray, fallback_max: np.ndarray
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Read exact per-copy world AABBs from OpenVSP so symmetric copies never merge across Y=0."""
    boxes: list[tuple[np.ndarray, np.ndarray]] = []
    try:
        n_surfs = int(vsp.GetTotalNumSurfs(gid))
    except Exception:
        n_surfs = 0
    if n_surfs <= 0:
        return [(fallback_min, fallback_max)]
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


def extract_parts(
    workdir: Path,
    *,
    extract_features: bool = False,
    extract_xsecs: bool = False,
    exclude_geoms: list[str] | None = None,
    warnings_out: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[np.ndarray, np.ndarray]]]:
    """Export each non-excluded native geometry to triangulated meshes plus metadata, feature/XSec lines & controls."""
    all_geoms = list(vsp.FindGeoms())
    if not all_geoms:
        raise ValueError("No finite geometry to render")
    if len(all_geoms) > MAX_GEOMS:
        raise ValueError(f"Model exceeds render limit of {MAX_GEOMS} geometries")

    scratch_set = vsp.GetNumSets() - 1
    set_membership = _geom_set_membership(scratch_set)

    # Pre-filter exclude_geoms (by geometry name OR user Set name, case-insensitive) BEFORE OBJ export/budgets.
    active_geoms = all_geoms
    if isinstance(exclude_geoms, list) and exclude_geoms:
        excl_tokens = [str(item).strip().lower() for item in exclude_geoms if str(item).strip()]
        excl_set = set(excl_tokens)
        matched_tokens: set[str] = set()
        kept_geoms: list[str] = []
        for idx, gid in enumerate(all_geoms):
            g_name = (vsp.GetGeomName(gid) or "").strip() or f"Part {idx + 1}"
            g_name_lo = g_name.lower()
            g_sets_lo = {str(s).strip().lower() for s in set_membership.get(gid, ())}
            hit_name = g_name_lo in excl_set
            hit_sets = g_sets_lo & excl_set
            if hit_name or hit_sets:
                if hit_name:
                    matched_tokens.add(g_name_lo)
                matched_tokens.update(hit_sets)
            else:
                kept_geoms.append(gid)
        unmatched = [tok for tok in excl_tokens if tok not in matched_tokens]
        if unmatched and warnings_out is not None:
            warnings_out.append(f"exclude_geoms matched no geometry or set: {', '.join(unmatched)}.")
        if not kept_geoms:
            raise ValueError("All geometries were excluded by exclude_geoms; nothing remains to render.")
        active_geoms = kept_geoms

    for other in all_geoms:
        vsp.SetSetFlag(other, scratch_set, False)
    parts: list[dict[str, Any]] = []
    total_verts = 0
    feat_budget = MAX_LINE_SEGMENTS if extract_features else 0
    xsec_budget = MAX_LINE_SEGMENTS if extract_xsecs else 0

    for idx, gid in enumerate(active_geoms):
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
        try:
            raw_parent = str(vsp.GetGeomParent(gid) or "").strip()
            parent_id = "" if raw_parent in ("", "NONE") else raw_parent
        except Exception:
            parent_id = ""
        is_negative, has_mixed_polarity = _geom_polarity(gid)
        feat_segs = _extract_feature_segments(gid, feat_budget) if extract_features else np.zeros((0, 2, 3), dtype=np.float64)
        feat_budget = max(0, feat_budget - int(feat_segs.shape[0]))
        xsec_segs = _extract_xsec_segments(gid, xsec_budget) if extract_xsecs else np.zeros((0, 2, 3), dtype=np.float64)
        xsec_budget = max(0, xsec_budget - int(xsec_segs.shape[0]))
        v_min = verts.min(axis=0)
        v_max = verts.max(axis=0)
        parts.append({
            "geom_id": gid,
            "name": raw_name,
            "type": geom_type,
            "parent_id": parent_id,
            "sets": set_membership.get(gid, []),
            "is_negative": is_negative,
            "has_mixed_polarity": has_mixed_polarity,
            "verts": verts,
            "tris": tris,
            "min": v_min,
            "max": v_max,
            "surface_boxes": _native_surface_boxes(gid, v_min, v_max),
            "feature_segments": feat_segs,
            "xsec_segments": xsec_segs,
        })
    if not parts:
        raise ValueError("No finite geometry to render")
    controls = extract_control_segments([p["geom_id"] for p in parts])
    return parts, controls
