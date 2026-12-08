"""Subsonic fixed-wing conceptual performance solvers (Payload-Range, Field, Climb, Envelope)."""
from __future__ import annotations

from math import isfinite, sqrt
from typing import Any

from .atmosphere import (
    G0,
    RHO0,
    electric_battery_range_km,
    fuel_breguet_range_km,
    isa_atmosphere,
    propulsion_lapse,
)
from .performance_solvers import (
    maximize_bounded_1d,
    solve_climb_ceiling,
    solve_flight_envelope,
)


def compute_payload_range(
    *,
    propulsion_type: str,
    engine_type: str,
    mtow_kg: float,
    oew_kg: float,
    max_payload_kg: float,
    max_fuel_or_battery_kg: float,
    v_cruise_m_s: float,
    ld_cruise: float,
    tsfc_kg_n_hr: float,
    bsfc_kg_kw_hr: float,
    eta_prop: float,
    battery_wh_kg: float,
    reserve_fraction: float,
    evtol_hover_wh: float = 0.0,
    include_hover_energy: bool = False,
) -> dict[str, Any]:
    """Compute canonical 4-corner Payload-Range diagram (Points A, B, C, D)."""
    useful_load = max(0.0, mtow_kg - oew_kg)
    max_pl = min(max_payload_kg, useful_load)
    max_en = min(max_fuel_or_battery_kg, useful_load)

    pt_a = {
        "id": "A",
        "label": "Max Payload (Zero Range)",
        "payload_kg": round(max_pl, 2),
        "energy_mass_kg": 0.0,
        "tow_kg": round(oew_kg + max_pl, 2),
        "range_km": 0.0,
    }

    en_b = max(0.0, min(max_en, mtow_kg - oew_kg - max_pl))
    tow_b = oew_kg + max_pl + en_b
    pl_c = max(0.0, min(max_pl, mtow_kg - oew_kg - max_en))
    tow_c = oew_kg + pl_c + max_en
    tow_d = oew_kg + max_en

    def _calc_range(tow: float, en_mass: float) -> float:
        usable_en = en_mass * (1.0 - reserve_fraction)
        if propulsion_type == "fuel":
            return fuel_breguet_range_km(
                tow, max(oew_kg, tow - usable_en), v_cruise_m_s, ld_cruise,
                engine_type, tsfc_kg_n_hr, bsfc_kg_kw_hr, eta_prop,
            )
        return electric_battery_range_km(
            en_mass, tow, ld_cruise, battery_wh_kg, eta_prop, reserve_fraction,
            hover_energy_wh=evtol_hover_wh if (propulsion_type == "evtol" or include_hover_energy) else 0.0,
        )

    pt_b = {
        "id": "B",
        "label": "Harmonic (Max Payload @ MTOW)",
        "payload_kg": round(max_pl, 2),
        "energy_mass_kg": round(en_b, 2),
        "tow_kg": round(tow_b, 2),
        "range_km": round(_calc_range(tow_b, en_b), 2),
    }
    pt_c = {
        "id": "C",
        "label": "Max Energy / Fuel @ MTOW",
        "payload_kg": round(pl_c, 2),
        "energy_mass_kg": round(max_en, 2),
        "tow_kg": round(tow_c, 2),
        "range_km": round(_calc_range(tow_c, max_en), 2),
    }
    pt_d = {
        "id": "D",
        "label": "Ferry (Zero Payload)",
        "payload_kg": 0.0,
        "energy_mass_kg": round(max_en, 2),
        "tow_kg": round(tow_d, 2),
        "range_km": round(_calc_range(tow_d, max_en), 2),
    }

    return {
        "propulsion_type": propulsion_type,
        "ld_cruise": round(ld_cruise, 3),
        "oew_kg": round(oew_kg, 2),
        "mtow_kg": round(mtow_kg, 2),
        "points": [pt_a, pt_b, pt_c, pt_d],
        "harmonic_range_km": pt_b["range_km"],
        "ferry_range_km": pt_d["range_km"],
    }


def compute_field_performance(
    *,
    aircraft_class: str,
    propulsion_type: str,
    engine_type: str = "piston",
    mtow_kg: float,
    sref_m2: float,
    cl_max_to: float,
    cl_max_ldg: float,
    cd0: float,
    k_induced: float,
    thrust_sl_n: float,
    field_altitude_m: float = 0.0,
    mu_roll: float = 0.03,
    mu_brake: float = 0.40,
    landing_weight_fraction: float = 0.90,
    hybrid_power_ratio: float = 0.35,
) -> dict[str, Any]:
    """Conceptual takeoff & landing field length (Raymer Ch. 17 / Gudmundsson)."""
    atm = isa_atmosphere(field_altitude_m)
    rho = atm["rho_kg_m3"]
    sigma = atm["sigma"]
    weight_n = mtow_kg * G0

    if propulsion_type == "evtol" or aircraft_class == "evtol":
        tw_hover = (thrust_sl_n * (max(0.05, sigma) ** (1.0 / 3.0))) / max(1.0, weight_n)
        return {
            "mode": "vtol",
            "field_altitude_m": field_altitude_m,
            "hover_tw_ratio": round(tw_hover, 3),
            "takeoff_ground_roll_m": 0.0,
            "takeoff_total_m": 0.0,
            "landing_ground_roll_m": 0.0,
            "landing_total_m": 0.0,
            "v_stall_to_m_s": round(sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max_to)), 2),
            "v_lof_m_s": 0.0,
            "v_approach_m_s": 0.0,
            "obstacle_height_m": 15.24,
            "note": "eVTOL vertical takeoff/landing pad operation; hover T/W >= 1.25 recommended for OEI/control margin.",
        }

    obstacle_m = 10.67 if aircraft_class == "transport" else 15.24
    v_s_to = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max_to))
    v_lof = 1.15 * v_s_to
    v_avg = 0.707 * v_lof

    q_avg = 0.5 * rho * v_avg * v_avg
    cl_g = 0.35 * cl_max_to
    cd_g = cd0 + k_induced * cl_g * cl_g
    to_speed_factor = 0.83 if (propulsion_type == "fuel" and engine_type == "jet") else 1.0
    to_lapse = propulsion_lapse(propulsion_type, engine_type, sigma, hybrid_power_ratio=hybrid_power_ratio)
    t_avail = thrust_sl_n * to_speed_factor * max(0.05, to_lapse)
    d_avg = q_avg * sref_m2 * cd_g
    l_avg = q_avg * sref_m2 * cl_g
    net_force = t_avail - d_avg - mu_roll * max(0.0, weight_n - l_avg)
    if net_force <= 0.02 * weight_n:
        ground_roll = float("inf")
        takeoff_total = float("inf")
    else:
        a_avg = net_force / mtow_kg
        ground_roll = (v_lof * v_lof) / (2.0 * a_avg)
        s_rot = 2.0 * v_lof
        v_cl = 1.2 * v_s_to
        cl_cl = weight_n / max(1e-6, 0.5 * rho * v_cl * v_cl * sref_m2)
        d_cl = 0.5 * rho * v_cl * v_cl * sref_m2 * (cd0 + k_induced * cl_cl * cl_cl)
        gamma_cl = max(0.03, (t_avail - d_cl) / weight_n)
        s_climb = obstacle_m / gamma_cl
        far_factor = 1.15 if aircraft_class == "transport" else 1.0
        takeoff_total = (ground_roll + s_rot + s_climb) * far_factor

    w_ldg_n = weight_n * max(0.5, min(1.0, landing_weight_fraction))
    m_ldg = w_ldg_n / G0
    v_s_ldg = sqrt(2.0 * w_ldg_n / max(1e-6, rho * sref_m2 * cl_max_ldg))
    v_app = 1.3 * v_s_ldg
    v_td = 1.15 * v_s_ldg
    s_air = (15.24 / 0.0524) if aircraft_class == "transport" else (15.24 / 0.0875)
    s_free = 2.0 * v_td
    v_b_avg = 0.707 * v_td
    q_b = 0.5 * rho * v_b_avg * v_b_avg
    l_b = q_b * sref_m2 * (0.15 * cl_max_ldg)
    d_b = q_b * sref_m2 * (cd0 + 0.04)
    f_brake = d_b + mu_brake * max(0.0, w_ldg_n - l_b)
    s_brake = (v_td * v_td) / (2.0 * max(0.1, f_brake / m_ldg))
    ldg_ground_roll = s_free + s_brake
    ldg_total = (s_air + ldg_ground_roll) * (1.67 if aircraft_class == "transport" else 1.0)

    return {
        "mode": "ctol",
        "field_altitude_m": field_altitude_m,
        "obstacle_height_m": obstacle_m,
        "v_stall_to_m_s": round(v_s_to, 2),
        "v_lof_m_s": round(v_lof, 2),
        "v_approach_m_s": round(v_app, 2),
        "takeoff_ground_roll_m": round(ground_roll, 1) if isfinite(ground_roll) else None,
        "takeoff_total_m": round(takeoff_total, 1) if isfinite(takeoff_total) else None,
        "landing_ground_roll_m": round(ldg_ground_roll, 1),
        "landing_total_m": round(ldg_total, 1),
        "balanced_field_factor_applied": aircraft_class == "transport",
    }


def _thrust_available(
    propulsion_type: str,
    engine_type: str,
    thrust_sl_n: float,
    power_sl_w: float,
    eta_prop: float,
    sigma: float,
    v_m_s: float,
) -> float:
    lapse = propulsion_lapse(propulsion_type, engine_type, sigma)
    if propulsion_type == "fuel" and engine_type == "jet":
        return thrust_sl_n * lapse
    p_avail = power_sl_w * lapse * eta_prop
    t_from_p = p_avail / max(5.0, v_m_s)
    return min(thrust_sl_n * max(0.15, lapse), t_from_p) if thrust_sl_n > 0 else t_from_p


def compute_climb_ceiling(
    *,
    aircraft_class: str,
    propulsion_type: str,
    engine_type: str,
    mtow_kg: float,
    sref_m2: float,
    cl_max: float,
    cd0: float,
    k_induced: float,
    thrust_sl_n: float,
    power_sl_w: float,
    eta_prop: float,
    v_mo_m_s: float,
    m_mo: float,
) -> dict[str, Any]:
    """Compute ROC(h), Vy(h), Vx(h), service/absolute ceiling, and time-to-climb via SciPy."""
    weight_n = mtow_kg * G0
    service_roc = 2.54 if aircraft_class == "transport" else 0.508

    def _eval(h: float) -> tuple[float, float, float]:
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
            thrust = _thrust_available(propulsion_type, engine_type, thrust_sl_n, power_sl_w, eta_prop, sigma, v)
            return (thrust - drag) / weight_n

        vy, best_roc = maximize_bounded_1d(lambda v: _grad(v) * v, v_lo, v_hi)
        vx, _ = maximize_bounded_1d(_grad, v_lo, v_hi)
        return best_roc, vy, vx

    return solve_climb_ceiling(
        altitudes_m=[i * 1000.0 for i in range(19)],
        service_roc=service_roc,
        eval_at_altitude=_eval,
    )


def compute_flight_envelope(
    *,
    propulsion_type: str,
    engine_type: str,
    mtow_kg: float,
    sref_m2: float,
    cl_max: float,
    cd0: float,
    k_induced: float,
    thrust_sl_n: float,
    power_sl_w: float,
    eta_prop: float,
    v_mo_m_s: float,
    m_mo: float,
) -> dict[str, Any]:
    """Compute closed Altitude-Mach (h-M) level-flight envelope via SciPy `brentq`."""
    weight_n = mtow_kg * G0
    q_mo = 0.5 * RHO0 * v_mo_m_s * v_mo_m_s

    def _bounds(h: float):
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        m_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max)) / a
        m_vmo = sqrt(2.0 * q_mo / rho) / a

        def _excess(m_cur: float) -> float:
            v = m_cur * a
            q = 0.5 * rho * v * v
            cl = weight_n / max(1e-6, q * sref_m2)
            drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
            return _thrust_available(propulsion_type, engine_type, thrust_sl_n, power_sl_w, eta_prop, sigma, v) - drag

        return m_stall, m_vmo, _excess

    return solve_flight_envelope(
        altitudes_m=[i * 1000.0 for i in range(19)],
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
        bounds_at_altitude=_bounds,
    )
