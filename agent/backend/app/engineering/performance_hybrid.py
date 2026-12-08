"""Parallel hybrid-electric fixed-wing conceptual performance solver (Phase A · C4)."""
from __future__ import annotations

from math import sqrt
from typing import Any

from .atmosphere import (
    FUEL_LHV_WH_KG,
    G0,
    RHO0,
    electric_battery_range_km,
    fuel_breguet_range_km,
    isa_atmosphere,
)
from .atmosphere import (
    core_lapse as _core_lapse,
)
from .fidelity import fidelity_card
from .performance_solvers import (
    maximize_bounded_1d,
    solve_climb_ceiling,
    solve_flight_envelope,
)


def analyze_hybrid_performance(
    *,
    spec: dict[str, Any],
    applicability: dict[str, Any],
    provenance: dict[str, str],
    aircraft_class: str,
    engine_type: str,
    mtow_kg: float,
    oew_kg: float,
    max_payload_kg: float,
    max_energy_kg: float,
    sref_m2: float,
    ar: float,
    cd0: float,
    oswald_e: float,
    k_induced: float,
    cl_cr: float,
    ld_cruise: float,
    cl_max: float,
    cl_max_to: float,
    cl_max_ldg: float,
    thrust_sl_n: float,
    power_sl_w: float,
    eta_prop: float,
    tsfc_kg_n_hr: float,
    bsfc_kg_kw_hr: float,
    battery_wh_kg: float,
    reserve_fraction: float,
    cruise_alt_m: float,
    v_cruise_m_s: float,
    cruise_mach: float,
    v_mo_m_s: float,
    m_mo: float,
    field_fn: Any,
) -> dict[str, Any]:
    """Parallel hybrid-electric fixed-wing performance with dual battery + fuel accounting."""
    hp = max(0.05, min(0.90, float(spec.get("hybrid_power_ratio") if spec.get("hybrid_power_ratio") is not None else 0.35)))
    useful = max(0.0, mtow_kg - oew_kg)
    max_pl = min(max_payload_kg, useful)
    max_en = min(max_energy_kg, useful)
    batt_cap = float(spec.get("hybrid_battery_mass_kg") if spec.get("hybrid_battery_mass_kg") is not None else max_en * 0.40)
    batt_cap = max(0.0, min(max_en, batt_cap))
    fuel_cap = max(0.0, max_en - batt_cap)

    e_batt_tot_kwh = (batt_cap * battery_wh_kg) / 1000.0
    e_fuel_tot_kwh = (fuel_cap * FUEL_LHV_WH_KG) / 1000.0
    he = e_batt_tot_kwh / max(1e-6, e_batt_tot_kwh + e_fuel_tot_kwh)

    eta_elec = eta_prop * 0.90
    eff_hp = hp if batt_cap > 0.0 else 0.0
    evtol_hover_wh = float(spec.get("evtol_hover_wh", 0.0)) if aircraft_class == "evtol" else 0.0

    def _split_range(tow: float, en_mass: float) -> tuple[float, float, float]:
        batt_m = min(batt_cap, en_mass)
        fuel_m = max(0.0, en_mass - batt_m)
        r_e = electric_battery_range_km(
            batt_m, tow, ld_cruise, battery_wh_kg, eta_elec, reserve_fraction,
            hover_energy_wh=evtol_hover_wh,
        )
        usable_f = fuel_m * (1.0 - reserve_fraction)
        w_end = max(oew_kg + batt_m, tow - usable_f)
        r_f = fuel_breguet_range_km(tow, w_end, v_cruise_m_s, ld_cruise, engine_type, tsfc_kg_n_hr, bsfc_kg_kw_hr, eta_prop)
        return r_e, r_f, r_e + r_f

    en_b = max(0.0, min(max_en, mtow_kg - oew_kg - max_pl))
    tow_b = oew_kg + max_pl + en_b
    pl_c = max(0.0, min(max_pl, mtow_kg - oew_kg - max_en))
    tow_c = oew_kg + pl_c + max_en
    tow_d = oew_kg + max_en

    re_b, rf_b, rt_b = _split_range(tow_b, en_b)
    _, _, rt_c = _split_range(tow_c, max_en)
    re_d, rf_d, rt_d = _split_range(tow_d, max_en)

    pr_points = [
        {"id": "A", "label": "Max Payload (Zero Range)", "payload_kg": round(max_pl, 2), "energy_mass_kg": 0.0, "tow_kg": round(oew_kg + max_pl, 2), "range_km": 0.0},
        {"id": "B", "label": "Harmonic (Max Payload @ MTOW)", "payload_kg": round(max_pl, 2), "energy_mass_kg": round(en_b, 2), "tow_kg": round(tow_b, 2), "range_km": round(rt_b, 2)},
        {"id": "C", "label": "Max Energy @ MTOW", "payload_kg": round(pl_c, 2), "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_c, 2), "range_km": round(rt_c, 2)},
        {"id": "D", "label": "Ferry (Zero Payload)", "payload_kg": 0.0, "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_d, 2), "range_km": round(rt_d, 2)},
    ]

    fwd_thrust_sl_n = min(thrust_sl_n, 0.40 * mtow_kg * G0) if aircraft_class == "evtol" else thrust_sl_n
    weight_n = mtow_kg * G0
    q_mo = 0.5 * RHO0 * v_mo_m_s * v_mo_m_s

    def _hyb_thrust(sigma: float, v: float) -> float:
        lapse = eff_hp * 1.0 + (1.0 - eff_hp) * _core_lapse(engine_type, sigma)
        if engine_type == "jet":
            return fwd_thrust_sl_n * lapse
        p_av = power_sl_w * lapse * eta_prop
        t_p = p_av / max(5.0, v)
        return min(fwd_thrust_sl_n * max(0.20, lapse), t_p) if fwd_thrust_sl_n > 0 else t_p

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
            return (_hyb_thrust(sigma, v) - drag) / weight_n

        vy, best_roc = maximize_bounded_1d(lambda v: _grad(v) * v, v_lo, v_hi)
        vx, _ = maximize_bounded_1d(_grad, v_lo, v_hi)
        return best_roc, vy, vx

    def _bounds_env(h: float):
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        m_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max)) / a
        m_vmo = sqrt(2.0 * q_mo / rho) / a

        def _excess(mc: float) -> float:
            v = mc * a
            q = 0.5 * rho * v * v
            cl = weight_n / max(1e-6, q * sref_m2)
            drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
            return _hyb_thrust(sigma, v) - drag

        return m_stall, m_vmo, _excess

    altitudes = [i * 1000.0 for i in range(19)]
    climb_ceiling = solve_climb_ceiling(
        altitudes_m=altitudes,
        service_roc=2.54 if aircraft_class == "transport" else 0.508,
        eval_at_altitude=_eval_climb,
    )
    flight_env = solve_flight_envelope(
        altitudes_m=altitudes,
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
        bounds_at_altitude=_bounds_env,
    )
    field_class = aircraft_class if aircraft_class in {"transport", "evtol"} else "ga"
    field_perf = field_fn(
        aircraft_class=field_class,
        propulsion_type="hybrid",
        engine_type=engine_type,
        mtow_kg=mtow_kg, sref_m2=sref_m2, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
        cd0=cd0, k_induced=k_induced, thrust_sl_n=thrust_sl_n,
        field_altitude_m=float(spec.get("field_altitude_m", 0.0)),
        hybrid_power_ratio=eff_hp,
    )
    return {
        "status": "verified",
        "configuration_model": "hybrid",
        "applicability": applicability,
        "provenance": provenance,
        "fidelity": fidelity_card("perf_hybrid"),
        "inputs_used": {
            "aircraft_class": aircraft_class,
            "propulsion_type": "hybrid",
            "engine_type": engine_type,
            "mtow_kg": round(mtow_kg, 2),
            "oew_kg": round(oew_kg, 2),
            "sref_m2": round(sref_m2, 3),
            "aspect_ratio": round(ar, 3),
            "cd0": round(cd0, 5),
            "oswald_e": round(oswald_e, 3),
            "cl_cruise": round(cl_cr, 4),
            "ld_cruise": round(ld_cruise, 3),
            "cruise_altitude_m": cruise_alt_m,
            "v_cruise_m_s": v_cruise_m_s,
            "cruise_mach": round(cruise_mach, 4),
        },
        "hybrid_summary": {
            "power_hybridization_hp": round(hp, 3),
            "energy_hybridization_he": round(he, 4),
            "battery_mass_kg": round(batt_cap, 2),
            "fuel_mass_kg": round(fuel_cap, 2),
            "battery_energy_kwh": round(e_batt_tot_kwh, 2),
            "fuel_thermal_energy_kwh": round(e_fuel_tot_kwh, 1),
            "electric_only_harmonic_km": round(re_b, 2),
            "fuel_harmonic_km": round(rf_b, 2),
            "electric_only_ferry_km": round(re_d, 2),
            "fuel_ferry_km": round(rf_d, 2),
        },
        "payload_range": {
            "propulsion_type": "hybrid",
            "ld_cruise": round(ld_cruise, 3),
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
