"""Conceptual aircraft performance suite & applicability checks (Phase A · M3/M4).

Covers:
  - Honest cross-configuration applicability classification:
      * Subsonic Fixed-Wing (ga / uav / transport × electric / fuel)
      * eVTOL (evtol × evtol / electric / hybrid)
      * C4 Unpowered Sailplane / Glider (glider × unpowered)
      * C4 Rotorcraft / Helicopter Forward Flight (helicopter × fuel / electric / hybrid)
      * C4 Parallel Hybrid-Electric Fixed-Wing (hybrid or ga/uav/transport × hybrid)
      * C4 Supersonic Fixed-Wing (supersonic × fuel, or fixed-wing fuel at 1.0 <= M <= 2.5)
      * Honestly marks `airship`, `custom`, hypersonic (M > 2.5), and contradictory
        pairings (`glider + fuel`, `supersonic + electric`, etc.) as `not_applicable`
  - Payload-Range diagram (Points A-D), Takeoff & Landing field length, Climb & Ceiling,
    Altitude-Mach (h-M) flight envelope, Glider Glide Polar, Helicopter Power Bucket,
    optional DAPCA-IV conceptual cost, and D2 structured `fidelity` metadata.

All internal math uses SI units; callers convert for display only.
"""
from __future__ import annotations

from math import isfinite, pi, sqrt
from typing import Any

from .fidelity import fidelity_card
from .performance_ext import (
    GAMMA_AIR as GAMMA_AIR,
    G0 as G0,
    P0 as P0,
    R_AIR as R_AIR,
    RHO0 as RHO0,
    T0 as T0,
    analyze_glider_performance,
    analyze_helicopter_performance,
    analyze_hybrid_performance,
    analyze_supersonic_performance,
    electric_battery_range_km,
    fuel_breguet_range_km,
    isa_atmosphere as isa_atmosphere,
)

SUPPORTED_CLASSES = ("ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid")
SUPPORTED_PROPULSION = ("electric", "fuel", "evtol", "unpowered", "hybrid")
UNSUPPORTED_CLASS_REASONS = {
    "airship": "Lighter-than-air vehicles are governed by aerostatic buoyancy rather than aerodynamic wing loading or rotor disk loading.",
    "custom": "Custom configuration falls outside validated conceptual performance correlations.",
}


def classify_applicability(
    aircraft_class: str,
    propulsion_type: str,
    cruise_mach: float,
    has_wave_drag: bool = False,
) -> dict[str, Any]:
    """Honest cross-configuration scope classification for conceptual performance & weight models."""
    ac = (aircraft_class or "ga").strip().lower()
    prop = (propulsion_type or "electric").strip().lower()
    reasons: list[str] = []
    warnings: list[str] = []
    model_family = "subsonic_fixed_wing"
    fidelity_boundary = (
        "Subsonic conceptual point-mass performance (ISA 1976, parabolic drag polar CD = CD0 + k·CL², "
        "standard propulsion lapse). Does not model viscous stall separation or aeroelastic flutter."
    )

    if ac not in SUPPORTED_CLASSES:
        reasons.append(
            UNSUPPORTED_CLASS_REASONS.get(
                ac,
                f"Aircraft class '{ac}' is outside supported conceptual models ({', '.join(SUPPORTED_CLASSES)}).",
            )
        )
    if prop not in SUPPORTED_PROPULSION:
        reasons.append(
            f"Propulsion type '{prop}' is outside supported ledger propulsion models ({', '.join(SUPPORTED_PROPULSION)})."
        )
    if cruise_mach > 2.5:
        reasons.append(
            f"Hypersonic / high-supersonic cruise Mach ({cruise_mach:.2f} > 2.50) exceeds real-gas & aerodynamic-heating limits of conceptual models."
        )

    if not reasons:
        if ac == "glider":
            if prop != "unpowered":
                reasons.append("Unpowered sailplane/glider model requires propulsion_type='unpowered' (use 'ga' or 'uav' for powered motorgliders).")
            elif cruise_mach >= 0.50:
                reasons.append(f"Glider glide-polar model is valid for low-subsonic flight (M < 0.50), got M={cruise_mach:.2f}.")
            else:
                model_family = "glider"
                fidelity_boundary = (
                    "Unpowered sailplane equilibrium glide polar (parabolic drag polar, still-air glide range, "
                    "and MacCready speed-to-fly). Powered takeoff/climb/range are intentionally omitted."
                )
        elif prop == "unpowered":
            reasons.append(f"Propulsion 'unpowered' is only supported for aircraft_class='glider', not '{ac}'.")
        elif ac == "helicopter":
            if prop not in {"fuel", "electric", "hybrid"}:
                reasons.append(f"Helicopter forward-flight model requires fuel, electric, or hybrid propulsion, not '{prop}'.")
            elif cruise_mach >= 0.40:
                reasons.append(f"Conventional rotorcraft forward flight is limited by retreating-blade stall / tip Mach (M < 0.40), got M={cruise_mach:.2f}.")
            else:
                model_family = "helicopter"
                fidelity_boundary = (
                    "Glauert forward-flight rotorcraft momentum + blade profile + fuselage parasite power model "
                    "(Leishman Ch. 5; advance ratio μ <= 0.40). Does not model BVI or IGE ground cushion."
                )
        elif ac == "supersonic" or cruise_mach >= 1.0:
            if prop != "fuel":
                reasons.append(f"Supersonic flight (M={cruise_mach:.2f}) requires fuel turbojet/turbofan propulsion, not '{prop}'.")
            elif cruise_mach < 0.70 and ac == "supersonic":
                warnings.append(f"Supersonic configuration evaluated at subsonic cruise Mach ({cruise_mach:.2f}); subsonic ferry polar applied with supersonic envelope.")
                model_family = "supersonic"
                fidelity_boundary = (
                    "Supersonic fixed-wing Sears–Haack / Raymer Ch. 12 wave drag + supersonic K(M) + dry/AB turbojet "
                    "ram-recovery lapse (M <= 2.5, h <= 20 km). Excludes inlet shock maps & aero-thermal heating."
                )
            else:
                model_family = "supersonic"
                if not has_wave_drag:
                    warnings.append("Native OpenVSP WaveDrag not present; using analytical Sears–Haack volume wave-drag model (verified_prior).")
                fidelity_boundary = (
                    "Supersonic fixed-wing Sears–Haack / Raymer Ch. 12 wave drag + supersonic K(M) + dry/AB turbojet "
                    "ram-recovery lapse (M <= 2.5, h <= 20 km). Excludes inlet shock maps & aero-thermal heating."
                )
        elif ac == "hybrid" or (prop == "hybrid" and ac in {"ga", "uav", "transport"}):
            if ac == "hybrid" and prop != "hybrid":
                reasons.append(f"Hybrid aircraft class requires propulsion_type='hybrid', not '{prop}'.")
            elif cruise_mach >= 0.88:
                reasons.append(f"Hybrid-electric subsonic model is limited to M < 0.88, got M={cruise_mach:.2f}.")
            else:
                model_family = "hybrid"
                if cruise_mach >= 0.72 and not has_wave_drag:
                    warnings.append(f"Transonic cruise Mach ({cruise_mach:.2f}) without WaveDrag: high-speed drag may be underpredicted.")
                fidelity_boundary = (
                    "Parallel hybrid-electric conceptual model (dual battery + Breguet fuel accounting, "
                    "electric-boost altitude lapse H_P). Excludes dynamic SoC trajectory optimization."
                )
        elif ac == "evtol":
            if prop not in {"evtol", "electric", "hybrid"}:
                reasons.append(f"eVTOL class requires evtol, electric, or hybrid propulsion, not '{prop}'.")
            elif cruise_mach >= 0.50:
                reasons.append(f"eVTOL conceptual model is limited to low-subsonic cruise (M < 0.50), got M={cruise_mach:.2f}.")
            else:
                model_family = "subsonic_fixed_wing"
                fidelity_boundary = (
                    "eVTOL momentum-theory hover + subsonic fixed-wing cruise conceptual model. "
                    "Does not model transition rotor-wing aerodynamic interference."
                )
        else:
            if prop == "evtol":
                warnings.append(f"eVTOL propulsion paired with '{ac}'; vertical takeoff hover pad mode will be applied.")
            if cruise_mach >= 0.88:
                reasons.append(f"High-transonic Mach ({cruise_mach:.2f} >= 0.88) for non-supersonic propulsion '{prop}' is outside subsonic polar validity.")
            elif cruise_mach >= 0.72 and not has_wave_drag:
                warnings.append(f"Transonic cruise Mach ({cruise_mach:.2f}) without WaveDrag/cd_wave: high-speed drag may be underpredicted.")

    applicable = len(reasons) == 0
    return {
        "applicable": applicable,
        "status": "applicable" if applicable else "not_applicable",
        "model_family": model_family if applicable else "not_applicable",
        "aircraft_class": ac,
        "propulsion_type": prop,
        "supported_classes": list(SUPPORTED_CLASSES),
        "supported_propulsion": list(SUPPORTED_PROPULSION),
        "reasons": reasons,
        "warnings": warnings,
        "fidelity_boundary": fidelity_boundary,
    }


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

    obstacle_m = 10.67 if aircraft_class == "transport" else 15.24
    v_s_to = sqrt(2.0 * weight_n / max(1e-6, rho * sref_m2 * cl_max_to))
    v_lof = 1.15 * v_s_to
    v_avg = 0.707 * v_lof

    q_avg = 0.5 * rho * v_avg * v_avg
    cl_g = 0.35 * cl_max_to
    cd_g = cd0 + k_induced * cl_g * cl_g
    # High-bypass turbofan thrust decays ~17% from static to 0.707*Vlof (Raymer Eq. 17.99)
    to_speed_factor = 0.83 if (propulsion_type == "fuel" and engine_type == "jet") else 1.0
    t_avail = thrust_sl_n * to_speed_factor * (sigma ** 0.85)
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
    if propulsion_type == "fuel" and engine_type == "jet":
        # Raymer Eq. 13.8: troposphere sigma^0.7, stratosphere (above 11 km, sigma < 0.297) linear in sigma
        sigma_11 = 0.29708
        lapse = (sigma ** 0.7) if sigma >= sigma_11 else (sigma_11 ** 0.7) * (sigma / sigma_11)
        return thrust_sl_n * lapse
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
    service_roc = 2.54 if aircraft_class == "transport" else 0.508

    altitudes = [i * 1000.0 for i in range(19)]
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
    if aircraft_class not in {"ga", "transport", "supersonic", "hybrid"}:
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
    """Run standard or C4 cross-configuration conceptual performance suite."""
    aircraft_class = str(spec.get("aircraft_class") or "ga").strip().lower()
    propulsion_type = str(spec.get("propulsion_type") or (mission_closure or {}).get("propulsion_type") or "electric").strip().lower()
    engine_type = str(spec.get("engine_type") or (mission_closure or {}).get("engine_type") or ("jet" if aircraft_class == "supersonic" else "piston")).strip().lower()
    cruise_alt_m = float(spec.get("cruise_altitude_m", 3000.0))
    v_cruise_m_s = float(spec.get("v_cruise_m_s", 60.0))
    cruise_atm = isa_atmosphere(cruise_alt_m)
    cruise_mach = v_cruise_m_s / cruise_atm["a_m_s"]

    buildup_drag = (buildup or {}).get("drag") or {}
    buildup_ref = (buildup or {}).get("reference") or {}
    buildup_wave = float(buildup_drag["wave"]) if buildup_drag.get("wave") is not None else None
    has_wave = bool(buildup_wave is not None and buildup_wave > 0.0)

    applicability = classify_applicability(aircraft_class, propulsion_type, cruise_mach, has_wave_drag=has_wave)
    if not applicability["applicable"]:
        return {
            "status": "not_applicable",
            "configuration_model": "not_applicable",
            "applicability": applicability,
            "provenance": {
                "overall": "explicit_assumption",
                "reason": "Configuration is outside validated conceptual performance correlations.",
            },
            "fidelity": None,
            "payload_range": None,
            "field_performance": None,
            "climb_ceiling": None,
            "flight_envelope": None,
            "cost_dapca_iv": None,
        }

    # Resolve shared aerodynamic & mass inputs with explicit per-input provenance tags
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
        ar = 16.0 if aircraft_class == "glider" else (4.0 if aircraft_class == "supersonic" else 8.0)
        provenance["aspect_ratio"] = "explicit_assumption"

    if spec.get("cd0") is not None:
        cd0 = float(spec["cd0"])
        provenance["cd0"] = "user_input"
    elif buildup_drag.get("parasite") is not None:
        cd0 = float(buildup_drag["parasite"])
        provenance["cd0"] = "native_evidence"
    else:
        cd0 = 0.011 if aircraft_class == "glider" else (0.020 if aircraft_class == "supersonic" else 0.025)
        provenance["cd0"] = "explicit_assumption"

    oswald_e = float(spec.get("oswald_e", 0.85 if aircraft_class == "glider" else 0.80))
    provenance["oswald_e"] = "user_input" if spec.get("oswald_e") is not None else "verified_prior"
    oew_kg = float(spec.get("oew_kg") if spec.get("oew_kg") is not None else mtow_kg * 0.60)
    max_payload_kg = float(spec.get("max_payload_kg") if spec.get("max_payload_kg") is not None else max(0.0, mtow_kg - oew_kg) * 0.55)
    max_energy_kg = float(spec.get("max_fuel_or_battery_kg") if spec.get("max_fuel_or_battery_kg") is not None else max(0.0, mtow_kg - oew_kg) * 0.65)
    cl_max = float(spec.get("cl_max", 1.5))
    cl_max_to = float(spec.get("cl_max_to") if spec.get("cl_max_to") is not None else cl_max * 1.15)
    cl_max_ldg = float(spec.get("cl_max_ldg") if spec.get("cl_max_ldg") is not None else cl_max * 1.35)
    tsfc = float(spec.get("tsfc_kg_n_hr", 0.062))
    bsfc = float(spec.get("bsfc_kg_kw_hr", 0.28))
    battery_wh = float(spec.get("battery_wh_kg", 250.0))
    reserve = float(spec.get("reserve_fraction", 0.15))
    eta_prop = float(spec.get("propulsive_efficiency", 0.80))

    family = applicability["model_family"]
    if family == "glider":
        return analyze_glider_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            mtow_kg=mtow_kg, oew_kg=oew_kg, sref_m2=sref_m2, ar=ar, cd0=cd0,
            oswald_e=oswald_e, cl_max=cl_max, cruise_alt_m=cruise_alt_m, v_cruise_m_s=v_cruise_m_s,
        )

    if family == "helicopter":
        return analyze_helicopter_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            propulsion_type=propulsion_type, engine_type=engine_type,
            mtow_kg=mtow_kg, oew_kg=oew_kg, max_payload_kg=max_payload_kg, max_energy_kg=max_energy_kg,
            cruise_alt_m=cruise_alt_m, bsfc_kg_kw_hr=bsfc, battery_wh_kg=battery_wh, reserve_fraction=reserve,
        )

    k_induced = 1.0 / max(1e-6, pi * ar * oswald_e)
    q_cr = 0.5 * cruise_atm["rho_kg_m3"] * v_cruise_m_s * v_cruise_m_s
    cl_cr = (mtow_kg * G0) / max(1e-6, q_cr * sref_m2)
    cd_cr = cd0 + k_induced * cl_cr * cl_cr
    ld_cruise = cl_cr / max(1e-6, cd_cr)

    tw_sl = float(spec.get("thrust_weight_sl", 0.30 if propulsion_type != "evtol" else 1.45))
    thrust_sl_n = tw_sl * mtow_kg * G0
    if spec.get("power_sl_kw") is not None:
        power_sl_w = float(spec["power_sl_kw"]) * 1000.0
        # Derive consistent takeoff-run propeller thrust (eta_to ~ 0.56 at 0.707*Vlof) when thrust_weight_sl omitted
        if engine_type != "jet" and spec.get("thrust_weight_sl") is None:
            v_s_to_est = sqrt(2.0 * mtow_kg * G0 / max(1e-6, RHO0 * sref_m2 * cl_max_to))
            thrust_sl_n = 0.56 * power_sl_w / max(12.0, 0.81 * v_s_to_est)
    else:
        power_sl_w = thrust_sl_n * max(25.0, v_cruise_m_s * 0.65)

    v_mo_m_s = float(spec.get("v_mo_m_s") if spec.get("v_mo_m_s") is not None else v_cruise_m_s * 1.28)
    m_mo = float(spec.get("m_mo") if spec.get("m_mo") is not None else min(0.86, max(0.35, cruise_mach * 1.20)))

    if family == "supersonic":
        res = analyze_supersonic_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            buildup_wave=buildup_wave, mtow_kg=mtow_kg, oew_kg=oew_kg,
            max_payload_kg=max_payload_kg, max_energy_kg=max_energy_kg,
            sref_m2=sref_m2, ar=ar, cd0=cd0, oswald_e=oswald_e,
            cl_max=cl_max, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
            thrust_sl_dry_n=thrust_sl_n, tsfc_kg_n_hr=tsfc, reserve_fraction=reserve,
            cruise_alt_m=cruise_alt_m, v_cruise_m_s=v_cruise_m_s, cruise_mach=cruise_mach,
            field_fn=compute_field_performance,
        )
        if spec.get("include_cost", False):
            res["cost_dapca_iv"] = compute_dapca_iv(
                aircraft_class="supersonic", oew_kg=oew_kg,
                v_max_m_s=max(v_cruise_m_s, 360.0), production_qty=int(spec.get("production_qty", 100)),
            )
        return res

    if family == "hybrid":
        res = analyze_hybrid_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            aircraft_class=aircraft_class, engine_type=engine_type,
            mtow_kg=mtow_kg, oew_kg=oew_kg, max_payload_kg=max_payload_kg, max_energy_kg=max_energy_kg,
            sref_m2=sref_m2, ar=ar, cd0=cd0, oswald_e=oswald_e, k_induced=k_induced,
            cl_cr=cl_cr, ld_cruise=ld_cruise, cl_max=cl_max, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
            thrust_sl_n=thrust_sl_n, power_sl_w=power_sl_w, eta_prop=eta_prop,
            tsfc_kg_n_hr=tsfc, bsfc_kg_kw_hr=bsfc, battery_wh_kg=battery_wh, reserve_fraction=reserve,
            cruise_alt_m=cruise_alt_m, v_cruise_m_s=v_cruise_m_s, cruise_mach=cruise_mach,
            v_mo_m_s=v_mo_m_s, m_mo=m_mo, field_fn=compute_field_performance,
        )
        if spec.get("include_cost", False):
            res["cost_dapca_iv"] = compute_dapca_iv(
                aircraft_class="hybrid", oew_kg=oew_kg,
                v_max_m_s=v_mo_m_s, production_qty=int(spec.get("production_qty", 100)),
            )
        return res

    payload_range = compute_payload_range(
        propulsion_type=propulsion_type,
        engine_type=engine_type,
        mtow_kg=mtow_kg,
        oew_kg=oew_kg,
        max_payload_kg=max_payload_kg,
        max_fuel_or_battery_kg=max_energy_kg,
        v_cruise_m_s=v_cruise_m_s,
        ld_cruise=ld_cruise,
        tsfc_kg_n_hr=tsfc,
        bsfc_kg_kw_hr=bsfc,
        eta_prop=eta_prop,
        battery_wh_kg=battery_wh,
        reserve_fraction=reserve,
        evtol_hover_wh=float(spec.get("evtol_hover_wh", 0.0)),
    )
    field_perf = compute_field_performance(
        aircraft_class=aircraft_class,
        propulsion_type=propulsion_type,
        engine_type=engine_type,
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
        "configuration_model": "subsonic_fixed_wing",
        "applicability": applicability,
        "provenance": provenance,
        "fidelity": fidelity_card("perf_subsonic_fixed_wing"),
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
