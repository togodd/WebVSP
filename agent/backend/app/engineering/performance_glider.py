"""Unpowered sailplane / glider conceptual performance solver (Phase A · C4)."""
from __future__ import annotations

from math import pi, sqrt
from typing import Any

from .atmosphere import G0, isa_atmosphere
from .fidelity import fidelity_card
from .performance_solvers import maximize_bounded_1d


def analyze_glider_performance(
    *,
    spec: dict[str, Any],
    applicability: dict[str, Any],
    provenance: dict[str, str],
    mtow_kg: float,
    oew_kg: float,
    sref_m2: float,
    ar: float,
    cd0: float,
    oswald_e: float,
    cl_max: float,
    cruise_alt_m: float,
    v_cruise_m_s: float,
) -> dict[str, Any]:
    """Equilibrium unpowered sailplane glide polar, minimum sink, and SciPy MacCready STF."""
    k_ind = 1.0 / max(1e-6, pi * ar * oswald_e)
    weight_n = mtow_kg * G0
    ws_pa = weight_n / max(1e-6, sref_m2)
    rho0 = isa_atmosphere(0.0)["rho_kg_m3"]

    cl_bg = min(cl_max, sqrt(cd0 / k_ind))
    cd_bg = cd0 + k_ind * cl_bg * cl_bg
    best_ld = cl_bg / max(1e-6, cd_bg)
    v_bg = sqrt(2.0 * ws_pa / max(1e-6, rho0 * cl_bg))
    sink_at_bg = v_bg / max(1e-6, best_ld)

    cl_ms = min(0.98 * cl_max, sqrt(3.0 * cd0 / k_ind))
    cd_ms = cd0 + k_ind * cl_ms * cl_ms
    v_ms = sqrt(2.0 * ws_pa / max(1e-6, rho0 * cl_ms))
    min_sink = v_ms * cd_ms / max(1e-6, cl_ms)

    v_stall = sqrt(2.0 * ws_pa / max(1e-6, rho0 * cl_max))
    v_ne = float(spec.get("v_mo_m_s") or max(65.0, 2.5 * v_bg))
    v_ne = max(v_ne, v_bg * 1.4)
    release_alt_m = float(spec.get("release_altitude_m") or max(300.0, min(cruise_alt_m, 4000.0)))
    still_air_range_km = (release_alt_m * best_ld) / 1000.0
    max_endurance_min = (release_alt_m / max(1e-4, min_sink)) / 60.0

    def _sink_at(v: float) -> tuple[float, float, float, float]:
        q = 0.5 * rho0 * v * v
        cl = ws_pa / max(1e-6, q)
        cd = cd0 + k_ind * cl * cl
        ld = cl / max(1e-6, cd)
        return cl, cd, ld, v / max(1e-6, ld)

    n_pts = 36
    v_lo = 1.02 * v_stall
    polar_points: list[dict[str, float]] = []
    for i in range(n_pts + 1):
        v = v_lo + (v_ne - v_lo) * (i / n_pts)
        cl, cd, ld, sink = _sink_at(v)
        polar_points.append({
            "v_m_s": round(v, 2),
            "cl": round(cl, 4),
            "cd": round(cd, 5),
            "ld": round(ld, 2),
            "sink_m_s": round(sink, 3),
        })

    # Continuous MacCready optimal speed-to-fly via SciPy bounded optimization
    maccready: list[dict[str, float]] = []
    for w_th in (0.0, 1.0, 2.0, 3.0, 4.0):
        if w_th <= 0.0:
            maccready.append({
                "thermal_climb_m_s": 0.0,
                "v_stf_m_s": round(v_bg, 2),
                "sink_at_stf_m_s": round(sink_at_bg, 3),
                "avg_xc_speed_m_s": 0.0,
            })
        else:
            v_stf, v_xc = maximize_bounded_1d(
                lambda v, wt=w_th: (v * wt) / (wt + _sink_at(v)[3]),
                v_lo,
                v_ne,
            )
            _, _, _, sink_stf = _sink_at(v_stf)
            maccready.append({
                "thermal_climb_m_s": w_th,
                "v_stf_m_s": round(v_stf, 2),
                "sink_at_stf_m_s": round(sink_stf, 3),
                "avg_xc_speed_m_s": round(v_xc, 2),
            })

    q_cr = 0.5 * rho0 * max(v_lo, v_cruise_m_s) ** 2
    cl_cr = ws_pa / max(1e-6, q_cr)
    ld_cr = cl_cr / max(1e-6, cd0 + k_ind * cl_cr * cl_cr)

    atm_rel = isa_atmosphere(release_alt_m)
    v_bg_tas = v_bg / sqrt(max(0.05, atm_rel["sigma"]))
    return {
        "status": "verified",
        "configuration_model": "glider",
        "applicability": applicability,
        "provenance": provenance,
        "fidelity": fidelity_card("perf_glider"),
        "inputs_used": {
            "aircraft_class": "glider",
            "propulsion_type": "unpowered",
            "engine_type": "none",
            "mtow_kg": round(mtow_kg, 2),
            "oew_kg": round(oew_kg, 2),
            "sref_m2": round(sref_m2, 3),
            "aspect_ratio": round(ar, 3),
            "cd0": round(cd0, 5),
            "oswald_e": round(oswald_e, 3),
            "cl_cruise": round(cl_cr, 4),
            "ld_cruise": round(ld_cr, 3),
            "cruise_altitude_m": release_alt_m,
            "v_cruise_m_s": round(v_bg_tas, 2),
            "cruise_mach": round(v_bg_tas / atm_rel["a_m_s"], 4),
        },
        "glider_polar": {
            "best_ld": round(best_ld, 2),
            "v_best_glide_m_s": round(v_bg, 2),
            "sink_at_best_glide_m_s": round(sink_at_bg, 3),
            "min_sink_m_s": round(min_sink, 3),
            "v_min_sink_m_s": round(v_ms, 2),
            "v_stall_m_s": round(v_stall, 2),
            "v_ne_m_s": round(v_ne, 2),
            "wing_loading_pa": round(ws_pa, 2),
            "release_altitude_m": round(release_alt_m, 1),
            "still_air_glide_range_km": round(still_air_range_km, 2),
            "max_glide_endurance_min": round(max_endurance_min, 1),
            "points": polar_points,
            "maccready": maccready,
        },
        "payload_range": None,
        "field_performance": None,
        "climb_ceiling": None,
        "flight_envelope": None,
        "cost_dapca_iv": None,
    }
