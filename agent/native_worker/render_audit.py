"""Deterministic native geometry audit (zero OpenVSP/PIL dependency).

Computes per-surface detached parts, strictly opposite-side lateral asymmetry,
fuselage overhangs, width ratios, and per-part bounds matching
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
