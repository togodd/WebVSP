"""Shared SciPy-backed continuous 1-D optimization & root-finding solvers for performance curves.

Eliminates coarse discrete grid scanning across subsonic, hybrid, supersonic, glider,
and helicopter solvers by using `scipy.optimize.minimize_scalar` (bounded Brent) and
`scipy.optimize.brentq` on bracketed intervals.
"""
from __future__ import annotations

from collections.abc import Callable
from math import sqrt
from typing import Any

from scipy.optimize import brentq, minimize_scalar

from .atmosphere import G0, RHO0, isa_atmosphere


def maximize_bounded_1d(
    fn: Callable[[float], float],
    lo: float,
    hi: float,
    *,
    n_probe: int = 16,
    xatol: float = 1e-4,
) -> tuple[float, float]:
    """Find global maximum `(x_opt, f_opt)` of a possibly multimodal 1-D function on `[lo, hi]`."""
    if hi <= lo:
        return lo, float(fn(lo))
    xs = [lo + (hi - lo) * (i / n_probe) for i in range(n_probe + 1)]
    vals = [float(fn(x)) for x in xs]
    best_i = max(range(len(vals)), key=lambda i: vals[i])
    best_x, best_f = xs[best_i], vals[best_i]

    # Refine around the best coarse probe AND any distinct local peaks (handles transonic drag rise)
    candidate_indices = {best_i}
    for i in range(1, len(vals) - 1):
        if vals[i] >= vals[i - 1] and vals[i] >= vals[i + 1]:
            candidate_indices.add(i)

    for idx in candidate_indices:
        a = xs[max(0, idx - 1)]
        b = xs[min(len(xs) - 1, idx + 1)]
        if b <= a:
            continue
        res = minimize_scalar(lambda x: -float(fn(x)), bounds=(a, b), method="bounded", options={"xatol": xatol})
        cand_x = float(res.x)
        cand_f = float(fn(cand_x))
        if cand_f > best_f:
            best_x, best_f = cand_x, cand_f

    return best_x, best_f


def minimize_bounded_1d(
    fn: Callable[[float], float],
    lo: float,
    hi: float,
    *,
    n_probe: int = 16,
    xatol: float = 1e-4,
) -> tuple[float, float]:
    """Find global minimum `(x_opt, f_opt)` of a 1-D function on `[lo, hi]`."""
    x_opt, neg_f = maximize_bounded_1d(lambda x: -float(fn(x)), lo, hi, n_probe=n_probe, xatol=xatol)
    return x_opt, -neg_f


def find_feasible_interval(
    excess_fn: Callable[[float], float],
    lo: float,
    hi: float,
    *,
    n_probe: int = 24,
    xtol: float = 1e-5,
) -> tuple[float | None, float | None]:
    """Find outer `[x_min, x_max]` in `[lo, hi]` where `excess_fn(x) >= 0` using `brentq`."""
    if hi <= lo:
        return None, None
    xs = [lo + (hi - lo) * (i / n_probe) for i in range(n_probe + 1)]
    vals = [float(excess_fn(x)) for x in xs]
    pos_indices = [i for i, v in enumerate(vals) if v >= 0.0]

    if not pos_indices:
        # Check if a narrow peak rises above 0 between coarse probe samples (e.g. near ceiling)
        x_pk, f_pk = maximize_bounded_1d(excess_fn, lo, hi, n_probe=n_probe, xatol=xtol)
        if f_pk < 0.0:
            return None, None
        x_left = _root_or_bound(excess_fn, lo, x_pk, xtol)
        x_right = _root_or_bound(excess_fn, x_pk, hi, xtol)
        return x_left, x_right

    first_pos = pos_indices[0]
    last_pos = pos_indices[-1]
    if first_pos == 0:
        x_min = lo
    else:
        x_min = _root_or_bound(excess_fn, xs[first_pos - 1], xs[first_pos], xtol)

    if last_pos == len(xs) - 1:
        x_max = hi
    else:
        x_max = _root_or_bound(excess_fn, xs[last_pos], xs[last_pos + 1], xtol)

    if x_max <= x_min:
        return None, None
    return x_min, x_max


def _root_or_bound(fn: Callable[[float], float], a: float, b: float, xtol: float) -> float:
    fa, fb = float(fn(a)), float(fn(b))
    if fa == 0.0:
        return a
    if fb == 0.0:
        return b
    if (fa < 0.0 < fb) or (fb < 0.0 < fa):
        return float(brentq(fn, a, b, xtol=xtol))
    return a if abs(fa) < abs(fb) else b


def find_root_altitude(
    fn_at_alt: Callable[[float], float],
    h_lo: float,
    h_hi: float,
    target: float = 0.0,
    xtol: float = 1.0,
) -> float:
    """Solve `fn_at_alt(h) == target` on `[h_lo, h_hi]` via `brentq` with linear fallback."""
    f_lo = float(fn_at_alt(h_lo)) - target
    f_hi = float(fn_at_alt(h_hi)) - target
    if f_lo * f_hi <= 0.0:
        try:
            return float(brentq(lambda h: float(fn_at_alt(h)) - target, h_lo, h_hi, xtol=xtol))
        except ValueError:
            pass
    denom = f_lo - f_hi
    frac = f_lo / denom if abs(denom) > 1e-9 else 0.5
    return h_lo + max(0.0, min(1.0, frac)) * (h_hi - h_lo)


def solve_climb_ceiling(
    *,
    altitudes_m: list[float],
    service_roc: float,
    eval_at_altitude: Callable[[float], tuple[float, float, float]],
) -> dict[str, Any]:
    """Compute ROC(h), Vy(h), Vx(h), exact service/absolute ceiling via `brentq`, and time-to-climb.

    `eval_at_altitude(h)` returns `(best_roc_m_s, vy_m_s, vx_m_s)`.
    """
    profile: list[dict[str, float]] = []
    time_to_climb_s = 0.0
    prev_roc: float | None = None
    prev_h = 0.0
    service_ceiling_m = 0.0
    absolute_ceiling_m = 0.0

    def _roc_only(h: float) -> float:
        return eval_at_altitude(h)[0]

    for h in altitudes_m:
        best_roc, best_vy, best_vx = eval_at_altitude(h)
        if best_roc <= 0.0:
            if prev_roc is not None and prev_roc > 0.0:
                if prev_roc >= service_roc:
                    service_ceiling_m = find_root_altitude(_roc_only, prev_h, h, target=service_roc)
                absolute_ceiling_m = find_root_altitude(_roc_only, prev_h, h, target=0.0)
            profile.append({
                "altitude_m": h,
                "roc_max_m_s": 0.0,
                "vy_m_s": round(best_vy, 2),
                "vx_m_s": round(best_vx, 2),
                "time_to_climb_min": round(time_to_climb_s / 60.0, 2),
            })
            break

        if prev_roc is not None:
            if prev_roc >= service_roc and best_roc < service_roc:
                service_ceiling_m = find_root_altitude(_roc_only, prev_h, h, target=service_roc)
            avg_roc = 0.5 * (prev_roc + best_roc)
            if avg_roc > 0.05:
                time_to_climb_s += (h - prev_h) / avg_roc
        if best_roc >= service_roc:
            service_ceiling_m = h
        absolute_ceiling_m = h
        prev_roc, prev_h = best_roc, h
        profile.append({
            "altitude_m": h,
            "roc_max_m_s": round(best_roc, 3),
            "vy_m_s": round(best_vy, 2),
            "vx_m_s": round(best_vx, 2),
            "time_to_climb_min": round(time_to_climb_s / 60.0, 2),
        })

    sl = profile[0] if profile else {"roc_max_m_s": 0.0, "vy_m_s": 0.0, "vx_m_s": 0.0}
    return {
        "sea_level_roc_m_s": sl["roc_max_m_s"],
        "sea_level_vy_m_s": sl["vy_m_s"],
        "sea_level_vx_m_s": sl["vx_m_s"],
        "service_ceiling_roc_criterion_m_s": service_roc,
        "service_ceiling_m": round(service_ceiling_m, 0),
        "absolute_ceiling_m": round(absolute_ceiling_m, 0),
        "profile": profile,
    }


def solve_flight_envelope(
    *,
    altitudes_m: list[float],
    v_mo_m_s: float,
    m_mo: float,
    bounds_at_altitude: Callable[[float], tuple[float, float, Callable[[float], float]]],
    n_probe: int = 24,
) -> dict[str, Any]:
    """Compute closed Altitude-Mach (h-M) level-flight envelope via `brentq` root-finding.

    `bounds_at_altitude(h)` returns `(m_stall, m_vmo, excess_thrust_vs_mach_fn)`.
    """
    points: list[dict[str, float | None]] = []
    for idx, h in enumerate(altitudes_m):
        m_stall, m_vmo, excess_fn = bounds_at_altitude(h)
        m_struct = min(m_vmo, m_mo)
        m_min, m_max = find_feasible_interval(excess_fn, m_stall, m_struct, n_probe=n_probe)
        feasible = m_min is not None and m_max is not None and m_max > m_min
        points.append({
            "altitude_m": h,
            "m_stall": round(m_stall, 4),
            "m_vmo": round(m_vmo, 4),
            "m_mmo": round(m_mo, 4),
            "m_min_feasible": round(m_min, 4) if feasible and m_min is not None else None,
            "m_max_feasible": round(m_max, 4) if feasible and m_max is not None else None,
        })
        if not feasible and idx > 0 and points[-2]["m_max_feasible"] is not None:
            break

    feasible_pts = [p for p in points if p["m_max_feasible"] is not None]
    max_mach = max((float(p["m_max_feasible"]) for p in feasible_pts), default=0.0)
    max_alt = max((float(p["altitude_m"]) for p in feasible_pts), default=0.0)
    return {
        "v_mo_m_s": round(v_mo_m_s, 2),
        "m_mo": round(m_mo, 3),
        "max_level_mach": round(max_mach, 3),
        "max_envelope_altitude_m": round(max_alt, 0),
        "points": points,
    }


def build_payload_range_corners(
    *,
    mtow_kg: float,
    oew_kg: float,
    max_payload_kg: float,
    max_energy_kg: float,
    range_fn: Callable[[float, float], float],
    c_label: str = "Max Energy / Fuel @ MTOW",
) -> list[dict[str, Any]]:
    """Build canonical 4-corner Payload-Range diagram points (A, B, C, D) from a single range law."""
    useful = max(0.0, mtow_kg - oew_kg)
    max_pl = min(max_payload_kg, useful)
    max_en = min(max_energy_kg, useful)
    en_b = max(0.0, min(max_en, mtow_kg - oew_kg - max_pl))
    tow_b = oew_kg + max_pl + en_b
    pl_c = max(0.0, min(max_pl, mtow_kg - oew_kg - max_en))
    tow_c = oew_kg + pl_c + max_en
    tow_d = oew_kg + max_en
    return [
        {"id": "A", "label": "Max Payload (Zero Range)", "payload_kg": round(max_pl, 2), "energy_mass_kg": 0.0, "tow_kg": round(oew_kg + max_pl, 2), "range_km": 0.0},
        {"id": "B", "label": "Harmonic (Max Payload @ MTOW)", "payload_kg": round(max_pl, 2), "energy_mass_kg": round(en_b, 2), "tow_kg": round(tow_b, 2), "range_km": round(range_fn(tow_b, en_b), 2)},
        {"id": "C", "label": c_label, "payload_kg": round(pl_c, 2), "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_c, 2), "range_km": round(range_fn(tow_c, max_en), 2)},
        {"id": "D", "label": "Ferry (Zero Payload)", "payload_kg": 0.0, "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_d, 2), "range_km": round(range_fn(tow_d, max_en), 2)},
    ]


def solve_fixed_wing_climb(
    *,
    aircraft_class: str,
    mtow_kg: float,
    sref_m2: float,
    cl_max: float,
    cd0: float,
    k_induced: float,
    v_mo_m_s: float,
    m_mo: float,
    thrust_fn: Callable[[float, float], float],
    altitudes_m: list[float] | None = None,
) -> dict[str, Any]:
    """Compute fixed-wing parabolic-polar climb profile and service/absolute ceiling."""
    weight_n = mtow_kg * G0
    alts = altitudes_m if altitudes_m is not None else [i * 1000.0 for i in range(19)]

    def _eval_climb(h: float) -> tuple[float, float, float]:
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        v_lo = 1.15 * sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max))
        v_hi = min(v_mo_m_s / max(0.25, sqrt(sigma)), m_mo * a)
        if v_hi <= v_lo:
            return 0.0, v_lo, v_lo

        def _grad(v: float) -> float:
            q = 0.5 * rho * v * v
            cl = weight_n / max(1e-6, q * sref_m2)
            drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
            return (thrust_fn(sigma, v) - drag) / weight_n

        vy, best_roc = maximize_bounded_1d(lambda v: _grad(v) * v, v_lo, v_hi)
        vx, _ = maximize_bounded_1d(_grad, v_lo, v_hi)
        return best_roc, vy, vx

    return solve_climb_ceiling(
        altitudes_m=alts,
        service_roc=2.54 if aircraft_class == "transport" else 0.508,
        eval_at_altitude=_eval_climb,
    )


def solve_fixed_wing_envelope(
    *,
    mtow_kg: float,
    sref_m2: float,
    cl_max: float,
    cd0: float,
    k_induced: float,
    v_mo_m_s: float,
    m_mo: float,
    thrust_fn: Callable[[float, float], float],
    altitudes_m: list[float] | None = None,
) -> dict[str, Any]:
    """Compute fixed-wing parabolic-polar Altitude-Mach (h-M) level-flight envelope."""
    weight_n = mtow_kg * G0
    q_mo = 0.5 * RHO0 * v_mo_m_s * v_mo_m_s
    alts = altitudes_m if altitudes_m is not None else [i * 1000.0 for i in range(19)]

    def _bounds_env(h: float):
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        m_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max)) / a
        m_vmo = sqrt(2.0 * q_mo / rho) / a

        def _excess(m_cur: float) -> float:
            v = m_cur * a
            q = 0.5 * rho * v * v
            cl = weight_n / max(1e-6, q * sref_m2)
            drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
            return thrust_fn(sigma, v) - drag

        return m_stall, m_vmo, _excess

    return solve_flight_envelope(
        altitudes_m=alts,
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
        bounds_at_altitude=_bounds_env,
    )


def solve_fixed_wing_climb_and_envelope(
    *,
    aircraft_class: str,
    mtow_kg: float,
    sref_m2: float,
    cl_max: float,
    cd0: float,
    k_induced: float,
    v_mo_m_s: float,
    m_mo: float,
    thrust_fn: Callable[[float, float], float],
    altitudes_m: list[float] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute both fixed-wing climb ceiling and h-M envelope once from a unified thrust law."""
    climb = solve_fixed_wing_climb(
        aircraft_class=aircraft_class,
        mtow_kg=mtow_kg,
        sref_m2=sref_m2,
        cl_max=cl_max,
        cd0=cd0,
        k_induced=k_induced,
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
        thrust_fn=thrust_fn,
        altitudes_m=altitudes_m,
    )
    envelope = solve_fixed_wing_envelope(
        mtow_kg=mtow_kg,
        sref_m2=sref_m2,
        cl_max=cl_max,
        cd0=cd0,
        k_induced=k_induced,
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
        thrust_fn=thrust_fn,
        altitudes_m=altitudes_m,
    )
    return climb, envelope
