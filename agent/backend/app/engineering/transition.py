"""Multi-regime conceptual physics extensions (Phase P1-C).

Covers the five target multi-vehicle archetypes without duplicating ISA or sizing kernels:
1. eVTOL (lift+cruise / tiltrotor / multicopter): speed-vs-wing-lift-share transition corridor,
   OEI (One-Engine-Inoperative) hover margin, and battery C-rate voltage/thermal derating.
2. V-BAT ducted-fan tailsitter: shrouded-fan momentum thrust augmentation (with lip/gap loss)
   and 90-degree pitch-over slipstream vane control authority vs crosswind overturning moment.
3. Jet-VTOL UAV: hot-gas re-ingestion (HGI) + ground suckdown net hover T/W margin and
   dedicated hover TSFC fuel-burn rate sensitivity.
4. Transonic CCA (YFQ-44A/48A) & BWB/flying-wing: Korn drag-divergence Mach number (M_dd),
   critical Mach (M_cr), and Lock fourth-power transonic wave-drag increment.
"""
from __future__ import annotations

from math import atan2, cos, degrees, isfinite, pi, radians, sqrt
from typing import Any

from .atmosphere import (
    G0,
    hover_power_per_weight_w_n,
    isa_atmosphere,
    shroud_power_reduction_factor,
)
from .fidelity import fidelity_card


def evaluate_evtol_transition(
    *,
    vtol_mode: str,
    mtow_kg: float,
    sref_m2: float | None,
    cd0: float,
    k_induced: float,
    cl_max: float,
    thrust_sl_n: float,
    hover_disk_loading_pa: float = 450.0,
    figure_of_merit: float = 0.72,
    hover_drivetrain_efficiency: float = 0.85,
    propulsive_efficiency: float = 0.80,
    n_rotors: int | None = None,
    battery_energy_wh: float | None = None,
    field_altitude_m: float = 0.0,
) -> dict[str, Any]:
    """Evaluate eVTOL hover-to-cruise transition corridor, OEI hover margin, and battery C-rate."""
    weight_n = mtow_kg * G0
    atm = isa_atmosphere(field_altitude_m)
    rho = atm["rho_kg_m3"]
    sigma = atm["sigma"]
    dl = max(30.0, float(hover_disk_loading_pa))
    fm = min(0.95, max(0.35, float(figure_of_merit)))
    eta_h = min(0.98, max(0.50, float(hover_drivetrain_efficiency)))
    eta_p = min(0.98, max(0.45, float(propulsive_efficiency)))
    default_n = 4 if vtol_mode == "tiltrotor_tiltwing" else 6
    rotors = max(2, int(n_rotors)) if n_rotors is not None else default_n

    p_hover_elec_w = weight_n * hover_power_per_weight_w_n(dl, rho, fm, drivetrain_efficiency=eta_h)
    tw_installed = thrust_sl_n / max(weight_n, 1e-6)
    rho_lapse = max(0.05, sigma) ** (1.0 / 3.0)
    tw_field = tw_installed * rho_lapse
    tw_oei = tw_field * ((rotors - 1.0) / float(rotors))
    dl_oei = dl * (float(rotors) / (rotors - 1.0))
    p_oei_elec_w = weight_n * hover_power_per_weight_w_n(dl_oei, rho, fm, drivetrain_efficiency=eta_h)
    oei_feasible = tw_oei >= 1.05

    corridor: list[dict[str, Any]] = []
    v_transition_complete: float | None = None
    peak_power_w = p_hover_elec_w
    if vtol_mode != "multicopter" and sref_m2 is not None and sref_m2 > 0.0:
        cl_tr = max(0.4, 0.80 * cl_max)
        v_stall = sqrt(2.0 * weight_n / max(rho * sref_m2 * cl_max, 1e-6))
        v_wingborne = sqrt(2.0 * weight_n / max(rho * sref_m2 * cl_tr, 1e-6))
        v_transition_complete = round(v_wingborne, 2)
        v_top = max(v_wingborne * 1.15, v_stall * 1.35)
        n_pts = 9
        for i in range(n_pts):
            v = v_top * (i / (n_pts - 1))
            q = 0.5 * rho * v * v
            wing_lift_n = min(weight_n, q * sref_m2 * cl_tr)
            wing_share = wing_lift_n / max(weight_n, 1e-6)
            t_vert = max(0.0, weight_n - wing_lift_n)
            cl_eff = wing_lift_n / max(q * sref_m2, 1e-6) if v > 1.0 else 0.0
            cd_eff = cd0 + k_induced * cl_eff * cl_eff
            drag_n = q * sref_m2 * cd_eff
            # Lift+cruise carries stopped/stowed lift-rotor drag penalty during transition (~15% CD0).
            if vtol_mode == "lift_cruise" and wing_share < 0.99:
                drag_n += q * sref_m2 * (0.15 * cd0)
            p_vert_w = (
                t_vert * hover_power_per_weight_w_n(dl * max(0.05, 1.0 - wing_share), rho, fm, drivetrain_efficiency=eta_h)
                if t_vert > 1e-3
                else 0.0
            )
            p_fwd_w = (drag_n * v / eta_p) if v > 0.5 else 0.0
            p_tot_w = p_vert_w + p_fwd_w
            peak_power_w = max(peak_power_w, p_tot_w)
            tilt_deg = degrees(atan2(drag_n, max(t_vert, 1e-3))) if vtol_mode == "tiltrotor_tiltwing" else None
            corridor.append({
                "speed_m_s": round(v, 2),
                "wing_lift_fraction": round(wing_share, 4),
                "rotor_vertical_thrust_n": round(t_vert, 2),
                "forward_drag_n": round(drag_n, 2),
                "tilt_angle_from_vertical_deg": round(tilt_deg, 2) if tilt_deg is not None else None,
                "electrical_power_kw": round(p_tot_w / 1000.0, 3),
            })

    c_rate_info: dict[str, Any] | None = None
    warnings: list[str] = []
    if battery_energy_wh is not None and isfinite(battery_energy_wh) and battery_energy_wh > 0.0:
        c_hover = p_hover_elec_w / battery_energy_wh
        c_peak = peak_power_w / battery_energy_wh
        c_oei = p_oei_elec_w / battery_energy_wh
        # First-order internal-resistance voltage sag estimate (~1.8% per C, capped at 25%).
        sag_hover_frac = min(0.25, 0.018 * c_hover)
        sag_oei_frac = min(0.25, 0.018 * c_oei)
        c_rate_info = {
            "battery_energy_wh": round(battery_energy_wh, 2),
            "c_rate_hover": round(c_hover, 3),
            "c_rate_transition_peak": round(c_peak, 3),
            "c_rate_oei": round(c_oei, 3),
            "voltage_sag_hover_frac": round(sag_hover_frac, 4),
            "voltage_sag_oei_frac": round(sag_oei_frac, 4),
            "thermal_derating_warning": c_hover > 3.0 or c_oei > 5.0,
        }
        if c_hover > 3.0:
            warnings.append(f"Hover discharge rate {c_hover:.2f}C exceeds typical 3C continuous Li-ion thermal envelope.")
        if c_oei > 5.0:
            warnings.append(f"OEI hover discharge rate {c_oei:.2f}C exceeds 5C burst limit; size battery for power, not energy alone.")
    if not oei_feasible:
        warnings.append(
            f"OEI hover thrust-to-weight {tw_oei:.2f} < 1.05 with {rotors} rotors (installed T/W={tw_installed:.2f}); "
            "increase installed rotor thrust margin or rotor count."
        )

    return {
        "regime": "evtol_transition",
        "vtol_mode": vtol_mode,
        "n_rotors": rotors,
        "hover_power_kw": round(p_hover_elec_w / 1000.0, 3),
        "oei_hover_power_kw": round(p_oei_elec_w / 1000.0, 3),
        "oei_power_ratio": round(p_oei_elec_w / max(p_hover_elec_w, 1e-6), 4),
        "tw_installed": round(tw_installed, 4),
        "tw_oei": round(tw_oei, 4),
        "oei_hover_feasible": oei_feasible,
        "transition_complete_speed_m_s": v_transition_complete,
        "corridor": corridor,
        "battery_c_rate": c_rate_info,
        "warnings": warnings,
        "fidelity": fidelity_card("regime_transition_vtol"),
    }


def evaluate_ducted_tailsitter(
    *,
    mtow_kg: float,
    duct_diameter_m: float | None = None,
    shroud_area_ratio: float = 1.05,
    lip_loss_factor: float = 0.90,
    figure_of_merit: float = 0.75,
    hover_drivetrain_efficiency: float = 0.85,
    vane_area_m2: float | None = None,
    vane_moment_arm_m: float | None = None,
    vane_cl_max: float = 1.1,
    sref_m2: float | None = None,
    crosswind_m_s: float = 10.0,
    field_altitude_m: float = 0.0,
) -> dict[str, Any]:
    """Evaluate V-BAT style ducted-fan tailsitter shroud thrust gain and 90-deg pitch-over vane authority."""
    weight_n = mtow_kg * G0
    rho = isa_atmosphere(field_altitude_m)["rho_kg_m3"]
    sigma_d = min(1.8, max(0.8, float(shroud_area_ratio)))
    eta_lip = min(1.0, max(0.65, float(lip_loss_factor)))
    fm = min(0.95, max(0.40, float(figure_of_merit)))
    eta_h = min(0.98, max(0.50, float(hover_drivetrain_efficiency)))

    # Default duct diameter scales with MTOW at typical 350 Pa disk loading if not explicitly provided.
    d_duct = float(duct_diameter_m) if (duct_diameter_m is not None and duct_diameter_m > 0.0) else sqrt(
        4.0 * weight_n / max(pi * 350.0, 1e-6)
    )
    a_throat = 0.25 * pi * d_duct * d_duct
    a_exit = a_throat * sigma_d
    dl_pa = weight_n / max(a_throat, 1e-6)

    # Shrouded momentum theory: P_shroud / P_open = 1 / K_P, where K_P = eta_lip * sqrt(2 * sigma_d)
    # clamped to [1.0, 1.55] to avoid unphysical diffuser claims past separation.
    power_reduction_factor = shroud_power_reduction_factor(sigma_d, lip_loss_factor=eta_lip)
    fixed_power_thrust_gain = power_reduction_factor ** (2.0 / 3.0)

    p_open_w = weight_n * hover_power_per_weight_w_n(dl_pa, rho, fm, drivetrain_efficiency=eta_h, shroud_augmentation=1.0)
    p_shrouded_w = weight_n * hover_power_per_weight_w_n(
        dl_pa, rho, fm, drivetrain_efficiency=eta_h, shroud_augmentation=power_reduction_factor
    )

    # Exit slipstream velocity for shrouded momentum disk: T = rho * A_exit * v_e^2 -> v_e = sqrt(T / (rho * A_exit)).
    v_exit = sqrt(weight_n / max(rho * a_exit, 1e-6))
    q_slip = 0.5 * rho * v_exit * v_exit

    # Cruciform slipstream vane control moment vs crosswind wing/body overturning moment during pitch-over.
    s_vane = float(vane_area_m2) if (vane_area_m2 is not None and vane_area_m2 > 0.0) else (0.30 * a_exit)
    l_vane = float(vane_moment_arm_m) if (vane_moment_arm_m is not None and vane_moment_arm_m > 0.0) else (1.4 * d_duct)
    m_vane_nm = q_slip * s_vane * float(vane_cl_max) * l_vane

    s_wing = float(sref_m2) if (sref_m2 is not None and sref_m2 > 0.0) else (3.5 * a_throat)
    # Crosswind gust normal to vertical wing/fuselage anchored to airframe duct scale (0.49 * D_duct,
    # independent of aft vane moment arm so increasing vane_moment_arm_m directly improves authority).
    l_disturb_m = 0.49 * d_duct
    q_wind = 0.5 * rho * float(crosswind_m_s) ** 2
    m_disturb_nm = max(1e-3, q_wind * s_wing * 1.2 * l_disturb_m)
    authority_ratio = m_vane_nm / m_disturb_nm
    controllable = authority_ratio >= 1.5

    warnings: list[str] = []
    if not controllable:
        warnings.append(
            f"Tailsitter pitch-over vane authority ratio {authority_ratio:.2f} < 1.50 in {crosswind_m_s:.1f} m/s crosswind; "
            "increase aft vane area, moment arm, or exit slipstream velocity."
        )
    if sigma_d > 1.35:
        warnings.append(
            f"Diffuser expansion ratio Ae/Amin={sigma_d:.2f} > 1.35 risks internal diffuser stall without active boundary-layer control."
        )

    return {
        "regime": "ducted_tailsitter",
        "duct_diameter_m": round(d_duct, 4),
        "throat_area_m2": round(a_throat, 5),
        "exit_area_m2": round(a_exit, 5),
        "shroud_area_ratio": round(sigma_d, 4),
        "lip_loss_factor": round(eta_lip, 3),
        "disk_loading_pa": round(dl_pa, 2),
        "shroud_power_reduction_factor": round(power_reduction_factor, 4),
        "fixed_power_thrust_gain": round(fixed_power_thrust_gain, 4),
        "hover_power_open_kw": round(p_open_w / 1000.0, 3),
        "hover_power_shrouded_kw": round(p_shrouded_w / 1000.0, 3),
        "exit_slipstream_m_s": round(v_exit, 2),
        "slipstream_q_pa": round(q_slip, 2),
        "vane_max_moment_nm": round(m_vane_nm, 2),
        "crosswind_overturning_moment_nm": round(m_disturb_nm, 2),
        "crosswind_m_s": round(float(crosswind_m_s), 2),
        "pitch_over_authority_ratio": round(authority_ratio, 3),
        "pitch_over_controllable": controllable,
        "warnings": warnings,
        "fidelity": fidelity_card("regime_transition_vtol"),
    }


def evaluate_prop_tailsitter(
    *,
    mtow_kg: float,
    n_rotors: int = 2,
    rotor_diameter_m: float | None = None,
    figure_of_merit: float = 0.72,
    hover_drivetrain_efficiency: float = 0.85,
    elevon_immersed_area_m2: float | None = None,
    elevon_moment_arm_m: float | None = None,
    elevon_cl_max: float = 0.95,
    sref_m2: float | None = None,
    crosswind_m_s: float = 8.0,
    field_altitude_m: float = 0.0,
) -> dict[str, Any]:
    """Evaluate open-prop twin/quad-rotor flying-wing tailsitter hover power and slipstream pitch-over authority.

    Exploratory conceptual momentum-theory estimate (strictly separate from native cruise VSPAERO).
    """
    weight_n = mtow_kg * G0
    rho = isa_atmosphere(field_altitude_m)["rho_kg_m3"]
    n_r = max(1, int(n_rotors or 2))
    fm = min(0.92, max(0.40, float(figure_of_merit)))
    eta_h = min(0.98, max(0.50, float(hover_drivetrain_efficiency)))

    # Default open-prop diameter scales with MTOW at ~220 Pa disk loading if omitted.
    if rotor_diameter_m is not None and float(rotor_diameter_m) > 0.0:
        d_prop = float(rotor_diameter_m)
    else:
        a_total_default = weight_n / 220.0
        d_prop = sqrt(4.0 * (a_total_default / n_r) / pi)
    a_single = 0.25 * pi * d_prop * d_prop
    a_total = n_r * a_single
    dl_pa = weight_n / max(a_total, 1e-6)

    p_hover_w = weight_n * hover_power_per_weight_w_n(
        dl_pa, rho, fm, drivetrain_efficiency=eta_h, shroud_augmentation=1.0
    )
    # Induced velocity at disk: v_i = sqrt(DL / (2 * rho)); slipstream velocity over aft elevons ~ 1.6 * v_i.
    v_induced = sqrt(dl_pa / max(2.0 * rho, 1e-6))
    v_slip = 1.6 * v_induced
    q_slip = 0.5 * rho * v_slip * v_slip

    s_wing = float(sref_m2) if (sref_m2 is not None and float(sref_m2) > 0.0) else max(4.5 * a_total, 0.25)
    # Immersed elevon area in propwash defaults to ~22% of propwash span * chord fraction (conservative).
    s_elev = (
        float(elevon_immersed_area_m2)
        if (elevon_immersed_area_m2 is not None and float(elevon_immersed_area_m2) > 0.0)
        else max(0.18 * s_wing, 0.04)
    )
    l_elev = (
        float(elevon_moment_arm_m)
        if (elevon_moment_arm_m is not None and float(elevon_moment_arm_m) > 0.0)
        else (0.65 * d_prop)
    )
    m_elev_nm = q_slip * s_elev * float(elevon_cl_max) * l_elev

    l_disturb_m = 0.35 * sqrt(s_wing)
    q_wind = 0.5 * rho * float(crosswind_m_s) ** 2
    m_disturb_nm = max(1e-3, q_wind * s_wing * 1.15 * l_disturb_m)
    authority_ratio = m_elev_nm / m_disturb_nm
    controllable = authority_ratio >= 1.5

    warnings: list[str] = []
    if not controllable:
        warnings.append(
            f"Open-prop tailsitter pitch-over elevon authority ratio {authority_ratio:.2f} < 1.50 in "
            f"{crosswind_m_s:.1f} m/s crosswind; enlarge propwash-immersed elevons or shorten wing overhang."
        )
    if n_r < 2:
        warnings.append("Single open-prop tailsitter lacks differential-thrust roll/yaw control in hover.")
    if dl_pa > 450.0:
        warnings.append(f"Open-prop hover disk loading {dl_pa:.0f} Pa is high (> 450 Pa); hover power draw will be steep.")

    return {
        "regime": "prop_tailsitter",
        "n_rotors": n_r,
        "rotor_diameter_m": round(d_prop, 4),
        "total_disk_area_m2": round(a_total, 5),
        "disk_loading_pa": round(dl_pa, 2),
        "hover_power_kw": round(p_hover_w / 1000.0, 3),
        "induced_velocity_m_s": round(v_induced, 2),
        "elevon_slipstream_m_s": round(v_slip, 2),
        "slipstream_q_pa": round(q_slip, 2),
        "elevon_max_moment_nm": round(m_elev_nm, 2),
        "crosswind_overturning_moment_nm": round(m_disturb_nm, 2),
        "crosswind_m_s": round(float(crosswind_m_s), 2),
        "pitch_over_authority_ratio": round(authority_ratio, 3),
        "pitch_over_controllable": controllable,
        "differential_thrust_available": n_r >= 2,
        "warnings": warnings,
        "fidelity": fidelity_card("regime_transition_vtol"),
    }


def evaluate_jet_vtol_hover(
    *,
    mtow_kg: float,
    thrust_sl_n: float,
    tsfc_kg_n_hr: float,
    hover_tsfc_kg_n_hr: float | None = None,
    suckdown_loss_fraction: float = 0.06,
    hgi_delta_t_k: float = 15.0,
    field_altitude_m: float = 0.0,
    fuel_mass_kg: float | None = None,
) -> dict[str, Any]:
    """Evaluate vectored-jet VTOL hover margin with ground suckdown, hot-gas re-ingestion, and fuel burn."""
    weight_n = mtow_kg * G0
    atm = isa_atmosphere(field_altitude_m)
    sigma = atm["sigma"]
    t_amb = atm["T_k"]

    suckdown = min(0.35, max(0.0, float(suckdown_loss_fraction)))
    d_t = max(0.0, float(hgi_delta_t_k))
    # Turbojet density/temperature thrust lapse: sigma^0.7 * (T_amb / (T_amb + dT_HGI))^0.7
    alt_lapse = max(0.1, sigma ** 0.7)
    hgi_lapse = (t_amb / max(t_amb + d_t, 1.0)) ** 0.7
    t_avail_net_n = thrust_sl_n * alt_lapse * hgi_lapse * (1.0 - suckdown)
    tw_installed = thrust_sl_n / max(weight_n, 1e-6)
    tw_hover_eff = t_avail_net_n / max(weight_n, 1e-6)
    hover_feasible = tw_hover_eff >= 1.10

    eff_hover_tsfc = float(hover_tsfc_kg_n_hr) if (hover_tsfc_kg_n_hr is not None and hover_tsfc_kg_n_hr > 0.0) else (float(tsfc_kg_n_hr) * 1.15)
    t_required_hover_n = weight_n / max(1.0 - suckdown, 0.5)
    fuel_flow_kg_s = (eff_hover_tsfc / 3600.0) * t_required_hover_n
    fuel_kg_per_min = fuel_flow_kg_s * 60.0
    max_hover_min = (float(fuel_mass_kg) / fuel_kg_per_min) if (fuel_mass_kg is not None and fuel_mass_kg > 0.0 and fuel_kg_per_min > 0.0) else None

    warnings: list[str] = []
    if not hover_feasible:
        warnings.append(
            f"Net jet-VTOL hover T/W={tw_hover_eff:.3f} < 1.10 after suckdown ({suckdown*100:.1f}%) and "
            f"HGI (+{d_t:.1f} K); increase installed thrust or reduce hover weight."
        )
    if max_hover_min is not None and max_hover_min < 5.0:
        warnings.append(f"Full-fuel jet hover endurance is only {max_hover_min:.2f} min; keep vertical segments under 60 s.")

    return {
        "regime": "jet_vtol_hover",
        "tw_installed_sl": round(tw_installed, 4),
        "altitude_lapse": round(alt_lapse, 4),
        "hgi_delta_t_k": round(d_t, 2),
        "hgi_thrust_lapse": round(hgi_lapse, 4),
        "suckdown_loss_fraction": round(suckdown, 4),
        "tw_hover_effective": round(tw_hover_eff, 4),
        "hover_feasible": hover_feasible,
        "hover_tsfc_kg_n_hr": round(eff_hover_tsfc, 5),
        "hover_fuel_kg_per_min": round(fuel_kg_per_min, 3),
        "max_hover_endurance_min": round(max_hover_min, 2) if max_hover_min is not None else None,
        "warnings": warnings,
        "fidelity": fidelity_card("regime_transition_vtol"),
    }


def evaluate_transonic_korn(
    *,
    cruise_mach: float,
    cl_cruise: float,
    t_c_ratio: float = 0.10,
    sweep_c4_deg: float = 30.0,
    kappa_a: float = 0.95,
) -> dict[str, Any]:
    """Korn equation transonic drag-divergence Mach (M_dd) and Lock fourth-power wave-drag increment."""
    cos_sw = max(0.35, cos(radians(float(sweep_c4_deg))))
    tc = min(0.30, max(0.03, float(t_c_ratio)))
    ka = min(0.96, max(0.84, float(kappa_a)))
    cl = max(0.0, float(cl_cruise))

    m_dd = (ka / cos_sw) - (tc / (cos_sw * cos_sw)) - (cl / (10.0 * (cos_sw ** 3)))
    m_cr = m_dd - (0.1 / 80.0) ** (1.0 / 3.0)
    cd_wave_korn = (20.0 * ((cruise_mach - m_cr) ** 4)) if cruise_mach > m_cr else 0.0
    margin = m_dd - cruise_mach

    warnings: list[str] = []
    if cruise_mach > m_dd:
        warnings.append(
            f"Cruise Mach {cruise_mach:.3f} exceeds Korn drag-divergence Mach M_dd={m_dd:.3f} "
            f"(estimated Lock wave-drag increment ΔCDw={cd_wave_korn:.4f}); increase quarter-chord sweep or reduce t/c."
        )

    return {
        "regime": "transonic_korn",
        "kappa_a": round(ka, 3),
        "t_c_ratio": round(tc, 4),
        "sweep_c4_deg": round(float(sweep_c4_deg), 2),
        "cl_cruise": round(cl, 4),
        "cruise_mach": round(cruise_mach, 4),
        "m_cr": round(m_cr, 4),
        "m_dd": round(m_dd, 4),
        "mach_margin_to_mdd": round(margin, 4),
        "cd_wave_korn_est": round(cd_wave_korn, 6),
        "exceeds_mdd": cruise_mach > m_dd,
        "warnings": warnings,
        "fidelity": fidelity_card("transonic_korn_drag"),
    }


def evaluate_regime_extensions(
    spec: dict[str, Any],
    taxonomy: dict[str, Any],
    *,
    propulsion_type: str = "electric",
    mtow_kg: float,
    max_energy_kg: float,
    sref_m2: float | None,
    cd0: float,
    k_induced: float,
    cl_max: float,
    cl_cr: float,
    thrust_sl_n: float,
    tsfc_kg_n_hr: float,
    battery_wh_kg: float,
    eta_prop: float,
    cruise_mach: float,
    hover_disk_loading_pa_override: float | None = None,
) -> dict[str, Any] | None:
    """Dispatch active multi-regime physics analyses driven by the 4D orthogonal taxonomy."""
    vtol_mode = taxonomy["vtol_mode"]
    topology = taxonomy["airframe_topology"]
    speed_regime = taxonomy["speed_regime"]
    field_alt = float(spec.get("field_altitude_m", 0.0))

    sections: dict[str, Any] = {}
    if vtol_mode in {"lift_cruise", "tiltrotor_tiltwing", "multicopter"}:
        batt_wh = spec.get("battery_energy_wh")
        if batt_wh is None and max_energy_kg > 0.0 and propulsion_type in {"electric", "evtol", "hybrid"}:
            if spec.get("hybrid_battery_mass_kg") is not None:
                batt_mass = max(0.0, float(spec["hybrid_battery_mass_kg"]))
            elif propulsion_type == "hybrid":
                batt_mass = 0.40 * max_energy_kg
            else:
                batt_mass = max_energy_kg
            if batt_mass > 0.0:
                batt_wh = batt_mass * battery_wh_kg
        dl_val = (
            float(spec["hover_disk_loading_pa"])
            if spec.get("hover_disk_loading_pa") is not None
            else (float(hover_disk_loading_pa_override) if hover_disk_loading_pa_override is not None else 450.0)
        )
        sections["evtol_transition"] = evaluate_evtol_transition(
            vtol_mode=vtol_mode,
            mtow_kg=mtow_kg,
            sref_m2=sref_m2,
            cd0=cd0,
            k_induced=k_induced,
            cl_max=cl_max,
            thrust_sl_n=thrust_sl_n,
            hover_disk_loading_pa=dl_val,
            figure_of_merit=float(spec["figure_of_merit"]) if spec.get("figure_of_merit") is not None else 0.72,
            hover_drivetrain_efficiency=float(spec["drivetrain_efficiency"]) if spec.get("drivetrain_efficiency") is not None else 0.85,
            propulsive_efficiency=eta_prop,
            n_rotors=spec.get("n_rotors"),
            battery_energy_wh=float(batt_wh) if batt_wh is not None else None,
            field_altitude_m=field_alt,
        )
    elif vtol_mode == "tailsitter_ducted":
        crosswind_val = float(spec["crosswind_m_s"]) if spec.get("crosswind_m_s") is not None else 10.0
        sections["ducted_tailsitter"] = evaluate_ducted_tailsitter(
            mtow_kg=mtow_kg,
            duct_diameter_m=spec.get("rotor_diameter_m"),
            shroud_area_ratio=float(spec["shroud_area_ratio"]) if spec.get("shroud_area_ratio") is not None else 1.05,
            lip_loss_factor=float(spec["lip_loss_factor"]) if spec.get("lip_loss_factor") is not None else 0.90,
            figure_of_merit=float(spec["figure_of_merit"]) if spec.get("figure_of_merit") is not None else 0.75,
            hover_drivetrain_efficiency=float(spec["drivetrain_efficiency"]) if spec.get("drivetrain_efficiency") is not None else 0.85,
            vane_area_m2=spec.get("vane_area_m2"),
            vane_moment_arm_m=spec.get("vane_moment_arm_m"),
            sref_m2=sref_m2,
            crosswind_m_s=crosswind_val,
            field_altitude_m=field_alt,
        )
    elif vtol_mode == "tailsitter_prop":
        crosswind_val = float(spec["crosswind_m_s"]) if spec.get("crosswind_m_s") is not None else 8.0
        sections["prop_tailsitter"] = evaluate_prop_tailsitter(
            mtow_kg=mtow_kg,
            n_rotors=int(spec.get("n_rotors") or 2),
            rotor_diameter_m=spec.get("rotor_diameter_m"),
            figure_of_merit=float(spec["figure_of_merit"]) if spec.get("figure_of_merit") is not None else 0.72,
            hover_drivetrain_efficiency=float(spec["drivetrain_efficiency"]) if spec.get("drivetrain_efficiency") is not None else 0.85,
            elevon_immersed_area_m2=spec.get("vane_area_m2"),
            elevon_moment_arm_m=spec.get("vane_moment_arm_m"),
            sref_m2=sref_m2,
            crosswind_m_s=crosswind_val,
            field_altitude_m=field_alt,
        )
    elif vtol_mode == "jet_vtol_vectored":
        sections["jet_vtol_hover"] = evaluate_jet_vtol_hover(
            mtow_kg=mtow_kg,
            thrust_sl_n=thrust_sl_n,
            tsfc_kg_n_hr=tsfc_kg_n_hr,
            hover_tsfc_kg_n_hr=spec.get("hover_tsfc_kg_n_hr"),
            suckdown_loss_fraction=float(spec["hover_suckdown_fraction"]) if spec.get("hover_suckdown_fraction") is not None else 0.06,
            hgi_delta_t_k=float(spec["hgi_delta_t_k"]) if spec.get("hgi_delta_t_k") is not None else 15.0,
            field_altitude_m=field_alt,
            fuel_mass_kg=max_energy_kg if max_energy_kg > 0.0 else None,
        )

    if (
        speed_regime != "supersonic"
        and 0.60 <= cruise_mach <= 1.05
        and (speed_regime == "high_subsonic_transonic" or topology in {"vtail_ucav", "bwb", "tailless_flying_wing"})
    ):
        default_sweep = 35.0 if topology in {"bwb", "tailless_flying_wing"} else (30.0 if topology == "vtail_ucav" else 25.0)
        sections["transonic_korn"] = evaluate_transonic_korn(
            cruise_mach=cruise_mach,
            cl_cruise=cl_cr,
            t_c_ratio=float(spec["t_c_ratio"]) if spec.get("t_c_ratio") is not None else 0.10,
            sweep_c4_deg=float(spec["sweep_c4_deg"]) if spec.get("sweep_c4_deg") is not None else default_sweep,
            kappa_a=float(spec["korn_kappa_a"]) if spec.get("korn_kappa_a") is not None else 0.95,
        )

    return sections or None
