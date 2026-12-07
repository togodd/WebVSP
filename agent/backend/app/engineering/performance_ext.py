"""Cross-configuration conceptual performance models (Phase A · M4 / C4).

Implements physics-grounded solvers for the four C4 vehicle regimes:
  1. Unpowered Sailplane / Glider (`analyze_glider_performance`)
  2. Rotorcraft / Helicopter Forward Flight (`analyze_helicopter_performance`)
  3. Parallel Hybrid-Electric Fixed-Wing (`analyze_hybrid_performance`)
  4. Supersonic Fixed-Wing (`analyze_supersonic_performance`)

All internal math uses SI units. Imports no symbols from `performance.py` to
keep the Python module DAG strictly acyclic.
"""
from __future__ import annotations

from math import exp, log, pi, sqrt
from typing import Any

from .fidelity import fidelity_card

G0 = 9.80665
R_AIR = 287.05287
GAMMA_AIR = 1.4
RHO0 = 1.225
T0 = 288.15
P0 = 101325.0
FUEL_LHV_WH_KG = 11900.0  # Jet-A / Avgas lower heating value (~42.8 MJ/kg)


def isa_atmosphere(altitude_m: float) -> dict[str, float]:
    """US Standard Atmosphere 1976 (troposphere 0-11 km, lower stratosphere 11-20 km)."""
    h = max(-500.0, min(20000.0, float(altitude_m)))
    if h <= 11000.0:
        temp = T0 - 0.0065 * h
        pres = P0 * (temp / T0) ** 5.2558797
    else:
        t11 = T0 - 0.0065 * 11000.0
        p11 = P0 * (t11 / T0) ** 5.2558797
        temp = t11
        pres = p11 * exp(-G0 * (h - 11000.0) / (R_AIR * t11))
    rho = pres / (R_AIR * temp)
    a = sqrt(GAMMA_AIR * R_AIR * temp)
    return {"altitude_m": h, "T_k": temp, "p_pa": pres, "rho_kg_m3": rho, "a_m_s": a, "sigma": rho / RHO0}


def fuel_breguet_range_km(
    w_start_kg: float,
    w_end_kg: float,
    v_cruise_m_s: float,
    ld_cruise: float,
    engine_type: str,
    tsfc_kg_n_hr: float,
    bsfc_kg_kw_hr: float,
    eta_p: float,
) -> float:
    if w_start_kg <= w_end_kg or w_end_kg <= 0 or ld_cruise <= 0 or v_cruise_m_s <= 0:
        return 0.0
    ratio = w_start_kg / w_end_kg
    if engine_type == "jet":
        c_t = tsfc_kg_n_hr / 3600.0
        if c_t <= 0:
            return 0.0
        range_m = (v_cruise_m_s / (G0 * c_t)) * ld_cruise * log(ratio)
    else:
        c_p = bsfc_kg_kw_hr / (1000.0 * 3600.0)
        if c_p <= 0 or eta_p <= 0:
            return 0.0
        range_m = (eta_p / (G0 * c_p)) * ld_cruise * log(ratio)
    return max(0.0, range_m / 1000.0)


def electric_battery_range_km(
    battery_kg: float,
    mtow_kg: float,
    ld_cruise: float,
    specific_energy_wh_kg: float,
    eta_total: float,
    reserve_fraction: float,
    hover_energy_wh: float = 0.0,
) -> float:
    if battery_kg <= 0 or mtow_kg <= 0 or ld_cruise <= 0:
        return 0.0
    usable_wh = max(0.0, battery_kg * specific_energy_wh_kg * (1.0 - reserve_fraction) - hover_energy_wh)
    usable_j = usable_wh * 3600.0
    range_m = (usable_j * eta_total * ld_cruise) / (mtow_kg * G0)
    return max(0.0, range_m / 1000.0)


def _core_lapse(engine_type: str, sigma: float) -> float:
    if engine_type == "piston":
        return max(0.0, (sigma - 0.117) / 0.883)
    if engine_type == "jet":
        return sigma ** 0.70
    return sigma ** 0.85


# ---------------------------------------------------------------------------
# 1. Unpowered Sailplane / Glider
# ---------------------------------------------------------------------------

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
    """Equilibrium unpowered sailplane glide polar, minimum sink, and MacCready STF."""
    k_ind = 1.0 / max(1e-6, pi * ar * oswald_e)
    weight_n = mtow_kg * G0
    ws_pa = weight_n / max(1e-6, sref_m2)
    atm0 = isa_atmosphere(0.0)
    rho0 = atm0["rho_kg_m3"]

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

    # Sample speed polar from 1.02*V_stall to V_NE at sea-level equivalent airspeed (EAS)
    n_pts = 36
    v_lo = 1.02 * v_stall
    polar_points: list[dict[str, float]] = []
    for i in range(n_pts + 1):
        v = v_lo + (v_ne - v_lo) * (i / n_pts)
        q = 0.5 * rho0 * v * v
        cl = ws_pa / max(1e-6, q)
        cd = cd0 + k_ind * cl * cl
        ld = cl / max(1e-6, cd)
        sink = v / max(1e-6, ld)
        polar_points.append({
            "v_m_s": round(v, 2),
            "cl": round(cl, 4),
            "cd": round(cd, 5),
            "ld": round(ld, 2),
            "sink_m_s": round(sink, 3),
        })

    # MacCready optimal speed-to-fly across thermal climb strengths 0..4 m/s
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
            best_pt = max(
                polar_points,
                key=lambda p: (p["v_m_s"] * w_th) / (w_th + p["sink_m_s"]),
            )
            v_xc = (best_pt["v_m_s"] * w_th) / (w_th + best_pt["sink_m_s"])
            maccready.append({
                "thermal_climb_m_s": w_th,
                "v_stf_m_s": best_pt["v_m_s"],
                "sink_at_stf_m_s": best_pt["sink_m_s"],
                "avg_xc_speed_m_s": round(v_xc, 2),
            })

    q_cr = 0.5 * rho0 * max(v_lo, v_cruise_m_s) ** 2
    cl_cr = ws_pa / max(1e-6, q_cr)
    ld_cr = cl_cr / max(1e-6, cd0 + k_ind * cl_cr * cl_cr)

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
            "v_cruise_m_s": round(v_bg, 2),
            "cruise_mach": round(v_bg / atm0["a_m_s"], 4),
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


# ---------------------------------------------------------------------------
# 2. Rotorcraft / Helicopter Forward Flight (Glauert Momentum + Profile + Parasite)
# ---------------------------------------------------------------------------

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
    if spec.get("rotor_diameter_m") is not None:
        rotor_d = float(spec["rotor_diameter_m"])
        provenance["rotor_diameter_m"] = "user_input"
    else:
        # Typical conceptual helicopter disk loading ~150 Pa
        rotor_d = sqrt(4.0 * weight_n / (pi * 150.0))
        provenance["rotor_diameter_m"] = "explicit_assumption"
    area_m2 = pi * (0.5 * rotor_d) ** 2
    disk_loading_pa = weight_n / max(1e-6, area_m2)

    solidity = float(spec.get("rotor_solidity") or 0.045)
    v_tip = float(spec.get("rotor_tip_speed_m_s") or 210.0)
    cd0_blade = 0.010
    if spec.get("equiv_flat_plate_area_m2") is not None:
        f_e = float(spec["equiv_flat_plate_area_m2"])
        provenance["equiv_flat_plate_area_m2"] = "user_input"
    else:
        f_e = max(0.15, 0.008 * (mtow_kg ** 0.67))
        provenance["equiv_flat_plate_area_m2"] = "explicit_assumption"

    if spec.get("power_sl_kw") is not None:
        power_sl_w = float(spec["power_sl_kw"]) * 1000.0
        provenance["power_sl_kw"] = "user_input"
    else:
        # Size installed power with ~18% OGE SL hover margin if omitted
        _, _, _, p_hov_est = _heli_shaft_power_w(mtow_kg, 0.0, RHO0, area_m2, solidity, cd0_blade, v_tip, f_e)
        power_sl_w = p_hov_est * 1.18
        provenance["power_sl_kw"] = "explicit_assumption"

    atm0 = isa_atmosphere(0.0)
    v_ne_phys = min(0.40 * v_tip, max(35.0, 0.85 * atm0["a_m_s"] - v_tip))
    v_ne = min(v_ne_phys, float(spec["v_mo_m_s"])) if spec.get("v_mo_m_s") else v_ne_phys

    def _p_avail(sigma: float) -> float:
        if propulsion_type == "electric":
            return power_sl_w
        if propulsion_type == "hybrid":
            hp = float(spec.get("hybrid_power_ratio") or 0.35)
            return power_sl_w * (hp + (1.0 - hp) * _core_lapse(engine_type, sigma))
        return power_sl_w * _core_lapse(engine_type, sigma)

    # Sea-level power required bucket P(V)
    n_pts = 36
    power_curve: list[dict[str, float]] = []
    for i in range(n_pts + 1):
        v = v_ne * (i / n_pts)
        pi_w, p0_w, pp_w, pt_w = _heli_shaft_power_w(mtow_kg, v, RHO0, area_m2, solidity, cd0_blade, v_tip, f_e)
        power_curve.append({
            "v_m_s": round(v, 2),
            "mu": round(v / v_tip, 4),
            "p_induced_kw": round(pi_w / 1000.0, 2),
            "p_profile_kw": round(p0_w / 1000.0, 2),
            "p_parasite_kw": round(pp_w / 1000.0, 2),
            "p_total_kw": round(pt_w / 1000.0, 2),
            "p_avail_sl_kw": round(power_sl_w / 1000.0, 2),
        })

    p_hover_kw = power_curve[0]["p_total_kw"]
    best_end = min(power_curve, key=lambda r: r["p_total_kw"])
    # Best range speed minimizes P(V)/V among forward speeds feasible at SL power
    fwd_pts = [r for r in power_curve if r["v_m_s"] >= 10.0 and r["p_total_kw"] <= power_sl_w / 1000.0 * 1.02]
    if not fwd_pts:
        fwd_pts = [r for r in power_curve if r["v_m_s"] >= 10.0]
    best_rng = min(fwd_pts, key=lambda r: r["p_total_kw"] / max(1.0, r["v_m_s"]))
    feasible_v = [r["v_m_s"] for r in power_curve if r["p_total_kw"] <= power_sl_w / 1000.0]
    v_max_level = max(feasible_v) if feasible_v else 0.0

    # Hover OGE ceiling (100 m increments up to 9,000 m)
    hover_ceiling_m = 0.0
    prev_excess = power_sl_w - p_hover_kw * 1000.0
    prev_h = 0.0
    if prev_excess >= 0.0:
        for step in range(1, 91):
            h = step * 100.0
            atm = isa_atmosphere(h)
            _, _, _, p_h = _heli_shaft_power_w(mtow_kg, 0.0, atm["rho_kg_m3"], area_m2, solidity, cd0_blade, v_tip, f_e)
            excess = _p_avail(atm["sigma"]) - p_h
            if excess <= 0.0:
                frac = prev_excess / max(1e-6, prev_excess - excess)
                hover_ceiling_m = prev_h + frac * (h - prev_h)
                break
            hover_ceiling_m = h
            prev_excess = excess
            prev_h = h

    # Forward-flight climb profile & service ceiling (at V_be)
    service_roc = 0.508
    climb_profile: list[dict[str, float]] = []
    time_s = 0.0
    prev_roc: float | None = None
    prev_ch = 0.0
    service_ceiling_m = 0.0
    abs_ceiling_m = 0.0
    for step in range(19):
        h = step * 500.0
        atm = isa_atmosphere(h)
        pa = _p_avail(atm["sigma"])
        best_roc = -1e9
        best_v = best_end["v_m_s"]
        for j in range(21):
            v = v_ne * (j / 20.0)
            _, _, _, pr = _heli_shaft_power_w(mtow_kg, v, atm["rho_kg_m3"], area_m2, solidity, cd0_blade, v_tip, f_e)
            roc = ((pa - pr) * 0.87) / weight_n
            if roc > best_roc:
                best_roc = roc
                best_v = v
        if best_roc <= 0.0:
            if prev_roc is not None and prev_roc > 0.0:
                abs_ceiling_m = prev_ch + (prev_roc / (prev_roc - best_roc)) * (h - prev_ch)
            climb_profile.append({"altitude_m": h, "roc_max_m_s": 0.0, "vy_m_s": round(best_v, 2), "vx_m_s": round(best_v, 2), "time_to_climb_min": round(time_s / 60.0, 2)})
            break
        if prev_roc is not None:
            if prev_roc >= service_roc and best_roc < service_roc:
                service_ceiling_m = prev_ch + ((prev_roc - service_roc) / max(1e-6, prev_roc - best_roc)) * (h - prev_ch)
            avg_r = 0.5 * (prev_roc + best_roc)
            if avg_r > 0.05:
                time_s += (h - prev_ch) / avg_r
        if best_roc >= service_roc:
            service_ceiling_m = h
        abs_ceiling_m = h
        prev_roc = best_roc
        prev_ch = h
        climb_profile.append({"altitude_m": h, "roc_max_m_s": round(best_roc, 3), "vy_m_s": round(best_v, 2), "vx_m_s": round(best_v, 2), "time_to_climb_min": round(time_s / 60.0, 2)})

    # Helicopter Payload-Range (Points A-D) evaluated at V_br and min(cruise_alt, service_ceiling)
    eval_alt = min(max(0.0, cruise_alt_m), max(0.0, service_ceiling_m * 0.8))
    rho_cr = isa_atmosphere(eval_alt)["rho_kg_m3"]
    v_br = best_rng["v_m_s"]

    useful = max(0.0, mtow_kg - oew_kg)
    max_pl = min(max_payload_kg, useful)
    max_en = min(max_energy_kg, useful)
    en_b = max(0.0, min(max_en, mtow_kg - oew_kg - max_pl))
    pl_c = max(0.0, min(max_pl, mtow_kg - oew_kg - max_en))

    def _heli_range_km(tow: float, en_mass: float) -> float:
        if en_mass <= 0 or tow <= 0:
            return 0.0
        _, _, _, p_req = _heli_shaft_power_w(tow, v_br, rho_cr, area_m2, solidity, cd0_blade, v_tip, f_e)
        ld_eq = (tow * G0 * v_br) / max(1.0, p_req)
        if propulsion_type == "electric":
            usable_wh = en_mass * battery_wh_kg * (1.0 - reserve_fraction)
            endurance_hr = usable_wh / max(1.0, p_req)
            return max(0.0, endurance_hr * v_br * 3.6)
        usable_fuel = en_mass * (1.0 - reserve_fraction)
        if propulsion_type == "hybrid":
            batt_cap = float(spec.get("hybrid_battery_mass_kg") or max_en * 0.40)
            batt_m = min(batt_cap, en_mass)
            fuel_m = max(0.0, en_mass - batt_m)
            r_elec = (batt_m * battery_wh_kg * (1.0 - reserve_fraction) / max(1.0, p_req)) * v_br * 3.6
            r_fuel = fuel_breguet_range_km(
                tow, max(oew_kg + batt_m, tow - fuel_m * (1.0 - reserve_fraction)),
                v_br, ld_eq, "piston", 0.062, bsfc_kg_kw_hr, 1.0,
            )
            return r_elec + r_fuel
        # Pure fuel: ld_eq already incorporates eta_mech so eta_p=1.0
        return fuel_breguet_range_km(
            tow, max(oew_kg, tow - usable_fuel), v_br, ld_eq, "piston", 0.062, bsfc_kg_kw_hr, 1.0,
        )

    _, _, _, p_br_mtow = _heli_shaft_power_w(mtow_kg, v_br, rho_cr, area_m2, solidity, cd0_blade, v_tip, f_e)
    ld_eq_mtow = (mtow_kg * G0 * v_br) / max(1.0, p_br_mtow)

    pr_points = [
        {"id": "A", "label": "Max Payload (Zero Range)", "payload_kg": round(max_pl, 2), "energy_mass_kg": 0.0, "tow_kg": round(oew_kg + max_pl, 2), "range_km": 0.0},
        {"id": "B", "label": "Harmonic (Max Payload @ MTOW)", "payload_kg": round(max_pl, 2), "energy_mass_kg": round(en_b, 2), "tow_kg": round(oew_kg + max_pl + en_b, 2), "range_km": round(_heli_range_km(oew_kg + max_pl + en_b, en_b), 2)},
        {"id": "C", "label": "Max Energy / Fuel @ MTOW", "payload_kg": round(pl_c, 2), "energy_mass_kg": round(max_en, 2), "tow_kg": round(oew_kg + pl_c + max_en, 2), "range_km": round(_heli_range_km(oew_kg + pl_c + max_en, max_en), 2)},
        {"id": "D", "label": "Ferry (Zero Payload)", "payload_kg": 0.0, "energy_mass_kg": round(max_en, 2), "tow_kg": round(oew_kg + max_en, 2), "range_km": round(_heli_range_km(oew_kg + max_en, max_en), 2)},
    ]

    sl_climb = climb_profile[0] if climb_profile else {"roc_max_m_s": 0.0, "vy_m_s": 0.0, "vx_m_s": 0.0}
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
            "aspect_ratio": round(rotor_d, 3),
            "cd0": round(cd0_blade, 5),
            "oswald_e": round(solidity, 4),
            "cl_cruise": 0.0,
            "ld_cruise": round(ld_eq_mtow, 3),
            "cruise_altitude_m": round(eval_alt, 1),
            "v_cruise_m_s": round(v_br, 2),
            "cruise_mach": round(v_br / atm0["a_m_s"], 4),
        },
        "helicopter_power": {
            "rotor_diameter_m": round(rotor_d, 3),
            "disk_area_m2": round(area_m2, 2),
            "disk_loading_pa": round(disk_loading_pa, 2),
            "rotor_solidity": round(solidity, 4),
            "rotor_tip_speed_m_s": round(v_tip, 1),
            "equiv_flat_plate_area_m2": round(f_e, 3),
            "power_sl_kw": round(power_sl_w / 1000.0, 2),
            "p_hover_oge_kw": p_hover_kw,
            "hover_power_margin": round((power_sl_w / 1000.0) / max(1e-3, p_hover_kw), 3),
            "hover_ceiling_oge_m": round(hover_ceiling_m, 0),
            "p_min_kw": best_end["p_total_kw"],
            "v_best_endurance_m_s": best_end["v_m_s"],
            "v_best_range_m_s": v_br,
            "p_best_range_kw": best_rng["p_total_kw"],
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
            "field_altitude_m": float(spec.get("field_altitude_m", 0.0)),
            "hover_tw_ratio": round((power_sl_w / 1000.0) / max(1e-3, p_hover_kw), 3),
            "takeoff_ground_roll_m": 0.0,
            "takeoff_total_m": 0.0,
            "landing_ground_roll_m": 0.0,
            "landing_total_m": 0.0,
            "v_stall_to_m_s": 0.0,
            "v_lof_m_s": 0.0,
            "v_approach_m_s": 0.0,
            "obstacle_height_m": 15.24,
            "note": f"Helicopter OGE vertical hover margin P_avail/P_hover = {(power_sl_w/1000.0)/max(1e-3, p_hover_kw):.2f}; OGE hover ceiling ≈ {hover_ceiling_m:.0f} m.",
        },
        "climb_ceiling": {
            "sea_level_roc_m_s": sl_climb["roc_max_m_s"],
            "sea_level_vy_m_s": sl_climb["vy_m_s"],
            "sea_level_vx_m_s": sl_climb["vx_m_s"],
            "service_ceiling_roc_criterion_m_s": service_roc,
            "service_ceiling_m": round(service_ceiling_m, 0),
            "absolute_ceiling_m": round(abs_ceiling_m, 0),
            "profile": climb_profile,
        },
        "flight_envelope": None,
        "cost_dapca_iv": None,
    }


# ---------------------------------------------------------------------------
# 3. Parallel Hybrid-Electric Fixed-Wing
# ---------------------------------------------------------------------------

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

    eta_elec = min(0.92, eta_prop * 1.05)

    def _split_range(tow: float, en_mass: float) -> tuple[float, float, float]:
        batt_m = min(batt_cap, en_mass)
        fuel_m = max(0.0, en_mass - batt_m)
        r_e = electric_battery_range_km(batt_m, tow, ld_cruise, battery_wh_kg, eta_elec, reserve_fraction)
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
    re_c, rf_c, rt_c = _split_range(tow_c, max_en)
    re_d, rf_d, rt_d = _split_range(tow_d, max_en)

    pr_points = [
        {"id": "A", "label": "Max Payload (Zero Range)", "payload_kg": round(max_pl, 2), "energy_mass_kg": 0.0, "tow_kg": round(oew_kg + max_pl, 2), "range_km": 0.0},
        {"id": "B", "label": "Harmonic (Max Payload @ MTOW)", "payload_kg": round(max_pl, 2), "energy_mass_kg": round(en_b, 2), "tow_kg": round(tow_b, 2), "range_km": round(rt_b, 2)},
        {"id": "C", "label": "Max Energy @ MTOW", "payload_kg": round(pl_c, 2), "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_c, 2), "range_km": round(rt_c, 2)},
        {"id": "D", "label": "Ferry (Zero Payload)", "payload_kg": 0.0, "energy_mass_kg": round(max_en, 2), "tow_kg": round(tow_d, 2), "range_km": round(rt_d, 2)},
    ]

    # Hybrid altitude lapse: electric boost (H_P, zero lapse) + thermal core (1 - H_P, core lapse)
    def _hyb_thrust(sigma: float, v: float) -> float:
        lapse = hp * 1.0 + (1.0 - hp) * _core_lapse(engine_type, sigma)
        if engine_type == "jet":
            return thrust_sl_n * lapse
        p_av = power_sl_w * lapse * eta_prop
        t_p = p_av / max(5.0, v)
        return min(thrust_sl_n * max(0.20, lapse), t_p) if thrust_sl_n > 0 else t_p

    weight_n = mtow_kg * G0
    service_roc = 2.54 if aircraft_class == "transport" else 0.508
    climb_profile: list[dict[str, float]] = []
    time_s = 0.0
    prev_roc: float | None = None
    prev_h = 0.0
    service_ceil = 0.0
    abs_ceil = 0.0
    for i in range(19):
        h = i * 1000.0
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        v_s = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max))
        v_lo, v_hi = 1.15 * v_s, min(v_mo_m_s / max(0.25, sqrt(sigma)), m_mo * a)
        if v_hi <= v_lo:
            climb_profile.append({"altitude_m": h, "roc_max_m_s": 0.0, "vy_m_s": round(v_lo, 2), "vx_m_s": round(v_lo, 2), "time_to_climb_min": round(time_s / 60.0, 2)})
            break
        best_roc, best_vy, best_grad, best_vx = -1e9, v_lo, -1e9, v_lo
        for j in range(41):
            v = v_lo + (v_hi - v_lo) * (j / 40.0)
            q = 0.5 * rho * v * v
            cl = weight_n / max(1e-6, q * sref_m2)
            drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
            grad = (_hyb_thrust(sigma, v) - drag) / weight_n
            roc = grad * v
            if roc > best_roc:
                best_roc, best_vy = roc, v
            if grad > best_grad:
                best_grad, best_vx = grad, v
        if best_roc <= 0.0:
            if prev_roc is not None and prev_roc > 0.0:
                abs_ceil = prev_h + (prev_roc / (prev_roc - best_roc)) * (h - prev_h)
            climb_profile.append({"altitude_m": h, "roc_max_m_s": 0.0, "vy_m_s": round(best_vy, 2), "vx_m_s": round(best_vx, 2), "time_to_climb_min": round(time_s / 60.0, 2)})
            break
        if prev_roc is not None:
            if prev_roc >= service_roc and best_roc < service_roc:
                service_ceil = prev_h + ((prev_roc - service_roc) / max(1e-6, prev_roc - best_roc)) * (h - prev_h)
            avg_r = 0.5 * (prev_roc + best_roc)
            if avg_r > 0.05:
                time_s += (h - prev_h) / avg_r
        if best_roc >= service_roc:
            service_ceil = h
        abs_ceil = h
        prev_roc, prev_h = best_roc, h
        climb_profile.append({"altitude_m": h, "roc_max_m_s": round(best_roc, 3), "vy_m_s": round(best_vy, 2), "vx_m_s": round(best_vx, 2), "time_to_climb_min": round(time_s / 60.0, 2)})

    # Flight envelope
    q_mo = 0.5 * RHO0 * v_mo_m_s * v_mo_m_s
    env_pts: list[dict[str, float | None]] = []
    for idx in range(19):
        h = idx * 1000.0
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        m_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max)) / a
        m_vmo = sqrt(2.0 * q_mo / rho) / a
        m_struct = min(m_vmo, m_mo)
        m_lo, m_hi = None, None
        if m_struct > m_stall:
            for j in range(51):
                mc = m_stall + (m_struct - m_stall) * (j / 50.0)
                v = mc * a
                q = 0.5 * rho * v * v
                cl = weight_n / max(1e-6, q * sref_m2)
                drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
                if _hyb_thrust(sigma, v) >= drag:
                    if m_lo is None:
                        m_lo = mc
                    m_hi = mc
        ok = m_lo is not None and m_hi is not None and m_hi > m_lo
        env_pts.append({
            "altitude_m": h, "m_stall": round(m_stall, 4), "m_vmo": round(m_vmo, 4), "m_mmo": round(m_mo, 4),
            "m_min_feasible": round(m_lo, 4) if ok and m_lo is not None else None,
            "m_max_feasible": round(m_hi, 4) if ok and m_hi is not None else None,
        })
        if not ok and idx > 0 and env_pts[-2]["m_max_feasible"] is not None:
            break

    feas = [p for p in env_pts if p["m_max_feasible"] is not None]
    field_perf = field_fn(
        aircraft_class="transport" if aircraft_class == "transport" else "ga",
        propulsion_type="hybrid",
        mtow_kg=mtow_kg, sref_m2=sref_m2, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
        cd0=cd0, k_induced=k_induced, thrust_sl_n=thrust_sl_n,
        field_altitude_m=float(spec.get("field_altitude_m", 0.0)),
    )
    sl = climb_profile[0] if climb_profile else {"roc_max_m_s": 0.0, "vy_m_s": 0.0, "vx_m_s": 0.0}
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
        "climb_ceiling": {
            "sea_level_roc_m_s": sl["roc_max_m_s"],
            "sea_level_vy_m_s": sl["vy_m_s"],
            "sea_level_vx_m_s": sl["vx_m_s"],
            "service_ceiling_roc_criterion_m_s": service_roc,
            "service_ceiling_m": round(service_ceil, 0),
            "absolute_ceiling_m": round(abs_ceil, 0),
            "profile": climb_profile,
        },
        "flight_envelope": {
            "v_mo_m_s": round(v_mo_m_s, 2),
            "m_mo": round(m_mo, 3),
            "max_level_mach": round(max((float(p["m_max_feasible"]) for p in feas), default=0.0), 3),
            "max_envelope_altitude_m": round(max((float(p["altitude_m"]) for p in feas), default=0.0), 0),
            "points": env_pts,
        },
        "cost_dapca_iv": None,
    }


# ---------------------------------------------------------------------------
# 4. Supersonic Fixed-Wing (Sears-Haack Wave Drag + Dry/AB Turbojet)
# ---------------------------------------------------------------------------

def _supersonic_cd_wave(mach: float, cd_wave_peak: float) -> float:
    if mach <= 0.82:
        return 0.0
    if mach < 1.05:
        t = (mach - 0.82) / 0.23
        return cd_wave_peak * (3.0 * t * t - 2.0 * t * t * t)
    if mach <= 1.20:
        return cd_wave_peak
    # Raymer Eq. 12.46 Mach decay past M=1.2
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
    buildup_wave: float | None,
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
        cd_wave_peak = float(buildup_wave)
        cd_wave_src = "native_evidence"
    else:
        # Raymer Eq. 12.46 Sears-Haack volume wave drag (E_WD=1.8 area-ruled fighter/SST)
        a_max = 0.085 * sref_m2
        d_eq = sqrt(4.0 * a_max / pi)
        length_m = max(4.0, fineness * d_eq)
        dq_sh = (4.5 * pi) * ((a_max / length_m) ** 2)
        cd_wave_peak = 1.8 * (dq_sh / max(1e-6, sref_m2))
        cd_wave_src = "verified_prior"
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

    # Reference subsonic optimal ferry range at M=0.82, 11 km (dry TSFC)
    atm_sub = isa_atmosphere(11000.0)
    v_sub = 0.82 * atm_sub["a_m_s"]
    q_sub = 0.5 * atm_sub["rho_kg_m3"] * v_sub * v_sub
    cl_sub = min(cl_max * 0.8, (0.5 * (tow_d + oew_kg) * G0) / max(1e-6, q_sub * sref_m2))
    k_sub = 1.0 / max(1e-6, pi * ar * oswald_e)
    ld_sub = cl_sub / max(1e-6, cd0 + k_sub * cl_sub * cl_sub)
    sub_ferry_km = fuel_breguet_range_km(tow_d, max(oew_kg, tow_d - max_en * (1.0 - reserve_fraction)), v_sub, ld_sub, "jet", tsfc_kg_n_hr, 0.28, 0.85)

    # Supersonic flight envelope up to 20 km & M_MO <= 2.5
    v_mo_m_s = float(spec.get("v_mo_m_s") or 360.0)  # ~700 kt EAS structural q limit
    m_mo = min(2.5, float(spec.get("m_mo") or max(2.0, cruise_mach * 1.25)))
    q_mo = 0.5 * RHO0 * v_mo_m_s * v_mo_m_s
    weight_n = mtow_kg * G0

    env_pts: list[dict[str, float | None]] = []
    max_dry_m = 0.0
    for idx in range(21):
        h = idx * 1000.0
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        m_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max)) / a
        m_vmo = sqrt(2.0 * q_mo / rho) / a
        m_struct = min(m_vmo, m_mo)
        m_lo, m_hi = None, None
        if m_struct > m_stall:
            for j in range(61):
                mc = m_stall + (m_struct - m_stall) * (j / 60.0)
                v = mc * a
                q = 0.5 * rho * v * v
                cl = weight_n / max(1e-6, q * sref_m2)
                cd = cd0 + _supersonic_cd_wave(mc, cd_wave_peak) + _supersonic_k(mc, ar, oswald_e) * cl * cl
                drag = q * sref_m2 * cd
                if _t_dry(sigma, mc) >= drag and mc > max_dry_m:
                    max_dry_m = mc
                if _t_ab(sigma, mc) >= drag:
                    if m_lo is None:
                        m_lo = mc
                    m_hi = mc
        ok = m_lo is not None and m_hi is not None and m_hi > m_lo
        env_pts.append({
            "altitude_m": h, "m_stall": round(m_stall, 4), "m_vmo": round(m_vmo, 4), "m_mmo": round(m_mo, 4),
            "m_min_feasible": round(m_lo, 4) if ok and m_lo is not None else None,
            "m_max_feasible": round(m_hi, 4) if ok and m_hi is not None else None,
        })
        if not ok and idx > 0 and env_pts[-2]["m_max_feasible"] is not None:
            break

    # Climb & ceiling (0..20 km using AB thrust)
    service_roc = 2.54  # 500 fpm jet criterion
    climb_profile: list[dict[str, float]] = []
    time_s = 0.0
    prev_roc: float | None = None
    prev_h = 0.0
    service_ceil = 0.0
    abs_ceil = 0.0
    for idx in range(21):
        h = idx * 1000.0
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        v_s = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max))
        v_lo, v_hi = 1.15 * v_s, min(sqrt(2.0 * q_mo / rho), m_mo * a)
        if v_hi <= v_lo:
            climb_profile.append({"altitude_m": h, "roc_max_m_s": 0.0, "vy_m_s": round(v_lo, 2), "vx_m_s": round(v_lo, 2), "time_to_climb_min": round(time_s / 60.0, 2)})
            break
        best_roc, best_vy, best_grad, best_vx = -1e9, v_lo, -1e9, v_lo
        for j in range(51):
            v = v_lo + (v_hi - v_lo) * (j / 50.0)
            mc = v / a
            q = 0.5 * rho * v * v
            cl = weight_n / max(1e-6, q * sref_m2)
            cd = cd0 + _supersonic_cd_wave(mc, cd_wave_peak) + _supersonic_k(mc, ar, oswald_e) * cl * cl
            drag = q * sref_m2 * cd
            grad = (_t_ab(sigma, mc) - drag) / weight_n
            roc = grad * v
            if roc > best_roc:
                best_roc, best_vy = roc, v
            if grad > best_grad:
                best_grad, best_vx = grad, v
        if best_roc <= 0.0:
            if prev_roc is not None and prev_roc > 0.0:
                abs_ceil = prev_h + (prev_roc / (prev_roc - best_roc)) * (h - prev_h)
            climb_profile.append({"altitude_m": h, "roc_max_m_s": 0.0, "vy_m_s": round(best_vy, 2), "vx_m_s": round(best_vx, 2), "time_to_climb_min": round(time_s / 60.0, 2)})
            break
        if prev_roc is not None:
            if prev_roc >= service_roc and best_roc < service_roc:
                service_ceil = prev_h + ((prev_roc - service_roc) / max(1e-6, prev_roc - best_roc)) * (h - prev_h)
            avg_r = 0.5 * (prev_roc + best_roc)
            if avg_r > 0.05:
                time_s += (h - prev_h) / avg_r
        if best_roc >= service_roc:
            service_ceil = h
        abs_ceil = h
        prev_roc, prev_h = best_roc, h
        climb_profile.append({"altitude_m": h, "roc_max_m_s": round(best_roc, 3), "vy_m_s": round(best_vy, 2), "vx_m_s": round(best_vx, 2), "time_to_climb_min": round(time_s / 60.0, 2)})

    feas = [p for p in env_pts if p["m_max_feasible"] is not None]
    max_ab_m = max((float(p["m_max_feasible"]) for p in feas), default=0.0)
    field_perf = field_fn(
        aircraft_class="ga",
        propulsion_type="fuel",
        mtow_kg=mtow_kg, sref_m2=sref_m2, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
        cd0=cd0, k_induced=k_sub, thrust_sl_n=thrust_sl_dry_n * ab_ratio,
        field_altitude_m=float(spec.get("field_altitude_m", 0.0)),
    )
    sl = climb_profile[0] if climb_profile else {"roc_max_m_s": 0.0, "vy_m_s": 0.0, "vx_m_s": 0.0}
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
            "aircraft_class": "supersonic",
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
        "climb_ceiling": {
            "sea_level_roc_m_s": sl["roc_max_m_s"],
            "sea_level_vy_m_s": sl["vy_m_s"],
            "sea_level_vx_m_s": sl["vx_m_s"],
            "service_ceiling_roc_criterion_m_s": service_roc,
            "service_ceiling_m": round(service_ceil, 0),
            "absolute_ceiling_m": round(abs_ceil, 0),
            "profile": climb_profile,
        },
        "flight_envelope": {
            "v_mo_m_s": round(v_mo_m_s, 2),
            "m_mo": round(m_mo, 3),
            "max_level_mach": round(max_ab_m, 3),
            "max_envelope_altitude_m": round(max((float(p["altitude_m"]) for p in feas), default=0.0), 0),
            "points": env_pts,
        },
        "cost_dapca_iv": None,
    }
