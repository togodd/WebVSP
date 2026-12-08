"""Supersonic fixed-wing conceptual performance solver (Phase A · C4)."""
from __future__ import annotations

from math import pi, sqrt
from typing import Any

from .atmosphere import G0, RHO0, fuel_breguet_range_km, isa_atmosphere
from .fidelity import fidelity_card
from .performance_solvers import (
    find_feasible_interval,
    maximize_bounded_1d,
    solve_climb_ceiling,
    solve_flight_envelope,
)


def _supersonic_cd_wave(mach: float, cd_wave_peak: float) -> float:
    if mach <= 0.82:
        return 0.0
    if mach < 1.05:
        t = (mach - 0.82) / 0.23
        return cd_wave_peak * (3.0 * t * t - 2.0 * t * t * t)
    if mach <= 1.20:
        return cd_wave_peak
    decay = max(0.55, 1.0 - 0.26 * ((mach - 1.20) ** 0.57))
    return cd_wave_peak * decay


def _supersonic_k(mach: float, ar: float, oswald_e: float) -> float:
    k_sub = 1.0 / max(1e-6, pi * ar * oswald_e)
    if mach <= 0.90:
        return k_sub
    m_eff = max(1.12, mach)
    beta = sqrt(m_eff * m_eff - 1.0)
    ar_beta = max(1.35, ar * beta)
    k_sup = max(k_sub, (beta / 4.0) / max(0.35, 1.0 - 1.0 / (2.0 * ar_beta)))
    if mach >= 1.20:
        return k_sup
    t = (mach - 0.90) / 0.30
    return k_sub + (k_sup - k_sub) * (3.0 * t * t - 2.0 * t * t * t)


def analyze_supersonic_performance(
    *,
    spec: dict[str, Any],
    applicability: dict[str, Any],
    provenance: dict[str, str],
    aircraft_class: str = "supersonic",
    buildup_wave: float | None,
    buildup_wave_mach: float | None = None,
    mtow_kg: float,
    oew_kg: float,
    max_payload_kg: float,
    max_energy_kg: float,
    sref_m2: float,
    ar: float,
    cd0: float,
    oswald_e: float,
    cl_max: float,
    cl_max_to: float,
    cl_max_ldg: float,
    thrust_sl_dry_n: float,
    tsfc_kg_n_hr: float,
    reserve_fraction: float,
    cruise_alt_m: float,
    v_cruise_m_s: float,
    cruise_mach: float,
    field_fn: Any,
) -> dict[str, Any]:
    """Supersonic fixed-wing wave drag, dry/AB turbojet envelope, climb, and Breguet range."""
    fineness = float(spec.get("fineness_ratio") or 9.5)
    ab_ratio = max(1.0, min(2.2, float(spec.get("afterburner_thrust_ratio") if spec.get("afterburner_thrust_ratio") is not None else 1.45)))

    if spec.get("cd_wave_override") is not None:
        cd_wave_peak = max(0.0, float(spec["cd_wave_override"]))
        cd_wave_src = "user_input"
    elif buildup_wave is not None and buildup_wave > 0.0:
        wave_ref_mach = buildup_wave_mach if (buildup_wave_mach is not None and buildup_wave_mach > 0.85) else cruise_mach
        ref_shape = _supersonic_cd_wave(wave_ref_mach, 1.0)
        cd_wave_peak = float(buildup_wave) / max(ref_shape, 0.25)
        cd_wave_src = "native_evidence"
    else:
        a_max = 0.085 * sref_m2
        d_eq = sqrt(4.0 * a_max / pi)
        length_m = max(4.0, fineness * d_eq)
        dq_sh = (4.5 * pi) * ((a_max / length_m) ** 2)
        cd_wave_peak = 1.8 * (dq_sh / max(1e-6, sref_m2))
        cd_wave_src = "explicit_assumption"
    provenance["cd_wave"] = cd_wave_src

    def _sup_sigma_lapse(sigma: float) -> float:
        sigma_11 = 0.29708
        return (sigma ** 0.75) if sigma >= sigma_11 else (sigma_11 ** 0.75) * (sigma / sigma_11)

    def _t_dry(sigma: float, m: float) -> float:
        return thrust_sl_dry_n * _sup_sigma_lapse(sigma) * (1.0 + 0.12 * m + 0.10 * m * m)

    def _t_ab(sigma: float, m: float) -> float:
        return thrust_sl_dry_n * ab_ratio * _sup_sigma_lapse(sigma) * (1.0 + 0.22 * m + 0.14 * m * m)

    cruise_atm = isa_atmosphere(cruise_alt_m)
    q_cr = 0.5 * cruise_atm["rho_kg_m3"] * v_cruise_m_s * v_cruise_m_s
    cl_cr = (mtow_kg * G0) / max(1e-6, q_cr * sref_m2)
    cd_w_cr = _supersonic_cd_wave(cruise_mach, cd_wave_peak)
    k_cr = _supersonic_k(cruise_mach, ar, oswald_e)
    cd_cr = cd0 + cd_w_cr + k_cr * cl_cr * cl_cr
    ld_cr = cl_cr / max(1e-6, cd_cr)
    drag_cr = q_cr * sref_m2 * cd_cr
    ab_in_cruise = drag_cr > _t_dry(cruise_atm["sigma"], cruise_mach) and ab_ratio > 1.01
    tsfc_eff = tsfc_kg_n_hr * (1.85 if ab_in_cruise else 1.0)

    useful = max(0.0, mtow_kg - oew_kg)
    max_pl = min(max_payload_kg, useful)
    max_en = min(max_energy_kg, useful)
    en_b = max(0.0, min(max_en, mtow_kg - oew_kg - max_pl))
    tow_b = oew_kg + max_pl + en_b
    pl_c = max(0.0, min(max_pl, mtow_kg - oew_kg - max_en))
    tow_c = oew_kg + pl_c + max_en
    tow_d = oew_kg + max_en

    def _jet_range(tow: float, fuel: float) -> float:
        u_fuel = fuel * (1.0 - reserve_fraction)
        return fuel_breguet_range_km(tow, max(oew_kg, tow - u_fuel), v_cruise_m_s, ld_cr, "jet", tsfc_eff, 0.28, 0.85)

    pr_points = [
        {"id": "A", "label": "Max Payload (Zero Range)", "payload_kg": round(max_pl, 2), "energy_mass_kg": 0.0, "tow_kg": round(oew_kg + max_pl, 2), "range_km": 0.0},
        {"id": "B", "label": "Harmonic (Max Payload @ MTOW)", "payload_kg": round(max_pl, 2), "energy_mass_kg": round(en_b, 2), "tow_kg": round(tow_b, 2), "range_km": round(_jet_range(tow_b, en_b), 2)},
        {"id": "C", "label": "Max Fuel @ MTOW", "payload_kg": round(pl_c, 2), "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_c, 2), "range_km": round(_jet_range(tow_c, max_en), 2)},
        {"id": "D", "label": "Ferry (Zero Payload)", "payload_kg": 0.0, "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_d, 2), "range_km": round(_jet_range(tow_d, max_en), 2)},
    ]

    atm_sub = isa_atmosphere(11000.0)
    v_sub = 0.82 * atm_sub["a_m_s"]
    q_sub = 0.5 * atm_sub["rho_kg_m3"] * v_sub * v_sub
    cl_sub = min(cl_max * 0.8, (0.5 * (tow_d + oew_kg) * G0) / max(1e-6, q_sub * sref_m2))
    k_sub = 1.0 / max(1e-6, pi * ar * oswald_e)
    ld_sub = cl_sub / max(1e-6, cd0 + k_sub * cl_sub * cl_sub)
    sub_ferry_km = fuel_breguet_range_km(tow_d, max(oew_kg, tow_d - max_en * (1.0 - reserve_fraction)), v_sub, ld_sub, "jet", tsfc_kg_n_hr, 0.28, 0.85)

    v_mo_m_s = float(spec.get("v_mo_m_s") or 360.0)
    m_mo = min(2.5, float(spec.get("m_mo") or max(2.0, cruise_mach * 1.25)))
    q_mo = 0.5 * RHO0 * v_mo_m_s * v_mo_m_s
    weight_n = mtow_kg * G0

    def _drag_at(rho: float, a: float, mc: float) -> float:
        v = mc * a
        q = 0.5 * rho * v * v
        cl = weight_n / max(1e-6, q * sref_m2)
        cd = cd0 + _supersonic_cd_wave(mc, cd_wave_peak) + _supersonic_k(mc, ar, oswald_e) * cl * cl
        return q * sref_m2 * cd

    max_dry_m = 0.0

    def _bounds_env(h: float):
        nonlocal max_dry_m
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        m_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max)) / a
        m_vmo = sqrt(2.0 * q_mo / rho) / a
        m_struct = min(m_vmo, m_mo)
        _, dry_hi = find_feasible_interval(lambda mc: _t_dry(sigma, mc) - _drag_at(rho, a, mc), m_stall, m_struct, n_probe=32)
        if dry_hi is not None and dry_hi > max_dry_m:
            max_dry_m = dry_hi
        return m_stall, m_vmo, lambda mc: _t_ab(sigma, mc) - _drag_at(rho, a, mc)

    def _eval_climb(h: float) -> tuple[float, float, float]:
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        v_lo = 1.15 * sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max))
        v_hi = min(sqrt(2.0 * q_mo / rho), m_mo * a)
        if v_hi <= v_lo:
            return 0.0, v_lo, v_lo

        def _grad(v: float) -> float:
            mc = v / a
            return (_t_ab(sigma, mc) - _drag_at(rho, a, mc)) / weight_n

        vy, best_roc = maximize_bounded_1d(lambda v: _grad(v) * v, v_lo, v_hi, n_probe=24)
        vx, _ = maximize_bounded_1d(_grad, v_lo, v_hi, n_probe=24)
        return best_roc, vy, vx

    altitudes = [i * 1000.0 for i in range(21)]
    flight_env = solve_flight_envelope(
        altitudes_m=altitudes,
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
        bounds_at_altitude=_bounds_env,
        n_probe=32,
    )
    climb_ceiling = solve_climb_ceiling(
        altitudes_m=altitudes,
        service_roc=2.54,
        eval_at_altitude=_eval_climb,
    )
    max_ab_m = float(flight_env["max_level_mach"])
    field_perf = field_fn(
        aircraft_class="ga",
        propulsion_type="fuel",
        engine_type="jet",
        mtow_kg=mtow_kg, sref_m2=sref_m2, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
        cd0=cd0, k_induced=k_sub, thrust_sl_n=thrust_sl_dry_n * ab_ratio,
        field_altitude_m=float(spec.get("field_altitude_m", 0.0)),
    )
    extra_lim = []
    if cd_wave_src != "native_evidence":
        extra_lim.append("Wave drag estimated via analytical Sears–Haack scaling; run native OpenVSP WaveDrag for geometry-specific area ruling.")
    return {
        "status": "verified",
        "configuration_model": "supersonic",
        "applicability": applicability,
        "provenance": provenance,
        "fidelity": fidelity_card("perf_supersonic", extra_limitations=extra_lim),
        "inputs_used": {
            "aircraft_class": aircraft_class,
            "propulsion_type": "fuel",
            "engine_type": "jet",
            "mtow_kg": round(mtow_kg, 2),
            "oew_kg": round(oew_kg, 2),
            "sref_m2": round(sref_m2, 3),
            "aspect_ratio": round(ar, 3),
            "cd0": round(cd0, 5),
            "oswald_e": round(oswald_e, 3),
            "cl_cruise": round(cl_cr, 4),
            "ld_cruise": round(ld_cr, 3),
            "cruise_altitude_m": cruise_alt_m,
            "v_cruise_m_s": v_cruise_m_s,
            "cruise_mach": round(cruise_mach, 4),
        },
        "supersonic_summary": {
            "fineness_ratio": round(fineness, 2),
            "afterburner_thrust_ratio": round(ab_ratio, 2),
            "cd_wave_peak": round(cd_wave_peak, 5),
            "cd_wave_cruise": round(cd_w_cr, 5),
            "cd_wave_source": cd_wave_src,
            "k_induced_cruise": round(k_cr, 4),
            "max_dry_mach": round(max_dry_m, 3),
            "max_ab_mach": round(max_ab_m, 3),
            "afterburner_required_in_cruise": ab_in_cruise,
            "subsonic_ferry_range_km": round(sub_ferry_km, 1),
        },
        "payload_range": {
            "propulsion_type": "fuel",
            "ld_cruise": round(ld_cr, 3),
            "oew_kg": round(oew_kg, 2),
            "mtow_kg": round(mtow_kg, 2),
            "points": pr_points,
            "harmonic_range_km": pr_points[1]["range_km"],
            "ferry_range_km": pr_points[3]["range_km"],
        },
        "field_performance": field_perf,
        "climb_ceiling": climb_ceiling,
        "flight_envelope": flight_env,
        "cost_dapca_iv": None,
    }
