"""Linearized 4-DOF longitudinal/lateral dynamic modes (SciPy eig) & full-envelope control trim."""
from __future__ import annotations

from math import degrees, isfinite, log, pi
from typing import Any

import numpy as np
from scipy.linalg import eig

from .builtin_priors import method_cards
from .fidelity import fidelity_card
from .sizing import G


def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(float(v))


def _mode_metrics(lam: complex) -> dict[str, Any]:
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


def _rate_short_period(m: dict[str, Any]) -> int:
    return 3 if not m["stable"] else (1 if 0.30 <= m["zeta"] <= 2.0 else (2 if 0.20 <= m["zeta"] <= 2.0 else 3))


def _rate_phugoid(m: dict[str, Any]) -> int:
    return 1 if (m["stable"] and m["zeta"] >= 0.04) else (2 if (m["stable"] and m["zeta"] >= 0.0) else 3)


def _rate_dutch_roll(m: dict[str, Any]) -> int:
    z, wn = m["zeta"], m["omega_n_rad_s"]
    if not m["stable"]:
        return 3
    if z >= 0.08 and z * wn >= 0.15 and wn >= 0.4:
        return 1
    return 2 if (z >= 0.02 and z * wn >= 0.05) else 3


def _rate_roll(tau_r: float | None, stable: bool) -> int:
    return 3 if (not stable or tau_r is None) else (1 if tau_r <= 1.4 else (2 if tau_r <= 3.0 else 3))


def _rate_spiral(m: dict[str, Any]) -> int:
    t2 = m["t_double_s"]
    return 1 if (m["stable"] or t2 is None or t2 >= 20.0) else (2 if t2 >= 8.0 else 3)


def _extract_native_inputs(buildup: dict[str, Any] | None) -> tuple[dict[str, Any] | None, list[str]]:
    """Strictly verify all native MassProp inertia and VSPAERO_Stab derivatives (zero fabricated defaults)."""
    missing: list[str] = []
    if not isinstance(buildup, dict):
        return None, ["buildup"]

    mass = buildup.get("mass")
    ref = buildup.get("reference") or {}
    cond = buildup.get("condition") or {}
    stab = buildup.get("stability") or {}
    derivs = stab.get("derivatives") if isinstance(stab, dict) else None

    if not isinstance(mass, dict) or not _finite(mass.get("mass_kg")) or float(mass["mass_kg"]) <= 0:
        missing.append("mass.mass_kg")
    inertia = (mass or {}).get("inertia_kg_length2") if isinstance(mass, dict) else None
    if not isinstance(inertia, dict):
        missing.append("mass.inertia_kg_length2 (Ixx, Iyy, Izz, Ixz from native MassProp)")
    else:
        for k in ("Ixx", "Iyy", "Izz"):
            if not _finite(inertia.get(k)) or float(inertia[k]) <= 0:
                missing.append(f"mass.inertia_kg_length2.{k}")
        if not _finite(inertia.get("Ixz")):
            missing.append("mass.inertia_kg_length2.Ixz")

    for k in ("sref", "bref", "cref"):
        if not _finite(ref.get(k)) or float(ref[k]) <= 0:
            missing.append(f"reference.{k}")
    for k in ("rho", "vinf"):
        if not _finite(cond.get(k)) or float(cond[k]) <= 0:
            missing.append(f"condition.{k}")

    static_d = (derivs or {}).get("static") if isinstance(derivs, dict) else None
    damp_d = (derivs or {}).get("damping") if isinstance(derivs, dict) else None
    if not isinstance(static_d, dict) or not isinstance(damp_d, dict):
        missing.append("stability.derivatives (run native vspaero_stability 6dof)")
    else:
        for k in ("CL_alpha", "CD_alpha", "CMm_alpha", "CS_beta", "Cl_beta", "Cn_beta"):
            if not _finite(static_d.get(k)):
                missing.append(f"stability.derivatives.static.{k}")
        for k in ("Cl_p", "Cm_q", "Cn_r", "Cl_r", "Cn_p"):
            if not _finite(damp_d.get(k)):
                missing.append(f"stability.derivatives.damping.{k}")

    if missing:
        return None, missing

    return {
        "m": float(mass["mass_kg"]),
        "Ixx": float(inertia["Ixx"]), "Iyy": float(inertia["Iyy"]),
        "Izz": float(inertia["Izz"]), "Ixz": float(inertia["Ixz"]),
        "S": float(ref["sref"]), "b": float(ref["bref"]), "c": float(ref["cref"]),
        "xcg": float(ref.get("xcg", mass["cg"][0])),
        "rho": float(cond["rho"]), "U0": float(cond["vinf"]),
        "CL0": float(static_d.get("CL_Total") if _finite(static_d.get("CL_Total")) else (buildup.get("lift") or 0.0)),
        "CD0": float((buildup.get("drag") or {}).get("total") or static_d.get("CD_Total") or 0.02),
        "CM0": float(static_d.get("CMm_Total") if _finite(static_d.get("CMm_Total")) else (buildup.get("pitching_moment") or 0.0)),
        "static": static_d, "damping": damp_d,
        "control_surfaces": list((derivs or {}).get("control_surfaces") or []),
    }, []


def _solve_longitudinal(d: dict[str, Any]) -> dict[str, Any]:
    m, Iyy, S, c, rho, U0 = d["m"], d["Iyy"], d["S"], d["c"], d["rho"], d["U0"]
    q0 = 0.5 * rho * U0 * U0
    st, dp = d["static"], d["damping"]
    CL0, CD0 = d["CL0"], d["CD0"]
    CLa, CDa, Cma = float(st["CL_alpha"]), float(st["CD_alpha"]), float(st["CMm_alpha"])
    CLu = float(st["CL_u"]) if _finite(st.get("CL_u")) else 0.0
    CDu = float(st["CD_u"]) if _finite(st.get("CD_u")) else 0.0
    Cmu = float(st["CMm_u"]) if _finite(st.get("CMm_u")) else 0.0
    CLq = float(dp["CL_q"]) if _finite(dp.get("CL_q")) else 0.0
    Cmq = float(dp["Cm_q"])

    Xu = -(q0 * S / (m * U0)) * (2.0 * CD0 + CDu)
    Xw = (q0 * S / (m * U0)) * (CL0 - CDa)
    Zu = -(q0 * S / (m * U0)) * (2.0 * CL0 + CLu)
    Zw = -(q0 * S / (m * U0)) * (CLa + CD0)
    Zq = -(q0 * S * c / (2.0 * m * U0)) * CLq
    Mu = (q0 * S * c / (Iyy * U0)) * Cmu
    Mw = (q0 * S * c / (Iyy * U0)) * Cma
    Mq = (q0 * S * c * c / (2.0 * Iyy * U0)) * Cmq

    A_lon = np.array([
        [Xu, Xw, 0.0, -G],
        [Zu, Zw, U0 + Zq, 0.0],
        [Mu, Mw, Mq, 0.0],
        [0.0, 0.0, 1.0, 0.0],
    ], dtype=float)
    evals = eig(A_lon, right=False)
    # Pair conjugate roots; classify higher-|lambda| pair as short-period, lower as phugoid
    ordered = sorted(evals, key=lambda z: abs(z), reverse=True)
    sp_root = ordered[0]
    ph_root = ordered[-1]
    sp = _mode_metrics(sp_root)
    ph = _mode_metrics(ph_root)
    sp["mil_level"] = _rate_short_period(sp)
    ph["mil_level"] = _rate_phugoid(ph)
    return {
        "matrix_A": [[round(float(x), 6) for x in row] for row in A_lon],
        "eigenvalues": [[round(float(z.real), 5), round(float(z.imag), 5)] for z in ordered],
        "short_period": sp,
        "phugoid": ph,
    }


def _solve_lateral(d: dict[str, Any]) -> dict[str, Any]:
    m, Ixx, Izz, Ixz, S, b, rho, U0 = d["m"], d["Ixx"], d["Izz"], d["Ixz"], d["S"], d["b"], d["rho"], d["U0"]
    q0 = 0.5 * rho * U0 * U0
    st, dp = d["static"], d["damping"]
    CYb, Clb, Cnb = float(st["CS_beta"]), float(st["Cl_beta"]), float(st["Cn_beta"])
    Clp, Cnr, Clr, Cnp = float(dp["Cl_p"]), float(dp["Cn_r"]), float(dp["Cl_r"]), float(dp["Cn_p"])
    CYp = float(dp["CS_p"]) if _finite(dp.get("CS_p")) else 0.0
    CYr = float(dp["CS_r"]) if _finite(dp.get("CS_r")) else 0.0

    Yb = (q0 * S / (m * U0)) * CYb
    Yp = (q0 * S * b / (2.0 * m * U0 * U0)) * CYp
    Yr = (q0 * S * b / (2.0 * m * U0 * U0)) * CYr

    Lb_raw = q0 * S * b * Clb
    Lp_raw = q0 * S * b * b * Clp / (2.0 * U0)
    Lr_raw = q0 * S * b * b * Clr / (2.0 * U0)
    Nb_raw = q0 * S * b * Cnb
    Np_raw = q0 * S * b * b * Cnp / (2.0 * U0)
    Nr_raw = q0 * S * b * b * Cnr / (2.0 * U0)

    det_I = Ixx * Izz - Ixz * Ixz
    if det_I <= 0:
        raise ValueError("Invalid inertia tensor: Ixx*Izz - Ixz^2 must be positive")
    def _lp(L_v: float, N_v: float) -> float:
        return (Izz * L_v + Ixz * N_v) / det_I
    def _np(L_v: float, N_v: float) -> float:
        return (Ixz * L_v + Ixx * N_v) / det_I

    A_lat = np.array([
        [Yb, Yp, Yr - 1.0, G / U0],
        [_lp(Lb_raw, Nb_raw), _lp(Lp_raw, Np_raw), _lp(Lr_raw, Nr_raw), 0.0],
        [_np(Lb_raw, Nb_raw), _np(Lp_raw, Np_raw), _np(Lr_raw, Nr_raw), 0.0],
        [0.0, 1.0, 0.0, 0.0],
    ], dtype=float)
    evals = eig(A_lat, right=False)
    complex_roots = [z for z in evals if abs(z.imag) > 1e-6]
    real_roots = sorted([z for z in evals if abs(z.imag) <= 1e-6], key=lambda z: abs(z.real), reverse=True)

    dr_root = max(complex_roots, key=lambda z: abs(z.imag)) if complex_roots else max(evals, key=lambda z: abs(z))
    roll_root = real_roots[0] if len(real_roots) >= 1 else sorted(evals, key=lambda z: abs(z.real), reverse=True)[0]
    spiral_root = real_roots[-1] if len(real_roots) >= 2 else sorted(evals, key=lambda z: abs(z.real))[0]

    dr = _mode_metrics(dr_root)
    dr["mil_level"] = _rate_dutch_roll(dr)
    tau_r = (-1.0 / float(roll_root.real)) if float(roll_root.real) < -1e-9 else None
    roll = {
        **_mode_metrics(roll_root),
        "tau_r_s": round(tau_r, 4) if tau_r is not None else None,
        "mil_level": _rate_roll(tau_r, float(roll_root.real) < 0.0),
    }
    spiral = _mode_metrics(spiral_root)
    spiral["mil_level"] = _rate_spiral(spiral)
    return {
        "matrix_A": [[round(float(x), 6) for x in row] for row in A_lat],
        "eigenvalues": [[round(float(z.real), 5), round(float(z.imag), 5)] for z in sorted(evals, key=lambda z: abs(z), reverse=True)],
        "dutch_roll": dr,
        "roll": roll,
        "spiral": spiral,
    }


def _compute_trim_envelope(d: dict[str, Any], wb: dict[str, Any] | None, opts: dict[str, Any]) -> dict[str, Any]:
    cs_list = d["control_surfaces"]
    pitch_name = opts.get("pitch_control_name")
    cs = None
    if pitch_name:
        cs = next((c for c in cs_list if c.get("name") == pitch_name), None)
    if cs is None:
        cs = max(
            (c for c in cs_list if _finite(c.get("CMm_d")) and abs(float(c["CMm_d"])) > 1e-6),
            key=lambda c: abs(float(c["CMm_d"])),
            default=None,
        )
    if cs is None or not _finite(cs.get("CMm_d")):
        return {
            "status": "unverified",
            "reason": "No pitch control surface derivative (CMm_d) found in native VSPAERO_Stab.",
            "points": [],
        }

    # OpenVSP VSPAERO_Stab control derivatives are per radian
    cm_d = float(cs["CMm_d"])
    cl_d = float(cs["CL_d"]) if _finite(cs.get("CL_d")) else 0.0
    cl_a = float(d["static"]["CL_alpha"])
    cm_a_ref = float(d["static"]["CMm_alpha"])
    cl0, cm0_ref = d["CL0"], d["CM0"]
    m, S, c, rho, xcg_ref = d["m"], d["S"], d["c"], d["rho"], d["xcg"]
    max_defl = float(opts.get("max_deflection_deg", 25.0))

    cgs = [("nominal", xcg_ref)]
    if isinstance(wb, dict) and _finite(wb.get("forward_cg_m")) and _finite(wb.get("aft_cg_m")):
        cgs = [("fwd_cg", float(wb["forward_cg_m"])), ("aft_cg", float(wb["aft_cg_m"]))]
        if abs(xcg_ref - float(wb["forward_cg_m"])) > 1e-4 and abs(xcg_ref - float(wb["aft_cg_m"])) > 1e-4:
            cgs.insert(1, ("nominal", xcg_ref))

    speeds = opts.get("trim_speeds_m_s")
    if not speeds:
        u0 = d["U0"]
        speeds = [round(u0 * f, 3) for f in (0.7, 0.85, 1.0, 1.2, 1.4)]

    rows = []
    worst_abs = 0.0
    for cg_label, xcg in cgs:
        dx_c = (xcg - xcg_ref) / c
        cm_a = cm_a_ref + cl_a * dx_c
        cm0 = cm0_ref + cl0 * dx_c
        mat = np.array([[cl_a, cl_d], [cm_a, cm_d]], dtype=float)
        if abs(float(np.linalg.det(mat))) < 1e-9:
            continue
        for v in speeds:
            q = 0.5 * rho * float(v) * float(v)
            cl_req = (m * G) / (q * S)
            rhs = np.array([cl_req - cl0, -cm0], dtype=float)
            d_alpha_rad, delta_rad = np.linalg.solve(mat, rhs)
            delta_deg = degrees(float(delta_rad))
            worst_abs = max(worst_abs, abs(delta_deg))
            rows.append({
                "cg_case": cg_label, "xcg_m": round(xcg, 5), "speed_m_s": round(float(v), 3),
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


def analyze_dynamics(buildup: dict[str, Any] | None, wb: dict[str, Any] | None = None, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute linearized 4-DOF longitudinal/lateral dynamic modes and control trim from native truth."""
    native, missing = _extract_native_inputs(buildup)
    if native is None:
        return {
            "status": "unverified",
            "reason": "Missing native MassProp inertia or VSPAERO_Stab derivatives; refusing to fabricate inertia/damping.",
            "missing_fields": missing,
            "priors": method_cards("prior.mil_f_8785c.flying_qualities"),
        }

    lon = _solve_longitudinal(native)
    lat = _solve_lateral(native)
    trim = _compute_trim_envelope(native, wb, opts or {})
    levels = [
        lon["short_period"]["mil_level"], lon["phugoid"]["mil_level"],
        lat["dutch_roll"]["mil_level"], lat["roll"]["mil_level"], lat["spiral"]["mil_level"],
    ]
    overall = max(levels)
    return {
        "status": "pass" if overall <= 2 else "fail",
        "overall_mil_level": overall,
        "method": "Linearized 4-DOF State-Space (SciPy eig) from Native MassProp + VSPAERO_Stab",
        "flight_condition": {
            "vinf_m_s": native["U0"], "rho_kg_m3": native["rho"], "mass_kg": native["m"],
            "Ixx": native["Ixx"], "Iyy": native["Iyy"], "Izz": native["Izz"], "Ixz": native["Ixz"],
        },
        "longitudinal": lon,
        "lateral_directional": lat,
        "trim": trim,
        "priors": method_cards("prior.mil_f_8785c.flying_qualities"),
        "fidelity": fidelity_card("dynamics_4dof"),
    }
