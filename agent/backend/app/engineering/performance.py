"""Conceptual aircraft performance suite & applicability checks (Phase A · M3).

Covers:
  - Honest applicability classification (marks glider/helicopter/airship/hybrid/
    supersonic-without-wave-drag/custom as `not_applicable` instead of emitting
    misleading subsonic fuel/electric estimates)
  - Payload-Range diagram (Points A-D for fuel Breguet, electric battery trade, eVTOL)
  - Takeoff & Landing field length (Raymer/Gudmundsson ground roll + obstacle clearance)
  - Climb performance & Service/Absolute ceiling (ISA + altitude lapse + time-to-climb)
  - Altitude-Mach (h-M) flight envelope (stall, VMO/qmax, MMO/Mdd, thrust ceiling)
  - Optional DAPCA-IV basic conceptual cost breakdown (Raymer Ch. 18, opt-in)

All internal math uses SI units; callers convert for display only.
"""
from __future__ import annotations

from math import exp, isfinite, log, pi, sqrt
from typing import Any

G0 = 9.80665
R_AIR = 287.05287
GAMMA_AIR = 1.4
RHO0 = 1.225
T0 = 288.15
P0 = 101325.0

SUPPORTED_CLASSES = ("ga", "uav", "transport", "evtol")
SUPPORTED_PROPULSION = ("electric", "fuel", "evtol")
UNSUPPORTED_CLASS_REASONS = {
    "glider": "Unpowered sailplanes/gliders require polar-sink / MacCready glide models rather than powered takeoff/climb/Breguet formulas.",
    "helicopter": "Rotorcraft forward-flight/autorotation performance requires blade-element / momentum rotorcraft power models rather than fixed-wing drag polar formulas.",
    "airship": "Lighter-than-air vehicles are governed by aerostatic buoyancy rather than aerodynamic wing loading.",
    "supersonic": "Supersonic cruise (M >= 1.0) requires wave-drag-by-Mach and variable-cycle propulsion models outside the subsonic performance deck.",
    "hybrid": "Hybrid-electric energy split optimization requires coupled thermal/battery dispatch beyond single-source Breguet/battery closure.",
    "custom": "Custom configuration falls outside validated fixed-wing/eVTOL subsonic conceptual performance correlations.",
}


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


def classify_applicability(
    aircraft_class: str,
    propulsion_type: str,
    cruise_mach: float,
    has_wave_drag: bool = False,
) -> dict[str, Any]:
    """Honest scope classification for L3 conceptual performance & weight models."""
    ac = (aircraft_class or "ga").strip().lower()
    prop = (propulsion_type or "electric").strip().lower()
    reasons: list[str] = []
    warnings: list[str] = []

    if ac not in SUPPORTED_CLASSES:
        reasons.append(UNSUPPORTED_CLASS_REASONS.get(ac, f"Aircraft class '{ac}' is outside supported conceptual models ({', '.join(SUPPORTED_CLASSES)})."))
    if prop not in SUPPORTED_PROPULSION:
        reasons.append(f"Propulsion type '{prop}' is outside supported ledger propulsion models ({', '.join(SUPPORTED_PROPULSION)}).")
    if cruise_mach >= 1.0:
        reasons.append(f"Supersonic cruise Mach ({cruise_mach:.2f} >= 1.0) is outside subsonic/transonic conceptual performance equations.")
    elif cruise_mach >= 0.72 and not has_wave_drag:
        warnings.append(f"Transonic cruise Mach ({cruise_mach:.2f}) without WaveDrag/cd_wave: high-speed drag may be underpredicted.")

    applicable = len(reasons) == 0
    return {
        "applicable": applicable,
        "status": "applicable" if applicable else "not_applicable",
        "aircraft_class": ac,
        "propulsion_type": prop,
        "supported_classes": list(SUPPORTED_CLASSES),
        "supported_propulsion": list(SUPPORTED_PROPULSION),
        "reasons": reasons,
        "warnings": warnings,
        "fidelity_boundary": (
            "Subsonic conceptual point-mass performance (ISA 1976, parabolic drag polar CD = CD0 + k·CL², "
            "constant-efficiency propulsion lapse). Does not model viscous stall separation, supersonic wave drag, "
            "or rotor-wing aerodynamic interaction."
        ),
    }


def _fuel_range_km(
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
        c_t = tsfc_kg_n_hr / 3600.0  # kg / (N·s)
        if c_t <= 0:
            return 0.0
        range_m = (v_cruise_m_s / (G0 * c_t)) * ld_cruise * log(ratio)
    else:
        # Shaft power Breguet: R = (eta_p / (g * c_p)) * (L/D) * ln(Wi / Wf)
        c_p = bsfc_kg_kw_hr / (1000.0 * 3600.0)  # kg / (W·s)
        if c_p <= 0 or eta_p <= 0:
            return 0.0
        range_m = (eta_p / (G0 * c_p)) * ld_cruise * log(ratio)
    return max(0.0, range_m / 1000.0)


def _electric_range_km(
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
) -> dict[str, Any]:
    """Compute canonical 4-corner Payload-Range diagram (Points A, B, C, D)."""
    useful_load = max(0.0, mtow_kg - oew_kg)
    max_pl = min(max_payload_kg, useful_load)
    max_en = min(max_fuel_or_battery_kg, useful_load)

    # Point A: Zero range, max payload
    pt_a = {
        "id": "A",
        "label": "Max Payload (Zero Range)",
        "payload_kg": round(max_pl, 2),
        "energy_mass_kg": 0.0,
        "tow_kg": round(oew_kg + max_pl, 2),
        "range_km": 0.0,
    }

    # Point B: Max payload + fuel/battery up to MTOW (harmonic point)
    en_b = max(0.0, min(max_en, mtow_kg - oew_kg - max_pl))
    tow_b = oew_kg + max_pl + en_b

    # Point C: Max fuel/battery + reduced payload up to MTOW
    pl_c = max(0.0, min(max_pl, mtow_kg - oew_kg - max_en))
    tow_c = oew_kg + pl_c + max_en

    # Point D: Ferry (zero payload + max fuel/battery)
    tow_d = oew_kg + max_en

    def _calc_range(tow: float, en_mass: float) -> float:
        usable_en = en_mass * (1.0 - reserve_fraction)
        if propulsion_type == "fuel":
            return _fuel_range_km(
                tow, max(oew_kg, tow - usable_en), v_cruise_m_s, ld_cruise,
                engine_type, tsfc_kg_n_hr, bsfc_kg_kw_hr, eta_prop,
            )
        return _electric_range_km(
            en_mass, tow, ld_cruise, battery_wh_kg, eta_prop, reserve_fraction,
            hover_energy_wh=evtol_hover_wh if propulsion_type == "evtol" else 0.0,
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
) -> dict[str, Any]:
    """Conceptual takeoff & landing field length (Raymer Ch. 17 / Gudmundsson)."""
    atm = isa_atmosphere(field_altitude_m)
    rho = atm["rho_kg_m3"]
    sigma = atm["sigma"]
    weight_n = mtow_kg * G0

    if propulsion_type == "evtol" or aircraft_class == "evtol":
        tw_hover = (thrust_sl_n * sigma) / max(1.0, weight_n)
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

    obstacle_m = 10.67 if aircraft_class == "transport" else 15.24  # 35 ft Part 25 vs 50 ft Part 23
    v_s_to = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max_to))
    v_lof = 1.15 * v_s_to
    v_avg = 0.707 * v_lof

    q_avg = 0.5 * rho * v_avg * v_avg
    cl_g = 0.35 * cl_max_to
    cd_g = cd0 + k_induced * cl_g * cl_g
    t_avail = thrust_sl_n * (sigma ** 0.85)
    d_avg = q_avg * sref_m2 * cd_g
    l_avg = q_avg * sref_m2 * cl_g
    net_force = t_avail - d_avg - mu_roll * max(0.0, weight_n - l_avg)
    if net_force <= 0.02 * weight_n:
        ground_roll = float("inf")
        takeoff_total = float("inf")
    else:
        a_avg = net_force / mtow_kg
        ground_roll = (v_lof * v_lof) / (2.0 * a_avg)
        s_rot = 2.0 * v_lof  # ~2s rotation & transition
        # Climb gradient after liftoff at 1.2 Vs
        v_cl = 1.2 * v_s_to
        cl_cl = weight_n / max(1e-6, 0.5 * rho * v_cl * v_cl * sref_m2)
        d_cl = 0.5 * rho * v_cl * v_cl * sref_m2 * (cd0 + k_induced * cl_cl * cl_cl)
        gamma_cl = max(0.03, (t_avail - d_cl) / weight_n)
        s_climb = obstacle_m / gamma_cl
        far_factor = 1.15 if aircraft_class == "transport" else 1.0
        takeoff_total = (ground_roll + s_rot + s_climb) * far_factor

    # Landing
    w_ldg_n = weight_n * max(0.5, min(1.0, landing_weight_fraction))
    m_ldg = w_ldg_n / G0
    v_s_ldg = sqrt(2.0 * w_ldg_n / max(1e-6, rho * sref_m2 * cl_max_ldg))
    v_app = 1.3 * v_s_ldg
    v_td = 1.15 * v_s_ldg
    s_air = (15.24 / 0.0524) if aircraft_class == "transport" else (15.24 / 0.0875)  # 3° vs 5° approach + flare
    s_free = 2.0 * v_td
    v_b_avg = 0.707 * v_td
    q_b = 0.5 * rho * v_b_avg * v_b_avg
    l_b = q_b * sref_m2 * (0.15 * cl_max_ldg)
    d_b = q_b * sref_m2 * (cd0 + 0.04)  # spoilers/flaps drag increment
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
    if propulsion_type == "fuel" and engine_type == "jet":
        return thrust_sl_n * (sigma ** 0.7)
    # Propeller / electric shaft power lapse:
    # - Electric/eVTOL: constant shaft power up to inverter thermal limit
    # - Piston (naturally aspirated): Gagg-Farrar lapse max(0, (sigma - 0.117) / 0.883)
    # - Turboprop: sigma^0.85
    if propulsion_type in {"electric", "evtol"}:
        lapse = 1.0
    elif engine_type == "piston":
        lapse = max(0.0, (sigma - 0.117) / 0.883)
    else:
        lapse = sigma ** 0.85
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
    """Compute ROC(h), Vy(h), Vx(h), service/absolute ceiling, and time-to-climb."""
    weight_n = mtow_kg * G0
    service_roc = 2.54 if aircraft_class == "transport" else 0.508  # 500 fpm jet/transport vs 100 fpm GA/UAV

    altitudes = [i * 1000.0 for i in range(19)]  # 0 to 18,000 m
    profile: list[dict[str, float]] = []
    time_to_climb_s = 0.0
    prev_roc: float | None = None
    prev_h = 0.0
    service_ceiling_m = 0.0
    absolute_ceiling_m = 0.0

    for h in altitudes:
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        v_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max))
        v_lo = 1.15 * v_stall
        v_hi = min(v_mo_m_s / max(0.25, sqrt(sigma)), m_mo * a)
        if v_hi <= v_lo:
            profile.append({"altitude_m": h, "roc_max_m_s": 0.0, "vy_m_s": round(v_lo, 2), "vx_m_s": round(v_lo, 2), "time_to_climb_min": round(time_to_climb_s / 60.0, 2)})
            break
        best_roc = -1e9
        best_vy = v_lo
        best_grad = -1e9
        best_vx = v_lo
        steps = 40
        for j in range(steps + 1):
            v = v_lo + (v_hi - v_lo) * (j / steps)
            q = 0.5 * rho * v * v
            cl = weight_n / max(1e-6, q * sref_m2)
            drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
            thrust = _thrust_available(propulsion_type, engine_type, thrust_sl_n, power_sl_w, eta_prop, sigma, v)
            grad = (thrust - drag) / weight_n
            roc = grad * v
            if roc > best_roc:
                best_roc = roc
                best_vy = v
            if grad > best_grad:
                best_grad = grad
                best_vx = v

        if best_roc <= 0.0:
            if prev_roc is not None and prev_roc > 0.0:
                frac = prev_roc / (prev_roc - best_roc)
                absolute_ceiling_m = prev_h + frac * (h - prev_h)
            profile.append({"altitude_m": h, "roc_max_m_s": 0.0, "vy_m_s": round(best_vy, 2), "vx_m_s": round(best_vx, 2), "time_to_climb_min": round(time_to_climb_s / 60.0, 2)})
            break

        if prev_roc is not None:
            if prev_roc >= service_roc and best_roc < service_roc:
                frac = (prev_roc - service_roc) / max(1e-6, prev_roc - best_roc)
                service_ceiling_m = prev_h + frac * (h - prev_h)
            avg_roc = 0.5 * (prev_roc + best_roc)
            if avg_roc > 0.05:
                time_to_climb_s += (h - prev_h) / avg_roc
        if best_roc >= service_roc:
            service_ceiling_m = h
        absolute_ceiling_m = h
        prev_roc = best_roc
        prev_h = h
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
    """Compute closed Altitude-Mach (h-M) level-flight envelope."""
    weight_n = mtow_kg * G0
    q_mo = 0.5 * RHO0 * v_mo_m_s * v_mo_m_s
    points: list[dict[str, float | None]] = []

    for idx in range(19):
        h = idx * 1000.0
        atm = isa_atmosphere(h)
        rho, a, sigma = atm["rho_kg_m3"], atm["a_m_s"], atm["sigma"]
        v_stall = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max))
        m_stall = v_stall / a
        v_qmax = sqrt(2.0 * q_mo / rho)
        m_vmo = v_qmax / a
        m_struct = min(m_vmo, m_mo)

        # Solve T(h, V) >= D(h, V) across [m_stall, m_struct]
        m_thrust_max: float | None = None
        m_thrust_min: float | None = None
        if m_struct > m_stall:
            steps = 50
            for j in range(steps + 1):
                m_cur = m_stall + (m_struct - m_stall) * (j / steps)
                v = m_cur * a
                q = 0.5 * rho * v * v
                cl = weight_n / max(1e-6, q * sref_m2)
                drag = q * sref_m2 * (cd0 + k_induced * cl * cl)
                thrust = _thrust_available(propulsion_type, engine_type, thrust_sl_n, power_sl_w, eta_prop, sigma, v)
                if thrust >= drag:
                    if m_thrust_min is None:
                        m_thrust_min = m_cur
                    m_thrust_max = m_cur

        feasible = m_thrust_min is not None and m_thrust_max is not None and m_thrust_max > m_thrust_min
        points.append({
            "altitude_m": h,
            "m_stall": round(m_stall, 4),
            "m_vmo": round(m_vmo, 4),
            "m_mmo": round(m_mo, 4),
            "m_min_feasible": round(m_thrust_min, 4) if feasible and m_thrust_min is not None else None,
            "m_max_feasible": round(m_thrust_max, 4) if feasible and m_thrust_max is not None else None,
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


def compute_dapca_iv(
    *,
    aircraft_class: str,
    oew_kg: float,
    v_max_m_s: float,
    production_qty: int = 100,
    cpi_factor: float = 2.05,
) -> dict[str, Any]:
    """Optional Raymer Ch. 18 DAPCA-IV conceptual cost model (explicit_assumption)."""
    if aircraft_class not in {"ga", "transport"}:
        return {
            "status": "not_applicable",
            "provenance": "explicit_assumption",
            "reason": f"DAPCA-IV historical labor regressions are calibrated for piloted metal/composite fixed-wing production aircraft, not '{aircraft_class}'.",
        }
    we_lb = max(200.0, oew_kg * 2.20462262)
    v_kt = max(60.0, v_max_m_s * 1.94384449)
    q = max(1, min(10000, int(production_qty)))

    h_eng = 4.86 * (we_lb ** 0.777) * (v_kt ** 0.894) * (q ** 0.163)
    h_tool = 5.99 * (we_lb ** 0.777) * (v_kt ** 0.696) * (q ** 0.263)
    h_mfg = 7.37 * (we_lb ** 0.820) * (v_kt ** 0.484) * (q ** 0.641)
    h_qc = 0.133 * h_mfg

    # 2012 Raymer hourly wrap rates scaled by CPI factor
    r_eng = 115.0 * cpi_factor
    r_tool = 118.0 * cpi_factor
    r_mfg = 98.0 * cpi_factor
    r_qc = 108.0 * cpi_factor

    c_dev = 91.3 * (we_lb ** 0.630) * (v_kt ** 1.300) * cpi_factor
    c_flt = 2498.0 * (we_lb ** 0.325) * (v_kt ** 0.822) * (4 ** 1.21) * cpi_factor
    c_mat = 22.1 * (we_lb ** 0.921) * (v_kt ** 0.621) * (q ** 0.799) * cpi_factor

    total_program_usd = h_eng * r_eng + h_tool * r_tool + h_mfg * r_mfg + h_qc * r_qc + c_dev + c_flt + c_mat
    unit_flyaway_usd = total_program_usd / q
    return {
        "status": "estimated",
        "provenance": "explicit_assumption",
        "production_qty": q,
        "cpi_factor": cpi_factor,
        "hours": {
            "engineering": round(h_eng, 0),
            "tooling": round(h_tool, 0),
            "manufacturing": round(h_mfg, 0),
            "quality_control": round(h_qc, 0),
        },
        "total_program_usd": round(total_program_usd, 0),
        "unit_flyaway_usd": round(unit_flyaway_usd, 0),
        "note": "Conceptual order-of-magnitude DAPCA-IV estimate (Raymer Ch. 18, excludes avionics & engine procurement).",
    }


def analyze_performance(
    spec: dict[str, Any],
    buildup: dict[str, Any] | None = None,
    weight_balance: dict[str, Any] | None = None,
    mission_closure: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run standard conceptual performance suite with explicit applicability & provenance."""
    aircraft_class = str(spec.get("aircraft_class") or "ga")
    propulsion_type = str(spec.get("propulsion_type") or (mission_closure or {}).get("propulsion_type") or "electric")
    engine_type = str(spec.get("engine_type") or (mission_closure or {}).get("engine_type") or "piston")
    cruise_alt_m = float(spec.get("cruise_altitude_m", 3000.0))
    v_cruise_m_s = float(spec.get("v_cruise_m_s", 60.0))
    cruise_atm = isa_atmosphere(cruise_alt_m)
    cruise_mach = v_cruise_m_s / cruise_atm["a_m_s"]

    buildup_drag = (buildup or {}).get("drag") or {}
    buildup_ref = (buildup or {}).get("reference") or {}
    has_wave = bool(buildup_drag.get("wave") is not None and float(buildup_drag.get("wave") or 0.0) > 0.0)

    applicability = classify_applicability(aircraft_class, propulsion_type, cruise_mach, has_wave_drag=has_wave)
    if not applicability["applicable"]:
        return {
            "status": "not_applicable",
            "applicability": applicability,
            "provenance": {
                "overall": "explicit_assumption",
                "reason": "Configuration is outside validated subsonic conceptual performance correlations.",
            },
            "payload_range": None,
            "field_performance": None,
            "climb_ceiling": None,
            "flight_envelope": None,
            "cost_dapca_iv": None,
        }

    # Resolve aerodynamic & mass inputs with explicit per-input provenance tags
    provenance: dict[str, str] = {}
    mtow_kg = float(spec.get("mtow_kg") or (weight_balance or {}).get("max_mass_kg") or 1000.0)
    provenance["mtow_kg"] = "user_input" if spec.get("mtow_kg") else ("native_evidence" if (weight_balance or {}).get("max_mass_kg") else "explicit_assumption")

    sref_m2 = float(spec.get("sref_m2") or buildup_ref.get("sref") or 12.0)
    provenance["sref_m2"] = "user_input" if spec.get("sref_m2") else ("native_evidence" if buildup_ref.get("sref") else "explicit_assumption")

    if spec.get("aspect_ratio") is not None:
        ar = float(spec["aspect_ratio"])
        provenance["aspect_ratio"] = "user_input"
    elif buildup_ref.get("bref") and buildup_ref.get("sref"):
        ar = (float(buildup_ref["bref"]) ** 2) / max(1e-6, float(buildup_ref["sref"]))
        provenance["aspect_ratio"] = "native_evidence"
    else:
        ar = 8.0
        provenance["aspect_ratio"] = "explicit_assumption"

    if spec.get("cd0") is not None:
        cd0 = float(spec["cd0"])
        provenance["cd0"] = "user_input"
    elif buildup_drag.get("parasite") is not None:
        cd0 = float(buildup_drag["parasite"])
        provenance["cd0"] = "native_evidence"
    else:
        cd0 = 0.025
        provenance["cd0"] = "explicit_assumption"

    oswald_e = float(spec.get("oswald_e", 0.80))
    provenance["oswald_e"] = "user_input" if spec.get("oswald_e") is not None else "verified_prior"
    k_induced = 1.0 / max(1e-6, pi * ar * oswald_e)

    # Cruise L/D at cruise altitude & speed
    q_cr = 0.5 * cruise_atm["rho_kg_m3"] * v_cruise_m_s * v_cruise_m_s
    cl_cr = (mtow_kg * G0) / max(1e-6, q_cr * sref_m2)
    cd_cr = cd0 + k_induced * cl_cr * cl_cr
    ld_cruise = cl_cr / max(1e-6, cd_cr)

    oew_kg = float(spec.get("oew_kg") if spec.get("oew_kg") is not None else mtow_kg * 0.60)
    max_payload_kg = float(spec.get("max_payload_kg") if spec.get("max_payload_kg") is not None else max(0.0, mtow_kg - oew_kg) * 0.55)
    max_energy_kg = float(spec.get("max_fuel_or_battery_kg") if spec.get("max_fuel_or_battery_kg") is not None else max(0.0, mtow_kg - oew_kg) * 0.65)
    cl_max = float(spec.get("cl_max", 1.5))
    cl_max_to = float(spec.get("cl_max_to", cl_max * 1.15))
    cl_max_ldg = float(spec.get("cl_max_ldg", cl_max * 1.35))

    tw_sl = float(spec.get("thrust_weight_sl", 0.30 if propulsion_type != "evtol" else 1.45))
    thrust_sl_n = tw_sl * mtow_kg * G0
    power_sl_w = float(spec.get("power_sl_kw") * 1000.0) if spec.get("power_sl_kw") else (thrust_sl_n * max(25.0, v_cruise_m_s * 0.65))
    eta_prop = float(spec.get("propulsive_efficiency", 0.80))
    v_mo_m_s = float(spec.get("v_mo_m_s", v_cruise_m_s * 1.28))
    m_mo = float(spec.get("m_mo", min(0.86, max(0.35, cruise_mach * 1.20))))

    payload_range = compute_payload_range(
        propulsion_type=propulsion_type,
        engine_type=engine_type,
        mtow_kg=mtow_kg,
        oew_kg=oew_kg,
        max_payload_kg=max_payload_kg,
        max_fuel_or_battery_kg=max_energy_kg,
        v_cruise_m_s=v_cruise_m_s,
        ld_cruise=ld_cruise,
        tsfc_kg_n_hr=float(spec.get("tsfc_kg_n_hr", 0.062)),
        bsfc_kg_kw_hr=float(spec.get("bsfc_kg_kw_hr", 0.28)),
        eta_prop=eta_prop,
        battery_wh_kg=float(spec.get("battery_wh_kg", 250.0)),
        reserve_fraction=float(spec.get("reserve_fraction", 0.15)),
        evtol_hover_wh=float(spec.get("evtol_hover_wh", 0.0)),
    )
    field_perf = compute_field_performance(
        aircraft_class=aircraft_class,
        propulsion_type=propulsion_type,
        mtow_kg=mtow_kg,
        sref_m2=sref_m2,
        cl_max_to=cl_max_to,
        cl_max_ldg=cl_max_ldg,
        cd0=cd0,
        k_induced=k_induced,
        thrust_sl_n=thrust_sl_n,
        field_altitude_m=float(spec.get("field_altitude_m", 0.0)),
    )
    climb_ceiling = compute_climb_ceiling(
        aircraft_class=aircraft_class,
        propulsion_type=propulsion_type,
        engine_type=engine_type,
        mtow_kg=mtow_kg,
        sref_m2=sref_m2,
        cl_max=cl_max,
        cd0=cd0,
        k_induced=k_induced,
        thrust_sl_n=thrust_sl_n,
        power_sl_w=power_sl_w,
        eta_prop=eta_prop,
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
    )
    flight_env = compute_flight_envelope(
        propulsion_type=propulsion_type,
        engine_type=engine_type,
        mtow_kg=mtow_kg,
        sref_m2=sref_m2,
        cl_max=cl_max,
        cd0=cd0,
        k_induced=k_induced,
        thrust_sl_n=thrust_sl_n,
        power_sl_w=power_sl_w,
        eta_prop=eta_prop,
        v_mo_m_s=v_mo_m_s,
        m_mo=m_mo,
    )
    cost = (
        compute_dapca_iv(
            aircraft_class=aircraft_class,
            oew_kg=oew_kg,
            v_max_m_s=v_mo_m_s,
            production_qty=int(spec.get("production_qty", 100)),
        )
        if spec.get("include_cost", False)
        else None
    )

    return {
        "status": "verified",
        "applicability": applicability,
        "provenance": provenance,
        "inputs_used": {
            "aircraft_class": aircraft_class,
            "propulsion_type": propulsion_type,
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
        "payload_range": payload_range,
        "field_performance": field_perf,
        "climb_ceiling": climb_ceiling,
        "flight_envelope": flight_env,
        "cost_dapca_iv": cost,
    }
