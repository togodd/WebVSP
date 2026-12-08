"""MIL-F-8785C modal metrics, eigenvalue grouping, flying-quality ratings, and control trim envelope."""
from __future__ import annotations

from math import degrees, isfinite, log, pi
from typing import Any

import numpy as np

from .sizing import G


def is_finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(float(v))


def mode_metrics(lam: complex) -> dict[str, Any]:
    re, im = float(lam.real), float(lam.imag)
    wn = float(abs(lam))
    zeta = (-re / wn) if wn > 1e-12 else 0.0
    period = (2.0 * pi / abs(im)) if abs(im) > 1e-9 else None
    t_half = (log(2.0) / abs(re)) if re < -1e-9 else None
    t_double = (log(2.0) / re) if re > 1e-9 else None
    return {
        "eigenvalue": [round(re, 5), round(im, 5)],
        "omega_n_rad_s": round(wn, 5),
        "zeta": round(zeta, 5),
        "period_s": round(period, 3) if period is not None else None,
        "t_half_s": round(t_half, 3) if t_half is not None else None,
        "t_double_s": round(t_double, 3) if t_double is not None else None,
        "stable": re < 0.0,
    }


def real_pair_metrics(r1: float, r2: float) -> dict[str, Any]:
    """2nd-order modal metrics for a pair of real roots (overdamped or statically divergent)."""
    lo, hi = (r1, r2) if r1 <= r2 else (r2, r1)
    stable = lo < 0.0 and hi < 0.0
    governing = hi
    prod = abs(r1 * r2)
    wn = float(np.sqrt(prod)) if prod > 0.0 else 0.0
    if stable and wn > 1e-12:
        zeta = -(r1 + r2) / (2.0 * wn)
    elif wn > 1e-12:
        zeta = -governing / max(abs(governing), wn)
    else:
        zeta = 0.0
    t_half = (log(2.0) / abs(governing)) if (stable and governing < -1e-9) else None
    t_double = (log(2.0) / governing) if governing > 1e-9 else None
    return {
        "eigenvalue": [round(float(governing), 5), 0.0],
        "roots": [[round(float(r1), 5), 0.0], [round(float(r2), 5), 0.0]],
        "omega_n_rad_s": round(wn, 5),
        "zeta": round(float(zeta), 5),
        "period_s": None,
        "t_half_s": round(t_half, 3) if t_half is not None else None,
        "t_double_s": round(t_double, 3) if t_double is not None else None,
        "stable": stable,
    }


def group_eigenvalues(evals: np.ndarray) -> tuple[list[complex], list[float]]:
    """Separate eigenvalues into deduplicated upper-half-plane conjugate pairs and real roots."""
    complex_pairs: list[complex] = []
    real_roots: list[float] = []
    used = [False] * len(evals)
    vals = [complex(z) for z in evals]
    for i, z in enumerate(vals):
        if used[i]:
            continue
        if abs(z.imag) <= 1e-6:
            used[i] = True
            real_roots.append(float(z.real))
        else:
            best_j = None
            best_dist = float("inf")
            for j in range(i + 1, len(vals)):
                if not used[j] and abs(vals[j].imag) > 1e-6:
                    dist = abs(vals[j] - z.conjugate())
                    if dist < best_dist:
                        best_dist = dist
                        best_j = j
            used[i] = True
            if best_j is not None:
                used[best_j] = True
            complex_pairs.append(complex(z.real, abs(z.imag)))
    return complex_pairs, real_roots


def rate_short_period(m: dict[str, Any]) -> int:
    return 3 if not m["stable"] else (1 if 0.30 <= m["zeta"] <= 2.0 else (2 if 0.20 <= m["zeta"] <= 2.0 else 3))


def rate_phugoid(m: dict[str, Any]) -> int:
    return 1 if (m["stable"] and m["zeta"] >= 0.04) else (2 if (m["stable"] and m["zeta"] >= 0.0) else 3)


def rate_dutch_roll(m: dict[str, Any]) -> int:
    z, wn = m["zeta"], m["omega_n_rad_s"]
    if not m["stable"]:
        return 3
    if z >= 0.08 and z * wn >= 0.15 and wn >= 0.4:
        return 1
    return 2 if (z >= 0.02 and z * wn >= 0.05) else 3


def rate_roll(tau_r: float | None, stable: bool) -> int:
    return 3 if (not stable or tau_r is None) else (1 if tau_r <= 1.4 else (2 if tau_r <= 3.0 else 3))


def rate_spiral(m: dict[str, Any]) -> int:
    t2 = m["t_double_s"]
    return 1 if (m["stable"] or t2 is None or t2 >= 20.0) else (2 if t2 >= 8.0 else 3)


def compute_trim_envelope(d: dict[str, Any], wb: dict[str, Any] | None, opts: dict[str, Any]) -> dict[str, Any]:
    """Compute longitudinal pitch control trim authority across CG & airspeed envelope."""
    cs_list = d["control_surfaces"]
    pitch_name = opts.get("pitch_control_name")
    cs = None
    if pitch_name:
        cs = next((c for c in cs_list if c.get("name") == pitch_name), None)
    if cs is None:
        cs = max(
            (c for c in cs_list if is_finite_num(c.get("CMm_d")) and abs(float(c["CMm_d"])) > 1e-6),
            key=lambda c: abs(float(c["CMm_d"])),
            default=None,
        )
    if cs is None or not is_finite_num(cs.get("CMm_d")):
        return {
            "status": "unverified",
            "reason": "No pitch control surface derivative (CMm_d) found in native VSPAERO_Stab.",
            "points": [],
        }

    cm_d = float(cs["CMm_d"])
    cl_d = float(cs["CL_d"]) if is_finite_num(cs.get("CL_d")) else 0.0
    cl_a = float(d["static"]["CL_alpha"])
    cm_a_ref = float(d["static"]["CMm_alpha"])
    cl0, cm0_ref = d["CL0"], d["CM0"]
    m, S, c, rho, xcg_ref = d["m"], d["S"], d["c"], d["rho"], d["xcg"]
    max_defl = float(opts.get("max_deflection_deg", 25.0))

    cgs: list[tuple[str, float, float]] = [("nominal", xcg_ref, m)]
    if isinstance(wb, dict) and is_finite_num(wb.get("forward_cg_m")) and is_finite_num(wb.get("aft_cg_m")):
        cases_list = [
            row for row in (wb.get("cases") or [])
            if isinstance(row, dict) and is_finite_num(row.get("mass_kg")) and isinstance(row.get("cg_m"), list) and row["cg_m"]
        ]
        fwd_x = float(wb["forward_cg_m"])
        aft_x = float(wb["aft_cg_m"])
        fwd_m = min(cases_list, key=lambda r: abs(float(r["cg_m"][0]) - fwd_x))["mass_kg"] if cases_list else m
        aft_m = min(cases_list, key=lambda r: abs(float(r["cg_m"][0]) - aft_x))["mass_kg"] if cases_list else m
        cgs = [("fwd_cg", fwd_x, float(fwd_m)), ("aft_cg", aft_x, float(aft_m))]
        if abs(xcg_ref - fwd_x) > 1e-4 and abs(xcg_ref - aft_x) > 1e-4:
            cgs.insert(1, ("nominal", xcg_ref, m))

    speeds = opts.get("trim_speeds_m_s")
    if not speeds:
        u0 = d["U0"]
        speeds = [round(u0 * f, 3) for f in (0.7, 0.85, 1.0, 1.2, 1.4)]

    rows = []
    worst_abs = 0.0
    for cg_label, xcg, case_m in cgs:
        dx_c = (xcg - xcg_ref) / c
        cm_a = cm_a_ref + cl_a * dx_c
        cm0 = cm0_ref + cl0 * dx_c
        cm_d_eff = cm_d + cl_d * dx_c
        mat = np.array([[cl_a, cl_d], [cm_a, cm_d_eff]], dtype=float)
        if abs(float(np.linalg.det(mat))) < 1e-9:
            continue
        for v in speeds:
            q = 0.5 * rho * float(v) * float(v)
            cl_req = (case_m * G) / (q * S)
            rhs = np.array([cl_req - cl0, -cm0], dtype=float)
            d_alpha_rad, delta_rad = np.linalg.solve(mat, rhs)
            delta_deg = degrees(float(delta_rad))
            worst_abs = max(worst_abs, abs(delta_deg))
            rows.append({
                "cg_case": cg_label, "xcg_m": round(xcg, 5), "mass_kg": round(case_m, 3), "speed_m_s": round(float(v), 3),
                "cl_req": round(cl_req, 5), "delta_alpha_deg": round(degrees(float(d_alpha_rad)), 3),
                "elevator_deg": round(delta_deg, 3),
                "authority_margin_deg": round(max_defl - abs(delta_deg), 3),
                "within_authority": abs(delta_deg) <= max_defl,
            })
    all_ok = bool(rows) and all(r["within_authority"] for r in rows)
    return {
        "status": "pass" if all_ok else ("fail" if rows else "unverified"),
        "control_surface": cs.get("name"),
        "CMm_d_per_rad": round(cm_d, 6), "CL_d_per_rad": round(cl_d, 6),
        "max_deflection_deg": max_defl,
        "peak_abs_deflection_deg": round(worst_abs, 3),
        "points": rows,
    }
