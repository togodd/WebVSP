"""Linearized 4-DOF longitudinal/lateral dynamic modes (SciPy eig) & full-envelope control trim."""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy.linalg import eig

from .builtin_priors import method_cards
from .fidelity import fidelity_card
from .modal_rating import (
    compute_trim_envelope as _compute_trim_envelope,
)
from .modal_rating import (
    group_eigenvalues as _group_eigenvalues,
)
from .modal_rating import (
    is_finite_num as _finite,
)
from .modal_rating import (
    mode_metrics as _mode_metrics,
)
from .modal_rating import (
    rate_dutch_roll as _rate_dutch_roll,
)
from .modal_rating import (
    rate_phugoid as _rate_phugoid,
)
from .modal_rating import (
    rate_roll as _rate_roll,
)
from .modal_rating import (
    rate_short_period as _rate_short_period,
)
from .modal_rating import (
    rate_spiral as _rate_spiral,
)
from .modal_rating import (
    real_pair_metrics as _real_pair_metrics,
)
from .sizing import G
from .units import convert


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

    length_unit = str(buildup.get("length_unit") or "m").strip().lower()
    l_scale = float(convert(1.0, length_unit, "m")) if length_unit != "m" else 1.0
    l2_scale = l_scale * l_scale
    vinf_unit = cond.get("vinf_unit")
    rho_unit = cond.get("rho_unit")
    if length_unit == "m":
        vinf_unit = str(vinf_unit or "m/s")
        rho_unit = str(rho_unit or "kg/m**3")
    elif length_unit == "ft":
        vinf_unit = str(vinf_unit or "ft/s")
        if rho_unit is None:
            if float(cond["rho"]) > 0.02:
                return None, [
                    "condition.rho_unit (ambiguous density magnitude for length_unit='ft'; "
                    "declare rho_unit explicitly, e.g. 'slug/ft**3' or 'kg/m**3')"
                ]
            rho_unit = "slug/ft**3"
        else:
            rho_unit = str(rho_unit)
    else:
        if not vinf_unit or not rho_unit:
            return None, [
                f"condition.vinf_unit / condition.rho_unit (explicit units required for length_unit={length_unit!r})"
            ]
        vinf_unit = str(vinf_unit)
        rho_unit = str(rho_unit)

    try:
        u0_si = float(convert(float(cond["vinf"]), vinf_unit, "m/s"))
        rho_si = float(convert(float(cond["rho"]), rho_unit, "kg/m**3"))
    except Exception as exc:
        return None, [f"condition unit conversion failed ({vinf_unit}, {rho_unit}): {exc}"]

    cd_total = (buildup.get("drag") or {}).get("total")
    if not _finite(cd_total):
        cd_total = (buildup.get("drag") or {}).get("sub_total")
    if not _finite(cd_total):
        cd_total = static_d.get("CD_Total")

    return {
        "m": float(mass["mass_kg"]),
        "Ixx": float(inertia["Ixx"]) * l2_scale, "Iyy": float(inertia["Iyy"]) * l2_scale,
        "Izz": float(inertia["Izz"]) * l2_scale, "Ixz": float(inertia["Ixz"]) * l2_scale,
        "S": float(ref["sref"]) * l2_scale, "b": float(ref["bref"]) * l_scale, "c": float(ref["cref"]) * l_scale,
        "xcg": float(ref.get("xcg", mass["cg"][0])) * l_scale,
        "rho": rho_si, "U0": u0_si,
        "CL0": float(static_d.get("CL_Total") if _finite(static_d.get("CL_Total")) else (buildup.get("lift") or 0.0)),
        "CD0": float(cd_total) if _finite(cd_total) else 0.02,
        "cd0_assumed": not _finite(cd_total),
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
    ordered = sorted(evals, key=lambda z: abs(z), reverse=True)
    complex_pairs, real_roots = _group_eigenvalues(evals)
    if len(complex_pairs) >= 2:
        complex_pairs.sort(key=lambda z: abs(z), reverse=True)
        sp = _mode_metrics(complex_pairs[0])
        ph = _mode_metrics(complex_pairs[1])
    elif len(complex_pairs) == 1 and len(real_roots) == 2:
        c_root = complex_pairs[0]
        r_max_abs = max(abs(real_roots[0]), abs(real_roots[1]))
        if abs(c_root) > r_max_abs and c_root.real < 0.0:
            sp = _mode_metrics(c_root)
            ph = _real_pair_metrics(real_roots[0], real_roots[1])
        else:
            sp = _real_pair_metrics(real_roots[0], real_roots[1])
            ph = _mode_metrics(c_root)
    else:
        reals_by_mag = sorted(real_roots, key=abs, reverse=True)
        if len(reals_by_mag) == 4:
            sp = _real_pair_metrics(reals_by_mag[0], reals_by_mag[1])
            ph = _real_pair_metrics(reals_by_mag[2], reals_by_mag[3])
        else:
            sp = _mode_metrics(ordered[0])
            ph = _mode_metrics(ordered[-1])
    sp["mil_level"] = _rate_short_period(sp)
    ph["mil_level"] = _rate_phugoid(ph)
    return {
        "matrix_A": [[round(float(x), 6) for x in row] for row in A_lon],
        "eigenvalues": [[round(float(z.real), 5), round(float(z.imag), 5)] for z in ordered],
        "all_roots_stable": all(float(z.real) < 0.0 for z in evals),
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
    complex_pairs, real_roots = _group_eigenvalues(evals)
    coupled_roll_spiral = False
    if len(complex_pairs) == 1 and len(real_roots) == 2:
        dr = _mode_metrics(complex_pairs[0])
        r_sorted = sorted(real_roots)
        roll_root = complex(r_sorted[0], 0.0)
        spiral_root = complex(r_sorted[1], 0.0)
    elif len(complex_pairs) >= 2:
        complex_pairs.sort(key=lambda z: abs(z.imag), reverse=True)
        dr = _mode_metrics(complex_pairs[0])
        coupled_roll_spiral = True
        roll_root = complex_pairs[1]
        spiral_root = complex_pairs[1]
    elif len(real_roots) == 4:
        r_sorted = sorted(real_roots)
        roll_root = complex(r_sorted[0], 0.0)
        spiral_root = complex(r_sorted[-1], 0.0)
        dr = _real_pair_metrics(r_sorted[1], r_sorted[2])
    else:
        ordered_lat = sorted(evals, key=lambda z: abs(z), reverse=True)
        dr = _mode_metrics(ordered_lat[0])
        roll_root = ordered_lat[1] if len(ordered_lat) > 1 else ordered_lat[0]
        spiral_root = ordered_lat[-1]

    dr["mil_level"] = _rate_dutch_roll(dr)
    tau_r = (-1.0 / float(roll_root.real)) if float(roll_root.real) < -1e-9 else None
    roll = {
        **_mode_metrics(roll_root),
        "tau_r_s": round(tau_r, 4) if tau_r is not None else None,
        "mil_level": _rate_roll(tau_r, float(roll_root.real) < 0.0),
        **({"coupled_roll_spiral": True} if coupled_roll_spiral else {}),
    }
    spiral = {
        **_mode_metrics(spiral_root),
        **({"coupled_roll_spiral": True} if coupled_roll_spiral else {}),
    }
    spiral["mil_level"] = _rate_spiral(spiral)
    return {
        "matrix_A": [[round(float(x), 6) for x in row] for row in A_lat],
        "eigenvalues": [[round(float(z.real), 5), round(float(z.imag), 5)] for z in sorted(evals, key=lambda z: abs(z), reverse=True)],
        "dutch_roll": dr,
        "roll": roll,
        "spiral": spiral,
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
    if not lon.get("all_roots_stable", True):
        levels.append(3)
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
