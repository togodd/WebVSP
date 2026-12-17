"""Class II conceptual component weight estimation (Raymer/Roskam/Torenbeek/Thomas/Prouty)."""
from __future__ import annotations

from math import cos, isfinite, pi, radians, sqrt
from typing import Any

from .atmosphere import isa_atmosphere
from .builtin_priors import CONCEPTUAL_METHOD_CARDS
from .fidelity import fidelity_card
from .sizing import G
from .taxonomy import resolve_vehicle_taxonomy
from .units import convert

_CLASS2_CLASSES = {"ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid"}


def class2_component_weights(params: dict[str, Any]) -> dict[str, Any]:
    """Conceptual Class II component weight buildup (Raymer/Roskam/Torenbeek/Thomas/Prouty)."""
    ac_class = str(params.get("aircraft_class") or "ga").lower()
    if ac_class not in _CLASS2_CLASSES:
        raise ValueError(f"aircraft_class must be one of {sorted(_CLASS2_CLASSES)}")

    mtow_kg = float(params["mtow_kg"])
    if not isfinite(mtow_kg) or mtow_kg <= 0:
        raise ValueError("Class II weight input MTOW must be finite and positive")
    default_n_lim = {
        "ga": 3.8, "transport": 2.5, "uav": 3.5, "evtol": 3.5,
        "glider": 5.3, "helicopter": 3.5, "supersonic": 7.33, "hybrid": 3.8,
    }[ac_class]
    raw_n_lim = params["n_limit"] if params.get("n_limit") is not None else params.get("n_max")
    n_limit = float(raw_n_lim) if raw_n_lim is not None else default_n_lim
    n_ult = 1.5 * n_limit
    taxonomy = resolve_vehicle_taxonomy(params)
    topology = taxonomy["airframe_topology"]
    vtol_mode = taxonomy["vtol_mode"]
    prop_arch = taxonomy["propulsion_architecture"]
    n_rotors = max(1, int(params["n_rotors"])) if params.get("n_rotors") is not None else 1
    is_multirotor = (ac_class == "helicopter" and n_rotors >= 2) or vtol_mode == "multicopter"
    wingless = ac_class == "helicopter" or taxonomy["is_wingless"]
    default_dl_pa = 120.0 if is_multirotor else 150.0
    rotor_d_explicit: float | None = None
    if params.get("rotor_diameter_m") is not None:
        rotor_d_explicit = float(params["rotor_diameter_m"])
        if not isfinite(rotor_d_explicit) or rotor_d_explicit <= 0:
            raise ValueError("rotor_diameter_m must be finite and positive")
    if params.get("sref_m2") is not None:
        sref_m2 = float(params["sref_m2"])
    elif wingless:
        rotor_d_est = rotor_d_explicit if rotor_d_explicit is not None else sqrt(4.0 * mtow_kg * G / (pi * default_dl_pa * n_rotors))
        sref_m2 = n_rotors * pi * (0.5 * rotor_d_est) ** 2
    else:
        raise ValueError("Class II weight buildup requires positive sref_m2 for winged configurations")
    if params.get("aspect_ratio") is not None:
        ar = float(params["aspect_ratio"])
    elif wingless:
        ar = 6.0
    else:
        raise ValueError("Class II weight buildup requires aspect_ratio > 1 for winged configurations")
    taper = float(params.get("taper_ratio", 0.5))
    tc = float(params.get("t_c_ratio", 0.12))
    sweep_deg = float(params.get("sweep_c4_deg", 0.0))
    lf_m = float(params.get("fuselage_length_m", 0.0)) if params.get("fuselage_length_m") is not None else 0.0
    df_m = float(params.get("fuselage_diameter_m", 0.0)) if params.get("fuselage_diameter_m") is not None else 0.0
    v_cruise = float(params.get("v_cruise_m_s") or params["cruise_speed_m_s"])
    altitude_m = float(params.get("altitude_m", 0.0))
    fuel_kg = float(params.get("fuel_mass_kg", 0.0))
    batt_kg = float(params.get("battery_mass_kg", 0.0))
    payload_kg = float(params.get("payload_mass_kg", 0.0))
    has_explicit_ht = params.get("htail_area_m2") is not None
    has_explicit_vt = params.get("vtail_area_m2") is not None
    s_ht_m2 = (
        float(params["htail_area_m2"])
        if has_explicit_ht
        else (0.0 if (is_multirotor or not taxonomy["has_horizontal_tail"]) else 0.20 * sref_m2)
    )
    s_vt_m2 = (
        float(params["vtail_area_m2"])
        if has_explicit_vt
        else (
            0.0
            if (is_multirotor or not taxonomy["has_vertical_tail"])
            else (0.25 * sref_m2 if topology == "vtail_ucav" else 0.10 * sref_m2)
        )
    )
    default_comp = 0.85 if (ac_class in {"uav", "evtol"} or is_multirotor) else 1.0
    composite_factor = float(params["composite_factor"]) if params.get("composite_factor") is not None else default_comp

    if any(not isfinite(v) or v <= 0 for v in (mtow_kg, n_ult, sref_m2, ar, tc, v_cruise)):
        raise ValueError("Class II weight inputs (MTOW, n_limit, Sref, AR, t/c, Vcruise) must be positive")
    if any(not isfinite(v) or v < 0 for v in (lf_m, df_m, s_ht_m2, s_vt_m2)):
        raise ValueError("Class II fuselage and tail dimensions (Lf, Df, S_ht, S_vt) must be finite and >= 0")

    domain_warnings: list[str] = []
    app = CONCEPTUAL_METHOD_CARDS["prior.raymer.class2.weights"]["applicability"][ac_class]
    mtow_bounds = (0.5, 1000.0) if is_multirotor else tuple(app["mtow_kg"])
    if not (mtow_bounds[0] <= mtow_kg <= mtow_bounds[1]):
        domain_warnings.append(
            f"MTOW={mtow_kg:.2f} kg is outside {ac_class} Class II applicability [{mtow_bounds[0]}, {mtow_bounds[1]}] kg; "
            "treat regression weights as rough conceptual guidance only."
        )
    if not (app["nz_ult"][0] <= n_ult <= app["nz_ult"][1]):
        domain_warnings.append(
            f"Ultimate load factor n_ult={n_ult:.2f} is outside {ac_class} Class II range {app['nz_ult']}."
        )

    w_dg_lb = float(convert(mtow_kg, "kg", "lbm"))
    s_w_ft2 = float(convert(sref_m2, "m**2", "ft**2"))
    s_ht_ft2 = float(convert(s_ht_m2, "m**2", "ft**2"))
    s_vt_ft2 = float(convert(s_vt_m2, "m**2", "ft**2"))
    lf_ft = float(convert(lf_m, "m", "ft"))
    df_ft = float(convert(df_m, "m", "ft"))
    has_fuse = lf_m > 0.0 and df_m > 0.0
    s_fuse_wet_ft2 = (2.6 * lf_ft * df_ft * 1.15) if has_fuse else 0.0
    w_fuel_lb = max(float(convert(fuel_kg, "kg", "lbm")), 0.01 * w_dg_lb)
    rho = isa_atmosphere(altitude_m)["rho_kg_m3"]
    q_psf = float(convert(0.5 * rho * v_cruise * v_cruise, "Pa", "lbf/ft**2"))
    cos_sw = max(cos(radians(sweep_deg)), 0.35)

    if ac_class == "glider":
        span_m = sqrt(ar * sref_m2)
        wing_kg = 0.021 * ((span_m * sqrt(n_ult * mtow_kg)) ** 1.27) * composite_factor
        fuse_kg = (2.40 * lf_m * df_m * ((n_ult * mtow_kg) ** 0.22) * composite_factor) if has_fuse else 0.0
        htail_kg = (4.5 * s_ht_m2 * composite_factor) if s_ht_m2 > 0.0 else 0.0
        vtail_kg = (5.5 * s_vt_m2 * composite_factor) if s_vt_m2 > 0.0 else 0.0
        lg_kg = 0.030 * mtow_kg
        sys_kg = 0.065 * mtow_kg
        prop_kg = float(params["propulsion_mass_kg"]) if params.get("propulsion_mass_kg") is not None else 0.0
    elif wingless:
        if is_multirotor:
            # Electric multi-rotor UAV (carbon arms/hub, rotors, brushless motors+ESCs, skids, avionics)
            d_ref = sqrt(4.0 * mtow_kg * G / (pi * 120.0 * n_rotors))
            rotor_d = rotor_d_explicit if rotor_d_explicit is not None else d_ref
            wing_kg = 0.075 * mtow_kg * ((rotor_d / max(0.15, d_ref)) ** 0.20) * composite_factor
            fuse_kg = 0.110 * mtow_kg * composite_factor
            htail_kg = 0.0
            vtail_kg = 0.0
            lg_kg = 0.030 * mtow_kg
            sys_kg = 0.055 * mtow_kg
            if params.get("propulsion_mass_kg") is not None:
                prop_kg = float(params["propulsion_mass_kg"])
            else:
                prop_kg = 0.125 * mtow_kg
        else:
            d_ref = sqrt(4.0 * mtow_kg * G / (pi * 150.0))
            rotor_d = rotor_d_explicit if rotor_d_explicit is not None else d_ref
            wing_kg = 0.135 * mtow_kg * ((rotor_d / max(1.0, d_ref)) ** 0.25) * ((n_ult / 5.25) ** 0.20) * composite_factor
            fuse_kg = 0.145 * mtow_kg * composite_factor
            htail_kg = (0.012 * mtow_kg * composite_factor) if s_ht_m2 > 0.0 else 0.0
            vtail_kg = (0.015 * mtow_kg * composite_factor) if s_vt_m2 > 0.0 else 0.0
            lg_kg = 0.035 * mtow_kg
            sys_kg = 0.075 * mtow_kg
            if params.get("propulsion_mass_kg") is not None:
                prop_kg = float(params["propulsion_mass_kg"])
            elif params.get("engine_dry_mass_kg") is not None:
                prop_kg = 1.65 * float(params["engine_dry_mass_kg"])
            else:
                prop_kg = 0.205 * mtow_kg
    elif ac_class == "supersonic":
        atm = isa_atmosphere(altitude_m)
        mach_design = max(1.2, v_cruise / max(atm["a_m_s"], 100.0))
        l_t_ft = max(1.0, 0.42 * lf_ft) if has_fuse else max(1.0, 0.45 * sqrt(s_w_ft2 / ar))
        ar_ht = float(params.get("htail_aspect_ratio") or 3.2)
        b_ht_ft = sqrt(ar_ht * s_ht_ft2) if s_ht_ft2 > 0.0 else 1.0
        fw_bh = (0.60 * df_ft) / max(b_ht_ft, 1.0)
        ht_hv = float(params.get("ht_hv_ratio", 0.0))
        w_wing_lb = (
            0.0103 * ((w_dg_lb * n_ult) ** 0.50) * (s_w_ft2 ** 0.622) * (ar ** 0.785)
            * (tc ** -0.40) * ((1.0 + taper) ** 0.05) * (cos_sw ** -1.0) * ((0.12 * s_w_ft2) ** 0.04)
        )
        w_ht_lb = (
            3.316 * ((1.0 + fw_bh) ** -2.0) * (((w_dg_lb * n_ult) / 1000.0) ** 0.260) * (s_ht_ft2 ** 0.806)
            if s_ht_ft2 > 0.0
            else 0.0
        )
        w_vt_lb = (
            0.452 * ((1.0 + ht_hv) ** 0.50) * ((w_dg_lb * n_ult) ** 0.488) * (s_vt_ft2 ** 0.718)
            * (mach_design ** 0.341) * (l_t_ft ** -1.0) * (1.25 ** 0.348)
            * (1.5 ** 0.223) * (1.35 ** 0.25) * (cos_sw ** -0.323)
            if s_vt_ft2 > 0.0
            else 0.0
        )
        w_fuse_lb = (
            0.499 * (w_dg_lb ** 0.35) * (n_ult ** 0.25) * (lf_ft ** 0.50) * (df_ft ** 0.849) * (df_ft ** 0.685)
            if has_fuse
            else 0.0
        )
        wing_kg = float(convert(w_wing_lb, "lbm", "kg")) * composite_factor
        htail_kg = float(convert(w_ht_lb, "lbm", "kg")) * composite_factor
        vtail_kg = float(convert(w_vt_lb, "lbm", "kg")) * composite_factor
        fuse_kg = float(convert(w_fuse_lb, "lbm", "kg")) * composite_factor
        lg_kg = 0.038 * mtow_kg
        sys_kg = 0.105 * mtow_kg
        if params.get("propulsion_mass_kg") is not None:
            prop_kg = float(params["propulsion_mass_kg"])
        elif params.get("engine_dry_mass_kg") is not None:
            prop_kg = 1.35 * float(params["engine_dry_mass_kg"])
        else:
            prop_kg = 0.135 * mtow_kg
    else:
        if ac_class == "transport":
            l_t_ft = max(1.0, 0.45 * lf_ft) if has_fuse else max(1.0, 0.45 * sqrt(s_w_ft2 / ar))
            k_y_ft = 0.30 * l_t_ft
            k_z_ft = l_t_ft
            ar_ht = float(params.get("htail_aspect_ratio") or 4.2)
            ar_vt = float(params.get("vtail_aspect_ratio") or 1.8)
            tc_vt = float(params.get("vtail_t_c_ratio") or min(max(tc, 0.08), 0.12))
            b_ht_ft = sqrt(ar_ht * s_ht_ft2) if s_ht_ft2 > 0.0 else 1.0
            fw_bh = (0.50 * df_ft) / max(b_ht_ft, 1.0)
            ht_hv = float(params.get("ht_hv_ratio", 0.0))
            w_wing_lb = (
                0.0051 * (w_dg_lb * n_ult) ** 0.557 * s_w_ft2 ** 0.649 * ar ** 0.5
                * tc ** -0.4 * (1.0 + taper) ** 0.1 * cos_sw ** -1.0 * (0.15 * s_w_ft2) ** 0.1
            )
            w_ht_lb = (
                0.0379 * ((1.0 + fw_bh) ** -0.25) * (w_dg_lb ** 0.639) * (n_ult ** 0.10)
                * (s_ht_ft2 ** 0.75) * (l_t_ft ** -1.0) * (k_y_ft ** 0.704)
                * (cos_sw ** -1.0) * (ar_ht ** 0.166) * (1.25 ** 0.10)
                if s_ht_ft2 > 0.0
                else 0.0
            )
            w_vt_lb = (
                0.0026 * ((1.0 + ht_hv) ** 0.225) * (w_dg_lb ** 0.556) * (n_ult ** 0.536)
                * (l_t_ft ** -0.50) * (s_vt_ft2 ** 0.50) * (k_z_ft ** 0.875)
                * (cos_sw ** -1.0) * (ar_vt ** 0.35) * (tc_vt ** -0.50)
                if s_vt_ft2 > 0.0
                else 0.0
            )
            w_fuse_lb = (
                0.3280 * 1.06 * (w_dg_lb * n_ult) ** 0.5 * (lf_ft ** 0.25) * (s_fuse_wet_ft2 ** 0.302) * ((lf_ft / max(df_ft, 0.5)) ** 0.1)
                if has_fuse
                else 0.0
            )
            w_lg_lb = 0.043 * w_dg_lb
            w_sys_lb = 0.105 * w_dg_lb
        elif ac_class == "uav":
            w_wing_lb = 0.028 * (s_w_ft2 ** 0.758) * (ar / (cos_sw ** 2)) ** 0.55 * (q_psf ** 0.006) * (taper ** 0.04) * ((100.0 * tc / cos_sw) ** -0.3) * ((n_ult * w_dg_lb) ** 0.49)
            w_ht_lb = (0.014 * (n_ult * w_dg_lb) ** 0.414 * (q_psf ** 0.168) * (s_ht_ft2 ** 0.896)) if s_ht_ft2 > 0.0 else 0.0
            w_vt_lb = (0.065 * (n_ult * w_dg_lb) ** 0.376 * (q_psf ** 0.122) * (s_vt_ft2 ** 0.873)) if s_vt_ft2 > 0.0 else 0.0
            w_fuse_lb = (0.045 * (s_fuse_wet_ft2 ** 1.05) * (n_ult * w_dg_lb) ** 0.23) if has_fuse else 0.0
            default_lg_frac = 0.015 if (topology == "tailsitter_wing" or vtol_mode in {"tailsitter_ducted", "tailsitter_prop"}) else 0.025
            w_lg_lb = float(params.get("landing_gear_fraction", default_lg_frac)) * w_dg_lb
            w_sys_lb = 0.075 * w_dg_lb
        else:
            w_wing_lb = 0.036 * (s_w_ft2 ** 0.758) * (w_fuel_lb ** 0.0035) * (ar / (cos_sw ** 2)) ** 0.6 * (q_psf ** 0.006) * (taper ** 0.04) * ((100.0 * tc / cos_sw) ** -0.3) * ((n_ult * w_dg_lb) ** 0.49)
            w_ht_lb = (0.016 * (n_ult * w_dg_lb) ** 0.414 * (q_psf ** 0.168) * (s_ht_ft2 ** 0.896) * ((100.0 * tc) ** -0.12)) if s_ht_ft2 > 0.0 else 0.0
            w_vt_lb = (0.073 * (n_ult * w_dg_lb) ** 0.376 * (q_psf ** 0.122) * (s_vt_ft2 ** 0.873) * ((100.0 * tc) ** -0.49)) if s_vt_ft2 > 0.0 else 0.0
            w_fuse_lb = (
                0.052 * (s_fuse_wet_ft2 ** 1.086) * (n_ult * w_dg_lb) ** 0.177 * ((0.45 * lf_ft) ** -0.051) * ((lf_ft / max(df_ft, 0.5)) ** -0.072) * (q_psf ** 0.241)
                if has_fuse
                else 0.0
            )
            w_lg_lb = (0.042 if ac_class == "evtol" else 0.057) * w_dg_lb
            w_sys_lb = (0.11 if ac_class in {"evtol", "hybrid"} else 0.095) * w_dg_lb

        wing_kg = float(convert(w_wing_lb, "lbm", "kg")) * composite_factor
        htail_kg = float(convert(w_ht_lb, "lbm", "kg")) * composite_factor
        vtail_kg = float(convert(w_vt_lb, "lbm", "kg")) * composite_factor
        fuse_kg = float(convert(w_fuse_lb, "lbm", "kg")) * composite_factor
        lg_kg = float(convert(w_lg_lb, "lbm", "kg"))
        sys_kg = float(convert(w_sys_lb, "lbm", "kg"))

        if params.get("propulsion_mass_kg") is not None:
            prop_kg = float(params["propulsion_mass_kg"])
        elif params.get("engine_dry_mass_kg") is not None:
            prop_kg = 1.35 * float(params["engine_dry_mass_kg"])
        elif prop_arch == "ducted_fan":
            prop_kg = 0.14 * mtow_kg
        elif ac_class == "evtol":
            prop_kg = 0.11 * mtow_kg
        elif ac_class == "hybrid":
            prop_kg = 0.155 * mtow_kg
        else:
            prop_kg = 0.12 * mtow_kg

    raw_overrides = params.get("component_overrides_kg")
    applied_overrides: dict[str, float] = {}
    if raw_overrides is not None:
        if not isinstance(raw_overrides, dict):
            raise ValueError("component_overrides_kg must be a dictionary of component masses")
        comp_values = {
            "wing": wing_kg,
            "fuselage": fuse_kg,
            "htail": htail_kg,
            "vtail": vtail_kg,
            "landing_gear": lg_kg,
            "propulsion": prop_kg,
            "systems_avionics": sys_kg,
        }
        for key, raw_val in raw_overrides.items():
            if raw_val is None:
                continue
            if key not in comp_values:
                raise ValueError(f"Unknown Class II component override key: {key!r}")
            if isinstance(raw_val, bool):
                raise ValueError(f"component_overrides_kg[{key!r}] must be a number, not boolean")
            val = float(raw_val)
            if not isfinite(val) or val < 0.0 or val > 1e6:
                raise ValueError(f"component_overrides_kg[{key!r}] must be finite and in [0, 1e6]")
            comp_values[key] = val
            applied_overrides[key] = round(val, 4)
        wing_kg = comp_values["wing"]
        fuse_kg = comp_values["fuselage"]
        htail_kg = comp_values["htail"]
        vtail_kg = comp_values["vtail"]
        lg_kg = comp_values["landing_gear"]
        prop_kg = comp_values["propulsion"]
        sys_kg = comp_values["systems_avionics"]

    empty_kg = wing_kg + htail_kg + vtail_kg + fuse_kg + lg_kg + prop_kg + sys_kg
    energy_kg = fuel_kg + batt_kg
    total_est = empty_kg + energy_kg + payload_kg
    residual = mtow_kg - total_est
    if residual < 0.0 or empty_kg >= mtow_kg:
        domain_warnings.append(
            f"Estimated total mass ({total_est:.1f} kg) exceeds target MTOW ({mtow_kg:.1f} kg) by {-residual:.1f} kg; V-n speeds still reference target MTOW."
        )

    primary_lift_comp = "MainRotor" if wingless else "MainWing"
    vspkit_mass_plan = [
        {"component": primary_lift_comp, "mass_kg": round(wing_kg, 4), "note": "Pass to vspkit.set_mass_props(id, mass_kg=...)"},
        {"component": "Fuselage", "mass_kg": round(fuse_kg + lg_kg + sys_kg, 4), "note": "Fuselage + landing gear + avionics/systems"},
        {"component": "HTail", "mass_kg": round(htail_kg, 4), "note": "Horizontal stabilizer"},
        {"component": "VTail", "mass_kg": round(vtail_kg, 4), "note": "Vertical stabilizer / tail rotor group"},
        {"component": "Propulsion", "mass_kg": round(prop_kg, 4), "note": "Engine/motor/propeller/transmission group"},
    ]
    return {
        "aircraft_class": ac_class,
        "taxonomy": taxonomy,
        "mtow_target_kg": round(mtow_kg, 4),
        "n_limit": n_limit, "n_ultimate": round(n_ult, 3),
        "composite_factor": composite_factor,
        "breakdown_kg": {
            "wing": round(wing_kg, 4), "fuselage": round(fuse_kg, 4),
            "htail": round(htail_kg, 4), "vtail": round(vtail_kg, 4),
            "landing_gear": round(lg_kg, 4), "propulsion": round(prop_kg, 4),
            "systems_avionics": round(sys_kg, 4),
            "empty_total": round(empty_kg, 4),
            "fuel": round(fuel_kg, 4), "battery": round(batt_kg, 4),
            "payload": round(payload_kg, 4),
            "estimated_mtow": round(total_est, 4),
            "mtow_residual_kg": round(residual, 4),
        },
        "overridden_components": sorted(applied_overrides.keys()),
        "component_overrides_kg": applied_overrides,
        "empty_weight_fraction": round(empty_kg / mtow_kg, 5),
        "vspkit_mass_plan": vspkit_mass_plan,
        "domain_warnings": domain_warnings,
        "fidelity": fidelity_card("class2_weights"),
    }
