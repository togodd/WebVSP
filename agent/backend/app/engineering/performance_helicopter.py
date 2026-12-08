"""Rotorcraft / helicopter forward-flight conceptual performance solver (Phase A · C4)."""
from __future__ import annotations

from math import pi, sqrt
from typing import Any

from .atmosphere import (
    G0,
    RHO0,
    fuel_breguet_range_km,
    isa_atmosphere,
)
from .atmosphere import (
    core_lapse as _core_lapse,
)
from .fidelity import fidelity_card
from .performance_solvers import (
    find_feasible_interval,
    find_root_altitude,
    maximize_bounded_1d,
    minimize_bounded_1d,
    solve_climb_ceiling,
)


def _heli_shaft_power_w(
    mass_kg: float,
    v_m_s: float,
    rho: float,
    area_m2: float,
    solidity: float,
    cd0_blade: float,
    v_tip: float,
    f_e_m2: float,
    kappa: float = 1.15,
    eta_mech: float = 0.87,
) -> tuple[float, float, float, float]:
    """Return (p_induced_w, p_profile_w, p_parasite_w, p_total_shaft_w)."""
    weight_n = mass_kg * G0
    vh = sqrt(weight_n / max(1e-6, 2.0 * rho * area_m2))
    v2 = v_m_s * v_m_s
    vh4 = vh ** 4
    vi = sqrt(max(0.0, (-v2 + sqrt(v2 * v2 + 4.0 * vh4)) / 2.0))
    p_ind = kappa * weight_n * vi
    mu = v_m_s / max(1.0, v_tip)
    p_prof = 0.125 * rho * area_m2 * solidity * cd0_blade * (v_tip ** 3) * (1.0 + 4.65 * mu * mu)
    p_par = 0.5 * rho * (v_m_s ** 3) * f_e_m2
    p_tot = (p_ind + p_prof + p_par) / max(0.3, eta_mech)
    return p_ind, p_prof, p_par, p_tot


def analyze_helicopter_performance(
    *,
    spec: dict[str, Any],
    applicability: dict[str, Any],
    provenance: dict[str, str],
    propulsion_type: str,
    engine_type: str,
    mtow_kg: float,
    oew_kg: float,
    max_payload_kg: float,
    max_energy_kg: float,
    cruise_alt_m: float,
    bsfc_kg_kw_hr: float,
    battery_wh_kg: float,
    reserve_fraction: float,
) -> dict[str, Any]:
    """Glauert forward-flight rotorcraft power bucket, hover OGE ceiling, and range."""
    weight_n = mtow_kg * G0
    n_rotors = max(1, int(spec["n_rotors"])) if spec.get("n_rotors") is not None else 1
    if spec.get("rotor_diameter_m") is not None:
        rotor_d = float(spec["rotor_diameter_m"])
        provenance["rotor_diameter_m"] = "user_input"
    else:
        rotor_d = sqrt(4.0 * weight_n / (pi * 150.0 * n_rotors))
        provenance["rotor_diameter_m"] = "explicit_assumption"
    area_m2 = n_rotors * pi * (0.5 * rotor_d) ** 2
    disk_loading_pa = weight_n / max(1e-6, area_m2)

    solidity = float(spec.get("rotor_solidity") or (0.085 if n_rotors > 1 else 0.045))
    v_tip = float(spec.get("rotor_tip_speed_m_s") or (115.0 if n_rotors > 1 else 210.0))
    cd0_blade = float(spec["blade_cd0"]) if spec.get("blade_cd0") is not None else (0.015 if n_rotors > 1 else 0.010)
    kappa = float(spec["induced_power_factor"]) if spec.get("induced_power_factor") is not None else 1.15
    eta_mech = max(
        0.3,
        float(spec["drivetrain_efficiency"])
        if spec.get("drivetrain_efficiency") is not None
        else (0.82 if (n_rotors > 1 and propulsion_type == "electric") else 0.87),
    )
    if spec.get("equiv_flat_plate_area_m2") is not None:
        f_e = float(spec["equiv_flat_plate_area_m2"])
        provenance["equiv_flat_plate_area_m2"] = "user_input"
    else:
        f_e = max(0.03, 0.008 * (mtow_kg ** 0.67))
        provenance["equiv_flat_plate_area_m2"] = "explicit_assumption"

    def _p_req(mass: float, v: float, rho: float) -> float:
        return _heli_shaft_power_w(mass, v, rho, area_m2, solidity, cd0_blade, v_tip, f_e, kappa=kappa, eta_mech=eta_mech)[3]

    if spec.get("power_sl_kw") is not None:
        power_sl_w = float(spec["power_sl_kw"]) * 1000.0
        provenance["power_sl_kw"] = "user_input"
    else:
        power_sl_w = _p_req(mtow_kg, 0.0, RHO0) * 1.18
        provenance["power_sl_kw"] = "explicit_assumption"

    atm_cr = isa_atmosphere(cruise_alt_m)
    v_ne_phys = min(0.40 * v_tip, max(35.0, 0.85 * atm_cr["a_m_s"] - v_tip))
    v_ne = min(v_ne_phys, float(spec["v_mo_m_s"])) if spec.get("v_mo_m_s") else v_ne_phys

    def _p_avail(sigma: float) -> float:
        if propulsion_type == "electric":
            return power_sl_w
        if propulsion_type == "hybrid":
            hp = float(spec.get("hybrid_power_ratio") or 0.35)
            return power_sl_w * (hp + (1.0 - hp) * _core_lapse(engine_type, sigma))
        return power_sl_w * _core_lapse(engine_type, sigma)

    n_pts = 36
    power_curve: list[dict[str, float]] = []
    for i in range(n_pts + 1):
        v = v_ne * (i / n_pts)
        pi_w, p0_w, pp_w, pt_w = _heli_shaft_power_w(
            mtow_kg, v, RHO0, area_m2, solidity, cd0_blade, v_tip, f_e, kappa=kappa, eta_mech=eta_mech,
        )
        power_curve.append({
            "v_m_s": round(v, 2),
            "mu": round(v / v_tip, 4),
            "p_induced_kw": round(pi_w / 1000.0, 3),
            "p_profile_kw": round(p0_w / 1000.0, 3),
            "p_parasite_kw": round(pp_w / 1000.0, 3),
            "p_total_kw": round(pt_w / 1000.0, 3),
            "p_avail_sl_kw": round(power_sl_w / 1000.0, 3),
        })

    p_hover_w = _p_req(mtow_kg, 0.0, RHO0)
    p_hover_kw = round(p_hover_w / 1000.0, 3)
    v_be, p_min_w = minimize_bounded_1d(lambda v: _p_req(mtow_kg, v, RHO0), 0.0, v_ne)
    _, v_max_feas = find_feasible_interval(lambda v: power_sl_w - _p_req(mtow_kg, v, RHO0), 0.0, v_ne)
    v_max_level = v_max_feas if v_max_feas is not None else 0.0
    v_br_hi = max(5.0, min(v_ne, v_max_level if v_max_level >= 5.0 else v_ne))
    v_br, _ = minimize_bounded_1d(lambda v: _p_req(mtow_kg, v, RHO0) / max(1.0, v), min(2.0, v_br_hi * 0.25), v_br_hi)
    p_br_sl_kw = _p_req(mtow_kg, v_br, RHO0) / 1000.0

    def _hover_excess(h: float) -> float:
        atm = isa_atmosphere(h)
        return _p_avail(atm["sigma"]) - _p_req(mtow_kg, 0.0, atm["rho_kg_m3"])

    hover_ceiling_m = 0.0
    if _hover_excess(0.0) >= 0.0:
        prev_h = 0.0
        for step in range(1, 37):
            h = step * 250.0
            if _hover_excess(h) <= 0.0:
                hover_ceiling_m = find_root_altitude(_hover_excess, prev_h, h, target=0.0)
                break
            hover_ceiling_m = h
            prev_h = h

    def _eval_climb(h: float) -> tuple[float, float, float]:
        atm = isa_atmosphere(h)
        pa = _p_avail(atm["sigma"])
        rho_h = atm["rho_kg_m3"]
        vy, best_roc = maximize_bounded_1d(
            lambda v: ((pa - _p_req(mtow_kg, v, rho_h)) * eta_mech) / weight_n,
            0.0,
            v_ne,
        )
        return best_roc, vy, vy

    climb_ceiling = solve_climb_ceiling(
        altitudes_m=[step * 500.0 for step in range(19)],
        service_roc=0.508,
        eval_at_altitude=_eval_climb,
    )
    service_ceiling_m = float(climb_ceiling["service_ceiling_m"])
    eval_alt = min(max(0.0, cruise_alt_m), max(0.0, service_ceiling_m * 0.8))
    rho_cr = isa_atmosphere(eval_alt)["rho_kg_m3"]

    useful = max(0.0, mtow_kg - oew_kg)
    max_pl = min(max_payload_kg, useful)
    max_en = min(max_energy_kg, useful)
    en_b = max(0.0, min(max_en, mtow_kg - oew_kg - max_pl))
    pl_c = max(0.0, min(max_pl, mtow_kg - oew_kg - max_en))

    def _hybrid_split(en_mass: float) -> tuple[float, float]:
        raw_cap = spec.get("hybrid_battery_mass_kg")
        batt_cap = float(raw_cap) if raw_cap is not None else max_en * 0.40
        batt_m = max(0.0, min(batt_cap, en_mass))
        fuel_m = max(0.0, en_mass - batt_m)
        return batt_m, fuel_m

    def _heli_range_km(tow: float, en_mass: float) -> float:
        if en_mass <= 0 or tow <= 0:
            return 0.0
        p_req = _p_req(tow, v_br, rho_cr)
        ld_eq = (tow * G0 * v_br) / max(1.0, p_req)
        if propulsion_type == "electric":
            usable_wh = en_mass * battery_wh_kg * (1.0 - reserve_fraction)
            return max(0.0, (usable_wh / max(1.0, p_req)) * v_br * 3.6)
        if propulsion_type == "hybrid":
            batt_m, fuel_m = _hybrid_split(en_mass)
            r_elec = (batt_m * battery_wh_kg * (1.0 - reserve_fraction) / max(1.0, p_req)) * v_br * 3.6
            r_fuel = fuel_breguet_range_km(
                tow, max(oew_kg + batt_m, tow - fuel_m * (1.0 - reserve_fraction)),
                v_br, ld_eq, "piston", 0.062, bsfc_kg_kw_hr, 1.0,
            )
            return r_elec + r_fuel
        return fuel_breguet_range_km(
            tow, max(oew_kg, tow - en_mass * (1.0 - reserve_fraction)), v_br, ld_eq, "piston", 0.062, bsfc_kg_kw_hr, 1.0,
        )

    p_br_mtow = _p_req(mtow_kg, v_br, rho_cr)
    ld_eq_mtow = (mtow_kg * G0 * v_br) / max(1.0, p_br_mtow)

    def _endurance_min(en_mass: float, p_w: float) -> float:
        if en_mass <= 0.0 or p_w <= 1.0:
            return 0.0
        usable_scale = max(0.0, 1.0 - reserve_fraction)
        if propulsion_type == "electric":
            return max(0.0, 60.0 * (en_mass * usable_scale * battery_wh_kg) / p_w)
        p_kw = p_w / 1000.0
        if propulsion_type == "hybrid":
            batt_m, fuel_m = _hybrid_split(en_mass)
            t_elec = 60.0 * (batt_m * usable_scale * battery_wh_kg) / p_w
            t_fuel = 60.0 * (fuel_m * usable_scale) / max(1e-6, bsfc_kg_kw_hr * p_kw)
            return max(0.0, t_elec + t_fuel)
        return max(0.0, 60.0 * (en_mass * usable_scale) / max(1e-6, bsfc_kg_kw_hr * p_kw))

    en_mtow_for_hover = en_b if en_b > 0 else max_en
    hover_end_mtow_min = _endurance_min(en_mtow_for_hover, p_hover_w)
    p_hover_empty_w = _p_req(max(oew_kg + max_en, 0.1), 0.0, RHO0)
    hover_end_empty_min = _endurance_min(max_en, p_hover_empty_w)
    max_end_min = _endurance_min(en_mtow_for_hover, p_min_w)

    pr_points = [
        {"id": "A", "label": "Max Payload (Zero Range)", "payload_kg": round(max_pl, 2), "energy_mass_kg": 0.0, "tow_kg": round(oew_kg + max_pl, 2), "range_km": 0.0},
        {"id": "B", "label": "Harmonic (Max Payload @ MTOW)", "payload_kg": round(max_pl, 2), "energy_mass_kg": round(en_b, 2), "tow_kg": round(oew_kg + max_pl + en_b, 2), "range_km": round(_heli_range_km(oew_kg + max_pl + en_b, en_b), 2)},
        {"id": "C", "label": "Max Energy / Fuel @ MTOW", "payload_kg": round(pl_c, 2), "energy_mass_kg": round(max_en, 2), "tow_kg": round(oew_kg + pl_c + max_en, 2), "range_km": round(_heli_range_km(oew_kg + pl_c + max_en, max_en), 2)},
        {"id": "D", "label": "Ferry (Zero Payload)", "payload_kg": 0.0, "energy_mass_kg": round(max_en, 2), "tow_kg": round(oew_kg + max_en, 2), "range_km": round(_heli_range_km(oew_kg + max_en, max_en), 2)},
    ]

    field_alt = float(spec.get("field_altitude_m", 0.0))
    atm_fld = isa_atmosphere(field_alt)
    p_hov_fld_w = _p_req(mtow_kg, 0.0, atm_fld["rho_kg_m3"])
    p_av_fld_w = _p_avail(atm_fld["sigma"])
    hover_power_ratio_fld = p_av_fld_w / max(1.0, p_hov_fld_w)
    hover_tw_fld = hover_power_ratio_fld ** (2.0 / 3.0)
    atm_eval = isa_atmosphere(eval_alt)
    return {
        "status": "verified",
        "configuration_model": "helicopter",
        "applicability": applicability,
        "provenance": provenance,
        "fidelity": fidelity_card("perf_helicopter"),
        "inputs_used": {
            "aircraft_class": "helicopter",
            "propulsion_type": propulsion_type,
            "engine_type": engine_type,
            "mtow_kg": round(mtow_kg, 2),
            "oew_kg": round(oew_kg, 2),
            "sref_m2": round(area_m2, 3),
            "n_rotors": n_rotors,
            "rotor_diameter_m": round(rotor_d, 3),
            "rotor_solidity": round(solidity, 4),
            "aspect_ratio": None,
            "cd0": round(cd0_blade, 5),
            "oswald_e": None,
            "cl_cruise": 0.0,
            "ld_cruise": round(ld_eq_mtow, 3),
            "cruise_altitude_m": round(eval_alt, 1),
            "v_cruise_m_s": round(v_br, 2),
            "cruise_mach": round(v_br / atm_eval["a_m_s"], 4),
        },
        "helicopter_power": {
            "n_rotors": n_rotors,
            "rotor_diameter_m": round(rotor_d, 3),
            "disk_area_m2": round(area_m2, 3),
            "disk_loading_pa": round(disk_loading_pa, 2),
            "rotor_solidity": round(solidity, 4),
            "rotor_tip_speed_m_s": round(v_tip, 1),
            "equiv_flat_plate_area_m2": round(f_e, 3),
            "power_sl_kw": round(power_sl_w / 1000.0, 3),
            "p_hover_oge_kw": p_hover_kw,
            "hover_power_margin": round((power_sl_w / 1000.0) / max(1e-3, p_hover_kw), 3),
            "hover_ceiling_oge_m": round(hover_ceiling_m, 0),
            "hover_endurance_mtow_min": round(hover_end_mtow_min, 2),
            "hover_endurance_empty_min": round(hover_end_empty_min, 2),
            "max_endurance_min": round(max_end_min, 2),
            "p_min_kw": round(p_min_w / 1000.0, 3),
            "v_best_endurance_m_s": round(v_be, 2),
            "v_best_range_m_s": round(v_br, 2),
            "p_best_range_kw": round(p_br_sl_kw, 3),
            "v_max_level_m_s": round(v_max_level, 2),
            "v_ne_m_s": round(v_ne, 2),
            "equivalent_ld_cruise": round(ld_eq_mtow, 2),
            "power_curve": power_curve,
        },
        "payload_range": {
            "propulsion_type": propulsion_type,
            "ld_cruise": round(ld_eq_mtow, 3),
            "oew_kg": round(oew_kg, 2),
            "mtow_kg": round(mtow_kg, 2),
            "points": pr_points,
            "harmonic_range_km": pr_points[1]["range_km"],
            "ferry_range_km": pr_points[3]["range_km"],
        },
        "field_performance": {
            "mode": "vtol",
            "field_altitude_m": field_alt,
            "hover_tw_ratio": round(hover_tw_fld, 3),
            "hover_power_ratio": round(hover_power_ratio_fld, 3),
            "takeoff_ground_roll_m": 0.0,
            "takeoff_total_m": 0.0,
            "landing_ground_roll_m": 0.0,
            "landing_total_m": 0.0,
            "v_stall_to_m_s": 0.0,
            "v_lof_m_s": 0.0,
            "v_approach_m_s": 0.0,
            "obstacle_height_m": 15.24,
            "note": f"Helicopter OGE vertical hover T/W = {hover_tw_fld:.2f} (P_avail/P_hover = {hover_power_ratio_fld:.2f} @ {field_alt:.0f} m); OGE hover ceiling ≈ {hover_ceiling_m:.0f} m.",
        },
        "climb_ceiling": climb_ceiling,
        "flight_envelope": None,
        "cost_dapca_iv": None,
    }
