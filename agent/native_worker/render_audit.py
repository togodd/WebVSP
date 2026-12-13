"""Deterministic native geometry, seam, mesh-quality, and pure-mesh section-slice audits.

Zero OpenVSP/PIL dependency so every geometric audit can be tested and reused identically
against native sidecar meshes or synthetic test fixtures, matching
``web/frontend/src/viewport/renderEngineeringViews.ts`` field-for-field.
"""
from __future__ import annotations

import math
import re
from typing import Any

import numpy as np


def _round_n(val: float, digits: int = 3) -> float:
    return round(float(val), digits)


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


def _unsupported_gear(parts: list[dict[str, Any]], tolerance: float, contacts: list[set[int]]) -> list[dict[str, Any]]:
    """Per-surface airframe reachability, not just one GEAR-to-body contact."""
    def gear(p):
        return str(p.get("type")).lower() == "gear"

    if not any(gear(p) for p in parts):
        return []
    boxes = [(pid, index, box) for pid, p in enumerate(parts) if str(p.get("type")).lower() not in ("prop", "propeller")
             for index, box in enumerate(p.get("surface_boxes") or [(p["min"], p["max"])])]
    if len(boxes) > 512:
        return []
    anchor = max((i for i, (pid, _, _) in enumerate(boxes) if not gear(parts[pid])),
                 key=lambda i: boxes[i][2][1][0] - boxes[i][2][0][0], default=None)
    if anchor is None:
        return []
    supported = {anchor}
    pending = [anchor]
    while pending:
        parent, _, current = boxes[pending.pop()]
        for i, (pid, _, box) in enumerate(boxes):
            if pid != parent and pid not in contacts[parent]:
                continue
            if i not in supported and _box_gap_3d(*current, *box) <= tolerance:
                supported.add(i)
                pending.append(i)
    return [{"name": parts[pid]["name"], "surface": index,
             "min_gap_m": _round_n(min(_box_gap_3d(*box, *boxes[j][2]) for j in supported), 3)}
            for i, (pid, index, box) in enumerate(boxes) if gear(parts[pid]) and i not in supported][:6]


def compute_geometry_audit(
    parts: list[dict[str, Any]],
    overall_min: np.ndarray,
    overall_max: np.ndarray,
) -> dict[str, Any]:
    """Scale-aware deterministic geometry audit matching ``renderEngineeringViews.ts`` field-for-field."""
    detached_parts: list[dict[str, Any]] = []
    asymmetry_warnings: list[dict[str, Any]] = []
    envelope_overhangs: list[dict[str, Any]] = []
    width_ratios: dict[str, float] = {}

    l_ref = max(float(np.max(overall_max - overall_min)), 1e-6)
    gap_thresh = max(0.002 * l_ref, 0.01)
    overhang_thresh = max(0.002 * l_ref, 0.01)
    sym_center_tol = max(0.002 * l_ref, 0.02)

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
            if best_gap > gap_thresh:
                detached_parts.append({
                    "name": p["name"],
                    "min_gap_m": _round_n(best_gap, 3),
                    "nearest": nearest,
                })
        y_min = float(p["min"][1])
        y_max = float(p["max"][1])
        y_center = 0.5 * (y_min + y_max)
        if abs(y_center) > max(0.05, sym_center_tol) and (y_min > sym_center_tol or y_max < -sym_center_tol):
            has_mirror = False
            for j, o in enumerate(parts):
                if j == i:
                    continue
                o_ymin = float(o["min"][1])
                o_ymax = float(o["max"][1])
                o_yc = 0.5 * (o_ymin + o_ymax)
                on_opposite_side = (
                    (o_ymax < sym_center_tol and o_yc < -max(0.05, sym_center_tol))
                    if y_center > 0
                    else (o_ymin > -sym_center_tol and o_yc > max(0.05, sym_center_tol))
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
            float(b_min[1]) <= max(0.05, sym_center_tol) and float(b_max[1]) >= -max(0.05, sym_center_tol)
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
            if aft > overhang_thresh or fwd > overhang_thresh:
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
        "part_names": [p["name"] for p in parts[:24]],
        "scale_threshold_m": _round_n(gap_thresh, 4),
        "overall_bounds": {
            "min": [_round_n(overall_min[0], 3), _round_n(overall_min[1], 3), _round_n(overall_min[2], 3)],
            "max": [_round_n(overall_max[0], 3), _round_n(overall_max[1], 3), _round_n(overall_max[2], 3)],
        },
        "detached_parts": detached_parts[:12],
        "asymmetry_warnings": asymmetry_warnings[:12],
        "envelope_overhangs": envelope_overhangs[:12],
        "width_ratios": width_ratios,
        "part_bounds": [
            {
                "name": p["name"],
                "x": [_round_n(p["min"][0], 2), _round_n(p["max"][0], 2)],
                "y": [_round_n(p["min"][1], 2), _round_n(p["max"][1], 2)],
                "z": [_round_n(p["min"][2], 2), _round_n(p["max"][2], 2)],
            }
            for p in parts[:24]
        ],
    }


def compute_mesh_quality(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure-mesh triangle degeneracy and topological open/non-manifold edge counts (zero OpenVSP calls)."""
    total_tris = 0
    total_degen = 0
    total_open = 0
    total_non_manifold = 0
    flagged_parts: list[dict[str, Any]] = []

    for p in parts:
        verts = p["verts"]
        tris = p["tris"]
        n_t = int(tris.shape[0])
        if n_t == 0:
            continue
        total_tris += n_t
        v0 = verts[tris[:, 0]]
        v1 = verts[tris[:, 1]]
        v2 = verts[tris[:, 2]]
        areas = 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)
        n_degen = int(np.count_nonzero(areas < 1e-10))
        total_degen += n_degen

        # Weld coincident seam vertices at 1e-4 precision before undirected edge multiplicity counting.
        q = np.round(verts * 1e4).astype(np.int64)
        _, inv = np.unique(q, axis=0, return_inverse=True)
        wt = inv[tris]
        # Skip collapsed triangles where two welded vertices coincide.
        non_col = (wt[:, 0] != wt[:, 1]) & (wt[:, 1] != wt[:, 2]) & (wt[:, 0] != wt[:, 2])
        wt = wt[non_col]
        n_open = 0
        n_nm = 0
        if wt.shape[0] > 0:
            e01 = np.sort(wt[:, [0, 1]], axis=1)
            e12 = np.sort(wt[:, [1, 2]], axis=1)
            e20 = np.sort(wt[:, [2, 0]], axis=1)
            edges = np.vstack([e01, e12, e20])
            max_v = int(inv.max()) + 1
            keys = edges[:, 0].astype(np.int64) * max_v + edges[:, 1].astype(np.int64)
            _, counts = np.unique(keys, return_counts=True)
            n_open = int(np.count_nonzero(counts == 1))
            n_nm = int(np.count_nonzero(counts > 2))
        total_open += n_open
        total_non_manifold += n_nm
        if n_degen > 0 or n_open > 0 or n_nm > 0:
            flagged_parts.append({
                "name": p["name"],
                "triangles": n_t,
                "degenerate_triangles": n_degen,
                "open_edges": n_open,
                "non_manifold_edges": n_nm,
            })

    return {
        "total_triangles": total_tris,
        "degenerate_triangles": total_degen,
        "open_edges": total_open,
        "non_manifold_edges": total_non_manifold,
        "flagged_parts": flagged_parts[:12],
    }


def _select_overlap_tris(
    verts: np.ndarray,
    tris: np.ndarray,
    box_min: np.ndarray,
    box_max: np.ndarray,
    limit: int = 512,
) -> np.ndarray:
    """Return (K, 3, 3) triangle vertices whose triangle AABB intersects [box_min, box_max]."""
    if tris.shape[0] == 0:
        return np.zeros((0, 3, 3), dtype=np.float64)
    tri_v = verts[tris]  # (T, 3, 3)
    t_min = tri_v.min(axis=1)
    t_max = tri_v.max(axis=1)
    mask = np.all(t_min <= box_max, axis=1) & np.all(t_max >= box_min, axis=1)
    hits = tri_v[mask]
    if hits.shape[0] > limit:
        idx = np.linspace(0, hits.shape[0] - 1, limit, dtype=np.int32)
        hits = hits[idx]
    return hits


def _segments_intersect_tris_batch(
    p0: np.ndarray,
    p1: np.ndarray,
    tv0: np.ndarray,
    tv1: np.ndarray,
    tv2: np.ndarray,
) -> bool:
    """Vectorized paired Moller-Trumbore segment [p0, p1] vs triangle (tv0, tv1, tv2)."""
    if p0.shape[0] == 0:
        return False
    d = p1 - p0
    e1 = tv1 - tv0
    e2 = tv2 - tv0
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    valid = np.abs(det) > 1e-12
    if not np.any(valid):
        return False
    p0, d, tv0, e1, e2, h, det = (
        p0[valid], d[valid], tv0[valid], e1[valid], e2[valid], h[valid], det[valid],
    )
    inv_det = 1.0 / det
    s = p0 - tv0
    u = np.einsum("ij,ij->i", s, h) * inv_det
    m = (u >= -1e-7) & (u <= 1.0 + 1e-7)
    if not np.any(m):
        return False
    s, d, e1, e2, inv_det, u = s[m], d[m], e1[m], e2[m], inv_det[m], u[m]
    q = np.cross(s, e1)
    v = np.einsum("ij,ij->i", d, q) * inv_det
    m2 = (v >= -1e-7) & ((u + v) <= 1.0 + 1e-7)
    if not np.any(m2):
        return False
    t = np.einsum("ij,ij->i", e2[m2], q[m2]) * inv_det[m2]
    return bool(np.any((t >= -1e-7) & (t <= 1.0 + 1e-7)))


def _tris_intersect(ta: np.ndarray, tb: np.ndarray) -> bool:
    """Detect whether any triangle in ta (Na,3,3) intersects any triangle in tb (Nb,3,3)."""
    if ta.shape[0] == 0 or tb.shape[0] == 0:
        return False
    a_min = ta.min(axis=1)
    a_max = ta.max(axis=1)
    b_min = tb.min(axis=1)
    b_max = tb.max(axis=1)
    ov = np.all(a_min[:, None, :] <= b_max[None, :, :], axis=2) & np.all(a_max[:, None, :] >= b_min[None, :, :], axis=2)
    ia, ib = np.nonzero(ov)
    if ia.size == 0:
        return False
    if ia.size > 24_000:
        pick = np.linspace(0, ia.size - 1, 24_000, dtype=np.int32)
        ia, ib = ia[pick], ib[pick]
    a_sub = ta[ia]
    b_sub = tb[ib]
    # Test all 3 edges of A against B, and all 3 edges of B against A.
    for e_s, e_e in ((0, 1), (1, 2), (2, 0)):
        if _segments_intersect_tris_batch(a_sub[:, e_s, :], a_sub[:, e_e, :], b_sub[:, 0, :], b_sub[:, 1, :], b_sub[:, 2, :]):
            return True
    for e_s, e_e in ((0, 1), (1, 2), (2, 0)):
        if _segments_intersect_tris_batch(b_sub[:, e_s, :], b_sub[:, e_e, :], a_sub[:, 0, :], a_sub[:, 1, :], a_sub[:, 2, :]):
            return True
    return False


def _point_inside_mesh(pt: np.ndarray, verts: np.ndarray, tris: np.ndarray) -> bool:
    """Even-odd +X perturbed ray parity test against all mesh triangles."""
    if tris.shape[0] == 0:
        return False
    tri_v = verts[tris]
    # Slightly irrational direction avoids axis-aligned mesh edge/vertex hits.
    d = np.array([1.0, 1.3729e-5, 2.9173e-5], dtype=np.float64)
    v0, v1, v2 = tri_v[:, 0, :], tri_v[:, 1, :], tri_v[:, 2, :]
    e1 = v1 - v0
    e2 = v2 - v0
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    valid = np.abs(det) > 1e-12
    if not np.any(valid):
        return False
    v0, e1, e2, h, det = v0[valid], e1[valid], e2[valid], h[valid], det[valid]
    inv_det = 1.0 / det
    s = pt[None, :] - v0
    u = np.einsum("ij,ij->i", s, h) * inv_det
    m = (u >= 0.0) & (u <= 1.0)
    if not np.any(m):
        return False
    s, e1, e2, inv_det, u = s[m], e1[m], e2[m], inv_det[m], u[m]
    q = np.cross(s, e1)
    v = np.einsum("j,ij->i", d, q) * inv_det
    m2 = (v >= 0.0) & ((u + v) <= 1.0)
    if not np.any(m2):
        return False
    t = np.einsum("ij,ij->i", e2[m2], q[m2]) * inv_det[m2]
    hits = int(np.count_nonzero(t > 1e-9))
    return (hits % 2) == 1


def _min_points_to_tris_dist(pts: np.ndarray, tri_v: np.ndarray) -> float:
    """Exact minimum Euclidean distance from points (P,3) to triangles (T,3,3) via Ericson Voronoi regions."""
    if pts.shape[0] == 0 or tri_v.shape[0] == 0:
        return float("inf")
    if pts.shape[0] > 128:
        pts = pts[np.linspace(0, pts.shape[0] - 1, 128, dtype=np.int32)]
    a = tri_v[:, 0, :]  # (T, 3)
    b = tri_v[:, 1, :]
    c = tri_v[:, 2, :]
    ab = b - a
    ac = c - a
    best_sq = float("inf")
    # Broadcast in chunks of 32 points to keep peak memory tiny.
    for start in range(0, pts.shape[0], 32):
        p = pts[start : start + 32, None, :]  # (C, 1, 3)
        ap = p - a[None, :, :]  # (C, T, 3)
        d1 = np.einsum("ijk,jk->ij", ap, ab)
        d2 = np.einsum("ijk,jk->ij", ap, ac)

        bp = p - b[None, :, :]
        d3 = np.einsum("ijk,jk->ij", bp, ab)
        d4 = np.einsum("ijk,jk->ij", bp, ac)

        cp = p - c[None, :, :]
        d5 = np.einsum("ijk,jk->ij", cp, ab)
        d6 = np.einsum("ijk,jk->ij", cp, ac)

        vc = d1 * d4 - d3 * d2
        vb = d5 * d2 - d1 * d6
        va = d3 * d6 - d5 * d4

        # Start with face interior projection, then overwrite Voronoi vertex/edge regions cleanly.
        denom_face = va + vb + vc
        safe_face = np.where(np.abs(denom_face) > 1e-18, denom_face, 1.0)
        wf_v = vb / safe_face
        wf_w = vc / safe_face
        closest = a[None, :, :] + wf_v[:, :, None] * ab[None, :, :] + wf_w[:, :, None] * ac[None, :, :]

        # Edge BC
        m_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
        if np.any(m_bc):
            bc_den = (d4 - d3) + (d5 - d6)
            w_bc = (d4 - d3) / np.where(np.abs(bc_den) > 1e-18, bc_den, 1.0)
            p_bc = b[None, :, :] + w_bc[:, :, None] * (c - b)[None, :, :]
            closest = np.where(m_bc[:, :, None], p_bc, closest)
        # Edge AC
        m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
        if np.any(m_ac):
            ac_den = d2 - d6
            w_ac = d2 / np.where(np.abs(ac_den) > 1e-18, ac_den, 1.0)
            p_ac = a[None, :, :] + w_ac[:, :, None] * ac[None, :, :]
            closest = np.where(m_ac[:, :, None], p_ac, closest)
        # Edge AB
        m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
        if np.any(m_ab):
            ab_den = d1 - d3
            v_ab = d1 / np.where(np.abs(ab_den) > 1e-18, ab_den, 1.0)
            p_ab = a[None, :, :] + v_ab[:, :, None] * ab[None, :, :]
            closest = np.where(m_ab[:, :, None], p_ab, closest)
        # Vertex C
        m_c = (d6 >= 0.0) & (d5 <= d6)
        if np.any(m_c):
            closest = np.where(m_c[:, :, None], c[None, :, :], closest)
        # Vertex B
        m_b = (d3 >= 0.0) & (d4 <= d3)
        if np.any(m_b):
            closest = np.where(m_b[:, :, None], b[None, :, :], closest)
        # Vertex A
        m_a = (d1 <= 0.0) & (d2 <= 0.0)
        if np.any(m_a):
            closest = np.where(m_a[:, :, None], a[None, :, :], closest)

        diff = p - closest
        d2_min = float(np.min(np.einsum("ijk,ijk->ij", diff, diff)))
        if d2_min < best_sq:
            best_sq = d2_min
            if best_sq <= 1e-16:
                return 0.0
    return math.sqrt(max(0.0, best_sq))


def compute_seam_audit(
    parts: list[dict[str, Any]],
    overall_min: np.ndarray,
    overall_max: np.ndarray,
) -> dict[str, Any]:
    """Pure-mesh triangle-intersection, containment & point-to-triangle surface proximity audit."""
    l_ref = max(float(np.max(overall_max - overall_min)), 1e-6)
    contact_tol = max(0.002 * l_ref, 0.01)
    float_tol = max(0.005 * l_ref, 0.02)
    near_aabb = max(0.03 * l_ref, 0.15)

    by_gid = {str(p.get("geom_id") or ""): i for i, p in enumerate(parts) if p.get("geom_id")}
    pairs_out: list[dict[str, Any]] = []
    floating_seams: list[dict[str, Any]] = []

    n = len(parts)
    contacts: list[set[int]] = [set() for _ in parts]
    # Track connected assemblies by index before trimming the pair receipt.
    group = [-1 if str(p.get('type')).lower() in ('prop', 'propeller') else i for i, p in enumerate(parts)]
    for i in range(n):
        pi = parts[i]
        pi_boxes = pi.get("surface_boxes") or [(pi["min"], pi["max"])]
        for j in range(i + 1, n):
            pj = parts[j]
            is_pc = (
                (pi.get("parent_id") and by_gid.get(str(pi.get("parent_id"))) == j)
                or (pj.get("parent_id") and by_gid.get(str(pj.get("parent_id"))) == i)
            )
            pj_boxes = pj.get("surface_boxes") or [(pj["min"], pj["max"])]
            aabb_gap = _part_gap_3d(pi_boxes, pj_boxes)
            if not is_pc and aabb_gap > near_aabb:
                continue
            va_all, ta_all = pi["verts"], pi["tris"]
            vb_all, tb_all = pj["verts"], pj["tris"]
            if va_all.shape[0] == 0 or vb_all.shape[0] == 0 or ta_all.shape[0] == 0 or tb_all.shape[0] == 0:
                continue

            # Overlap/proximity box expanded to guarantee facing faces on both parts are included.
            pad = max(aabb_gap, 0.0) + float_tol + 1e-4
            ov_min = np.maximum(pi["min"], pj["min"]) - pad
            ov_max = np.minimum(pi["max"], pj["max"]) + pad
            ta_ov = _select_overlap_tris(va_all, ta_all, ov_min, ov_max, limit=512)
            tb_ov = _select_overlap_tris(vb_all, tb_all, ov_min, ov_max, limit=512)
            if ta_ov.shape[0] == 0:
                ta_ov = va_all[ta_all[: min(256, ta_all.shape[0])]]
            if tb_ov.shape[0] == 0:
                tb_ov = vb_all[tb_all[: min(256, tb_all.shape[0])]]

            aabb_overlaps = aabb_gap <= contact_tol
            contact_kind: str | None = None
            if aabb_overlaps and _tris_intersect(ta_ov, tb_ov):
                min_surf_dist = 0.0
                contact_kind = "intersecting"
            elif (
                aabb_gap <= 1e-9
                and np.all(pi["min"] >= pj["min"] - 1e-6)
                and np.all(pi["max"] <= pj["max"] + 1e-6)
                and _point_inside_mesh(va_all[0], vb_all, tb_all)
            ):
                min_surf_dist = 0.0
                contact_kind = "enclosed"
            elif (
                aabb_gap <= 1e-9
                and np.all(pj["min"] >= pi["min"] - 1e-6)
                and np.all(pj["max"] <= pi["max"] + 1e-6)
                and _point_inside_mesh(vb_all[0], va_all, ta_all)
            ):
                min_surf_dist = 0.0
                contact_kind = "enclosed"
            else:
                pts_a = ta_ov.reshape(-1, 3)
                pts_b = tb_ov.reshape(-1, 3)
                d_ab = _min_points_to_tris_dist(pts_a, tb_ov)
                d_ba = _min_points_to_tris_dist(pts_b, ta_ov)
                min_surf_dist = min(d_ab, d_ba)

            if aabb_overlaps and min_surf_dist <= contact_tol and min(group[i], group[j]) >= 0:
                contacts[i].add(j)
                contacts[j].add(i)
                if group[i] != group[j]:
                    group = [group[i] if k == group[j] else k for k in group]
            if aabb_overlaps and min_surf_dist > float_tol:
                status = "floating_seam"
            elif min_surf_dist <= float_tol:
                status = "contact"
            else:
                status = "near"
            entry = {
                "part_a": pi["name"],
                "part_b": pj["name"],
                "relation": "parent_child" if is_pc else "adjacent",
                "aabb_gap": _round_n(aabb_gap, 4),
                "min_surface_gap": _round_n(min_surf_dist, 4),
                "status": status,
                **({"contact_kind": contact_kind} if contact_kind else {}),
            }
            pairs_out.append(entry)
            if status == "floating_seam":
                floating_seams.append(entry)

    contact_neighbors: dict[str, set[str]] = {}
    for entry in pairs_out:
        if entry["status"] == "contact":
            contact_neighbors.setdefault(entry["part_a"], set()).add(entry["part_b"])
            contact_neighbors.setdefault(entry["part_b"], set()).add(entry["part_a"])

    # Two separate adjacent parts (e.g. MainWing & HTail) that both already contact a common
    # parent/fuselage body are distinct attached surfaces, not a floating seam between each other.
    floating_seams = []
    for entry in pairs_out:
        if entry["status"] == "floating_seam":
            if entry["relation"] == "adjacent":
                na = contact_neighbors.get(entry["part_a"], set())
                nb = contact_neighbors.get(entry["part_b"], set())
                if na & nb:
                    entry["status"] = "near"
                    continue
            floating_seams.append(entry)

    pairs_out.sort(key=lambda r: (0 if r["status"] == "floating_seam" else 1, r["min_surface_gap"]))
    unsupported = _unsupported_gear(parts, contact_tol, contacts)
    return {
        **({"unsupported_gear": unsupported} if unsupported else {}),
        "assembly_groups": [[p["name"] for i, p in enumerate(parts) if group[i] == k] for k in dict.fromkeys(group) if k >= 0],
        "evaluated_pairs": len(pairs_out),
        "floating_seam_count": len(floating_seams),
        "floating_seams": floating_seams[:8],
        "pairs": pairs_out[:16],
        "scope": "Sampled mesh intersection, containment & proximity. Assembly groups exclude propellers and use the geometry gap tolerance.",
    }


def _slice_triangles_at_x(verts: np.ndarray, tris: np.ndarray, x_plane: float) -> np.ndarray:
    """Vectorized triangle intersection with plane X = x_plane -> (K, 2, 2) array of (y, z) segments."""
    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    d0 = v0[:, 0] - x_plane
    d1 = v1[:, 0] - x_plane
    d2 = v2[:, 0] - x_plane
    # Tiny deterministic nudge eliminates exact coplanar vertex ambiguity without distorting area.
    eps = 1e-11
    d0 = np.where(d0 == 0.0, eps, d0)
    d1 = np.where(d1 == 0.0, eps, d1)
    d2 = np.where(d2 == 0.0, eps, d2)

    s0 = d0 > 0.0
    s1 = d1 > 0.0
    s2 = d2 > 0.0
    straddle = ~((s0 == s1) & (s1 == s2))
    if not np.any(straddle):
        return np.zeros((0, 2, 2), dtype=np.float64)

    v0, v1, v2 = v0[straddle], v1[straddle], v2[straddle]
    d0, d1, d2 = d0[straddle], d1[straddle], d2[straddle]
    s0, s1, s2 = s0[straddle], s1[straddle], s2[straddle]

    # Identify the lone vertex on one side of the plane; the two crossing edges share it.
    alone0 = (s0 != s1) & (s0 != s2)
    alone1 = (s1 != s0) & (s1 != s2)

    va = np.where(alone0[:, None], v0, np.where(alone1[:, None], v1, v2))
    da = np.where(alone0, d0, np.where(alone1, d1, d2))
    vb = np.where(alone0[:, None], v1, np.where(alone1[:, None], v2, v0))
    db = np.where(alone0, d1, np.where(alone1, d2, d0))
    vc = np.where(alone0[:, None], v2, np.where(alone1[:, None], v0, v1))
    dc = np.where(alone0, d2, np.where(alone1, d0, d1))

    tab = da / (da - db)
    tac = da / (da - dc)
    pab = va[:, 1:3] + tab[:, None] * (vb[:, 1:3] - va[:, 1:3])
    pac = va[:, 1:3] + tac[:, None] * (vc[:, 1:3] - va[:, 1:3])
    return np.stack([pab, pac], axis=1)


def sample_top_surface(parts: list[dict], low: np.ndarray, high: np.ndarray) -> dict | None:
    """Match sampleTopSurface: sample the upper envelope, not a solid union or a tangency test."""
    nx, ny = 64, 192
    dx, dy = (high[0] - low[0]) / nx, (high[1] - low[1]) / ny
    if dx <= 0 or dy <= 0 or len(parts) > 24 or any(p.get('is_negative') or p.get('has_mixed_polarity') for p in parts):
        return None
    ys = low[1] + (np.arange(ny) + 0.5) * dy
    exposure = [{'name': p['name'], 'projected': 0, 'visible': 0, 'left': 0, 'right': 0} for p in parts]
    heights = np.full((nx, ny), -np.inf)
    owners = np.full((nx, ny), -1, dtype=int)
    budget = 2_000_000
    for i in range(nx):
        x = low[0] + (i + 0.5) * dx
        depth, owner = heights[i], owners[i]
        for idx, p in enumerate(parts):
            if not p['min'][0] <= x <= p['max'][0]:
                continue
            segs = _slice_triangles_at_x(p['verts'], p['tris'], x)
            y0, z0 = segs[:, 0].T
            y1, z1 = segs[:, 1].T
            starts = np.searchsorted(ys, np.minimum(y0, y1))
            counts = np.searchsorted(ys, np.maximum(y0, y1)) - starts
            total = int(counts.sum())
            budget -= total
            if budget < 0:
                return None
            if not total:
                continue
            # Expand only actual segment/grid intersections, not a segments × grid array.
            rows = np.repeat(np.arange(len(segs)), counts)
            cols = np.arange(total) + (starts + counts - np.cumsum(counts))[rows]
            t = (ys[cols] - y0[rows]) / (y1[rows] - y0[rows])
            local = np.full(ny, -np.inf)
            np.maximum.at(local, cols, z0[rows] + t * (z1[rows] - z0[rows]))
            exposure[idx]['projected'] += int(np.isfinite(local).sum())
            owner[local == depth] = -1
            owner[local > depth] = idx
            np.maximum(depth, local, out=depth)
        for j in np.flatnonzero(owner >= 0):
            a = int(owner[j])
            exposure[a]['visible'] += 1
            exposure[a]['left' if ys[j] < 0 else 'right'] += 1

    boundaries = []
    for axis, ids, z, pitch in (('x', owners.T, heights.T, dx), ('y', owners, heights, dy)):
        a, b = ids[:, 1:-2], ids[:, 2:-1]
        resolved = (a >= 0) & (b >= 0) & (a != b) & (ids[:, :-3] == a) & (ids[:, 3:] == b)
        joins: dict[tuple[int, int], list[float]] = {}
        jumps: dict[tuple[int, int], int] = {}
        for i, j in np.argwhere(resolved):
            pair = (min(a[i, j], b[i, j]), max(a[i, j], b[i, j]))
            angles = joins.setdefault(pair, [])
            if abs(z[i, j + 2] - z[i, j + 1]) > pitch:
                jumps[pair] = jumps.get(pair, 0) + 1
                continue
            delta = math.atan2(z[i, j + 1] - z[i, j], pitch) - math.atan2(z[i, j + 3] - z[i, j + 2], pitch)
            angles.append(abs(math.degrees(delta)))
        for pair, angles in joins.items():
            count = jumps.get(pair, 0)
            if len(angles) + count >= 4:
                p90 = _round_n(sorted(angles)[math.ceil(0.9 * len(angles)) - 1], 1) if len(angles) >= 4 else None
                boundaries.append({'parts': [parts[k]['name'] for k in pair], 'axis': axis,
                                   'samples': len(angles), 'jumps': count, 'p90_slope_change_deg': p90})
    boundaries.sort(key=lambda row: -(row['samples'] + row['jumps']))
    return {'nx': nx, 'ny': ny, 'exposure': exposure, 'boundaries': boundaries[:16]}


def _scanline_even_odd_fill(
    segs: np.ndarray,
    y_min: float,
    dy: float,
    z_min: float,
    dz: float,
    grid_res: int,
) -> tuple[np.ndarray, bool]:
    """Rasterize 2D (y, z) segments via exact scanline even-odd parity without infinite open-contour leaks."""
    mask = np.zeros((grid_res, grid_res), dtype=bool)
    if segs.shape[0] == 0:
        return mask, False
    y0, z0 = segs[:, 0, 0], segs[:, 0, 1]
    y1, z1 = segs[:, 1, 0], segs[:, 1, 1]
    # Keep strictly non-horizontal segments
    non_horiz = np.abs(z1 - z0) > 1e-12
    if not np.any(non_horiz):
        return mask, False
    y0, z0, y1, z1 = y0[non_horiz], z0[non_horiz], y1[non_horiz], z1[non_horiz]
    # Normalize each segment so z_lo < z_hi
    swap = z0 > z1
    z_lo = np.where(swap, z1, z0)
    z_hi = np.where(swap, z0, z1)
    y_lo = np.where(swap, y1, y0)
    y_hi = np.where(swap, y0, y1)
    inv_dz_seg = 1.0 / (z_hi - z_lo)

    r_lo = np.clip(np.ceil((z_lo - z_min) / dz - 0.5).astype(np.int32), 0, grid_res)
    r_hi = np.clip(np.ceil((z_hi - z_min) / dz - 0.5).astype(np.int32), 0, grid_res)
    active = r_hi > r_lo
    if not np.any(active):
        return mask, False

    z_centers = z_min + (np.arange(grid_res, dtype=np.float64) + 0.5) * dz
    inv_dy = 1.0 / dy
    open_detected = False

    # Build active-row range bounds for fast row iteration
    min_row = int(r_lo[active].min())
    max_row = int(r_hi[active].max())
    z_lo_a = z_lo[active]
    y_lo_a = y_lo[active]
    y_hi_a = y_hi[active]
    inv_dz_a = inv_dz_seg[active]
    r_lo_a = r_lo[active]
    r_hi_a = r_hi[active]

    for row in range(min_row, max_row):
        hit = (r_lo_a <= row) & (row < r_hi_a)
        if not np.any(hit):
            continue
        zr = z_centers[row]
        t = (zr - z_lo_a[hit]) * inv_dz_a[hit]
        ys = y_lo_a[hit] + t * (y_hi_a[hit] - y_lo_a[hit])
        ys.sort()
        n_cross = ys.size
        if n_cross % 2 != 0:
            open_detected = True
        # Pair strictly consecutive [y0, y1], [y2, y3] ... so odd crossings NEVER fill to infinity!
        pair_count = n_cross // 2
        if pair_count == 0:
            continue
        c0 = np.clip(np.floor((ys[0 : 2 * pair_count : 2] - y_min) * inv_dy).astype(np.int32), 0, grid_res)
        c1 = np.clip(np.ceil((ys[1 : 2 * pair_count : 2] - y_min) * inv_dy).astype(np.int32), 0, grid_res)
        for a, b in zip(c0.tolist(), c1.tolist(), strict=False):
            if b > a:
                mask[row, a:b] = True
    return mask, open_detected


def compute_section_slices(
    parts: list[dict[str, Any]],
    *,
    n_stations: int = 32,
    grid_res: int = 512,
    area_ruling_ref: str = "none",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pure-mesh N-station anisotropic 512x512 scanline union-minus-negative A(x) + Sears-Haack reference.

    Returns ``(slice_audit, slice_plot_data)``.
    """
    overall_min = np.min(np.vstack([p["min"] for p in parts]), axis=0)
    overall_max = np.max(np.vstack([p["max"] for p in parts]), axis=0)
    x_min = float(overall_min[0])
    x_max = float(overall_max[0])
    length = x_max - x_min

    mixed_parts = [p["name"] for p in parts if p.get("has_mixed_polarity")]
    if not math.isfinite(length) or length <= 1e-9:
        empty_audit: dict[str, Any] = {
            "station_count": 0,
            "length": 0.0,
            "volume_est": 0.0,
            "max_area": 0.0,
            "max_step_jump_ratio": 0.0,
            "open_slice_stations": [],
            "internal_zero_gaps": [],
            **({"sears_haack": None} if area_ruling_ref == "sears_haack" else {}),
            **({"mixed_polarity_parts": mixed_parts} if mixed_parts else {}),
        }
        return empty_audit, {"xs": [], "areas": [], "sh_areas": None, "stations": [], "x_min": x_min, "x_max": x_max}

    xs = [x_min + (k + 0.5) / n_stations * length for k in range(n_stations)]
    areas: list[float] = []
    open_stations: list[float] = []
    station_plots: list[dict[str, Any]] = []

    for x_pos in xs:
        part_segs: list[tuple[int, bool, np.ndarray]] = []
        all_pts_list: list[np.ndarray] = []
        for p_idx, p in enumerate(parts):
            if float(p["min"][0]) > x_pos or float(p["max"][0]) < x_pos:
                continue
            segs = _slice_triangles_at_x(p["verts"], p["tris"], x_pos)
            if segs.shape[0] > 0:
                is_neg = bool(p.get("is_negative"))
                part_segs.append((p_idx, is_neg, segs))
                all_pts_list.append(segs.reshape(-1, 2))
        if not all_pts_list:
            areas.append(0.0)
            station_plots.append({"x": x_pos, "area": 0.0, "segments": []})
            continue
        all_pts = np.vstack(all_pts_list)
        y_lo = float(all_pts[:, 0].min())
        y_hi = float(all_pts[:, 0].max())
        z_lo = float(all_pts[:, 1].min())
        z_hi = float(all_pts[:, 1].max())
        span_y = y_hi - y_lo
        span_z = z_hi - z_lo
        if span_y <= 1e-12 or span_z <= 1e-12:
            areas.append(0.0)
            if span_y > 1e-12 or span_z > 1e-12:
                open_stations.append(_round_n(x_pos, 3))
            station_plots.append({"x": x_pos, "area": 0.0, "segments": [(p_i, is_n, s) for p_i, is_n, s in part_segs]})
            continue
        # Tight per-station anisotropic viewport (2% pad) mapped onto 512x512 -> resolves thin wingtips!
        pad_y = 0.02 * span_y
        pad_z = 0.02 * span_z
        vy0, vy1 = y_lo - pad_y, y_hi + pad_y
        vz0, vz1 = z_lo - pad_z, z_hi + pad_z
        dy = (vy1 - vy0) / grid_res
        dz = (vz1 - vz0) / grid_res
        pos_mask = np.zeros((grid_res, grid_res), dtype=bool)
        neg_mask = np.zeros((grid_res, grid_res), dtype=bool)
        st_open = False
        for _, is_neg, segs in part_segs:
            pmask, was_open = _scanline_even_odd_fill(segs, vy0, dy, vz0, dz, grid_res)
            if was_open:
                st_open = True
            if is_neg:
                neg_mask |= pmask
            else:
                pos_mask |= pmask
        net_mask = pos_mask & (~neg_mask)
        area_k = float(np.count_nonzero(net_mask)) * dy * dz
        areas.append(area_k)
        if st_open:
            open_stations.append(_round_n(x_pos, 3))
        station_plots.append({"x": x_pos, "area": area_k, "segments": part_segs})

    # Trapezoidal volume integration with zero end boundaries at x_min and x_max.
    x_full = [x_min, *xs, x_max]
    a_full = [0.0, *areas, 0.0]
    volume = float(sum(0.5 * (a_full[i] + a_full[i + 1]) * (x_full[i + 1] - x_full[i]) for i in range(len(x_full) - 1)))
    max_area = max(areas) if areas else 0.0
    max_area_x = xs[areas.index(max_area)] if areas and max_area > 0 else x_min

    # Detect abrupt step jumps & internal zero-area gaps.
    max_step_ratio = 0.0
    max_step_x = None
    if max_area > 1e-12:
        for k in range(len(areas) - 1):
            step = abs(areas[k + 1] - areas[k]) / max_area
            if step > max_step_ratio:
                max_step_ratio = step
                max_step_x = 0.5 * (xs[k] + xs[k + 1])

    nz_indices = [k for k, a in enumerate(areas) if a > 1e-9]
    internal_zero_gaps: list[float] = []
    if len(nz_indices) >= 2:
        for k in range(nz_indices[0] + 1, nz_indices[-1]):
            if areas[k] <= 1e-9:
                internal_zero_gaps.append(_round_n(xs[k], 3))

    # Optional closed-form Sears-Haack ideal reference envelope for transonic/supersonic area ruling.
    sh_areas: list[float] | None = None
    sh_summary: dict[str, Any] | None = None
    if area_ruling_ref == "sears_haack":
        if length > 1e-9 and volume > 1e-12:
            sh_areas = []
            coeff = (16.0 * volume) / (3.0 * math.pi * length)
            for x_pos in xs:
                xi = max(-1.0, min(1.0, 2.0 * (x_pos - x_min) / length - 1.0))
                sh_areas.append(coeff * ((1.0 - xi * xi) ** 1.5))
            a_arr = np.asarray(areas, dtype=np.float64)
            s_arr = np.asarray(sh_areas, dtype=np.float64)
            denom = float(np.linalg.norm(s_arr))
            l2_rel = float(np.linalg.norm(a_arr - s_arr) / denom) if denom > 1e-12 else 0.0
            dev = a_arr - s_arr
            peak_idx = int(np.argmax(np.abs(dev)))
            peak_sh = max(float(s_arr.max()), 1e-12)
            sh_summary = {
                "sears_haack_l2_rel_err": _round_n(l2_rel, 4),
                "peak_dev_x": _round_n(xs[peak_idx], 3),
                "peak_dev_ratio": _round_n(float(dev[peak_idx]) / peak_sh, 4),
                "sh_max_area": _round_n(float(s_arr.max()), 4),
                "note": (
                    "Closed-form Sears-Haack assumes A(x_max)=0; flow-through jet nozzles have finite "
                    "exit streamtube area near x_max—do not over-pinch the nozzle to chase zero area."
                ),
            }
        else:
            sh_summary = None

    slice_audit: dict[str, Any] = {
        "station_count": n_stations,
        "length": _round_n(length, 3),
        "volume_est": _round_n(volume, 4),
        "max_area": _round_n(max_area, 4),
        "max_area_x": _round_n(max_area_x, 3),
        "max_step_jump_ratio": _round_n(max_step_ratio, 4),
        **({"max_step_x": _round_n(max_step_x, 3)} if max_step_x is not None else {}),
        "open_slice_stations": open_stations[:12],
        "internal_zero_gaps": internal_zero_gaps[:8],
        **({"sears_haack": sh_summary} if area_ruling_ref == "sears_haack" else {}),
        **({
            "mixed_polarity_parts": mixed_parts,
            "mixed_polarity_hint": (
                "Mixed positive+negative GeomEngine parts cannot split inner/outer faces in OBJ; "
                "prefer closed STACK_LOOP or separate positive nacelle + *_NEG_ONLY cutter."
            ),
        } if mixed_parts else {}),
    }
    plot_data = {
        "xs": xs,
        "areas": areas,
        "sh_areas": sh_areas,
        "stations": station_plots,
        "x_min": x_min,
        "x_max": x_max,
        "volume": volume,
        "max_area": max_area,
        "sears_haack": sh_summary,
    }
    return slice_audit, plot_data
