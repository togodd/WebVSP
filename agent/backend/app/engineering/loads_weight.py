"""Class II component weight estimation, Payload-Fuel CG Potato envelope, and FAR-23/25 V-n diagram."""
from __future__ import annotations

from math import cos, isfinite, pi, radians, sqrt
from typing import Any

import aerosandbox as asb
import numpy as np

from .builtin_priors import CONCEPTUAL_METHOD_CARDS, method_cards
from .fidelity import fidelity_card
from .sizing import G

_LB_PER_KG = 2.20462262185
_FT_PER_M = 3.28083989501
_FT2_PER_M2 = _FT_PER_M ** 2
_KT_PER_MS = 1.94384449244
_CLASS2_CLASSES = {"ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid"}


def class2_component_weights(params: dict[str, Any]) -> dict[str, Any]:
    """Conceptual Class II component weight buildup (Raymer/Roskam/Torenbeek/Thomas/Prouty)."""
    ac_class = str(params.get("aircraft_class") or "ga").lower()
    if ac_class not in _CLASS2_CLASSES:
        raise ValueError(f"aircraft_class must be one of {sorted(_CLASS2_CLASSES)}")

    mtow_kg = float(params["mtow_kg"])
    default_n_lim = {
        "ga": 3.8, "transport": 2.5, "uav": 3.5, "evtol": 3.5,
        "glider": 5.3, "helicopter": 3.5, "supersonic": 7.33, "hybrid": 3.8,
    }[ac_class]
    n_limit = float(params["n_limit"]) if params.get("n_limit") is not None else default_n_lim
    n_ult = 1.5 * n_limit
    sref_m2 = float(params["sref_m2"])
    ar = float(params["aspect_ratio"])
    taper = float(params.get("taper_ratio", 0.5))
    tc = float(params.get("t_c_ratio", 0.12))
    sweep_deg = float(params.get("sweep_c4_deg", 0.0))
    lf_m = float(params["fuselage_length_m"])
    df_m = float(params["fuselage_diameter_m"])
    v_cruise = float(params.get("v_cruise_m_s") or params["cruise_speed_m_s"])
    altitude_m = float(params.get("altitude_m", 0.0))
    fuel_kg = float(params.get("fuel_mass_kg", 0.0))
    batt_kg = float(params.get("battery_mass_kg", 0.0))
    payload_kg = float(params.get("payload_mass_kg", 0.0))
    s_ht_m2 = float(params.get("htail_area_m2") or 0.20 * sref_m2)
    s_vt_m2 = float(params.get("vtail_area_m2") or 0.10 * sref_m2)
    composite_factor = float(params.get("composite_factor", 0.85 if ac_class in {"uav", "evtol"} else 1.0))

    if any(not isfinite(v) or v <= 0 for v in (mtow_kg, n_ult, sref_m2, ar, tc, lf_m, df_m, v_cruise)):
        raise ValueError("Class II weight inputs (MTOW, n_limit, Sref, AR, t/c, Lf, Df, Vcruise) must be positive")

    # Applicability domain check against traceable literature card
    domain_warnings: list[str] = []
    app = CONCEPTUAL_METHOD_CARDS["prior.raymer.class2.weights"]["applicability"][ac_class]
    if not (app["mtow_kg"][0] <= mtow_kg <= app["mtow_kg"][1]):
        domain_warnings.append(
            f"MTOW={mtow_kg:.2f} kg is outside {ac_class} Class II applicability [{app['mtow_kg'][0]}, {app['mtow_kg'][1]}] kg; "
            "treat regression weights as rough conceptual guidance only."
        )
    if not (app["nz_ult"][0] <= n_ult <= app["nz_ult"][1]):
        domain_warnings.append(
            f"Ultimate load factor n_ult={n_ult:.2f} is outside {ac_class} Class II range {app['nz_ult']}."
        )

    w_dg_lb = mtow_kg * _LB_PER_KG
    s_w_ft2 = sref_m2 * _FT2_PER_M2
    s_ht_ft2 = s_ht_m2 * _FT2_PER_M2
    s_vt_ft2 = s_vt_m2 * _FT2_PER_M2
    lf_ft = lf_m * _FT_PER_M
    df_ft = df_m * _FT_PER_M
    s_fuse_wet_ft2 = 2.6 * lf_ft * df_ft * 1.15
    w_fuel_lb = max(fuel_kg * _LB_PER_KG, 0.01 * w_dg_lb)
    rho = float(asb.Atmosphere(altitude=altitude_m, method="isa").density())
    q_psf = 0.5 * rho * v_cruise * v_cruise * 0.020885434
    cos_sw = max(cos(radians(sweep_deg)), 0.35)

    if ac_class == "glider":
        # Thomas "Fundamentals of Sailplane Design" Ch. 7 composite FRP sailplane regressions (SI)
        span_m = sqrt(ar * sref_m2)
        wing_kg = 0.021 * ((span_m * sqrt(n_ult * mtow_kg)) ** 1.27) * composite_factor
        fuse_kg = 2.40 * lf_m * df_m * ((n_ult * mtow_kg) ** 0.22) * composite_factor
        htail_kg = 4.5 * s_ht_m2 * composite_factor
        vtail_kg = 5.5 * s_vt_m2 * composite_factor
        lg_kg = 0.030 * mtow_kg
        sys_kg = 0.065 * mtow_kg
        prop_kg = float(params["propulsion_mass_kg"]) if params.get("propulsion_mass_kg") is not None else 0.0
    elif ac_class == "helicopter":
        # Prouty Ch. 9 / Raymer rotorcraft conceptual component fractions scaled by disk diameter & load factor
        rotor_d = float(params.get("rotor_diameter_m") or sqrt(4.0 * mtow_kg * G / (pi * 150.0)))
        d_ref = sqrt(4.0 * mtow_kg * G / (pi * 150.0))
        wing_kg = 0.135 * mtow_kg * ((rotor_d / max(1.0, d_ref)) ** 0.25) * ((n_ult / 5.25) ** 0.20) * composite_factor
        fuse_kg = 0.145 * mtow_kg * composite_factor
        htail_kg = 0.012 * mtow_kg * composite_factor
        vtail_kg = 0.015 * mtow_kg * composite_factor
        lg_kg = 0.035 * mtow_kg
        sys_kg = 0.075 * mtow_kg
        if params.get("propulsion_mass_kg") is not None:
            prop_kg = float(params["propulsion_mass_kg"])
        elif params.get("engine_dry_mass_kg") is not None:
            prop_kg = 1.65 * float(params["engine_dry_mass_kg"])  # engine + main transmission/gearbox
        else:
            prop_kg = 0.205 * mtow_kg
    elif ac_class == "supersonic":
        # Raymer Eq. 15.1–15.15 Fighter / Supersonic structural group
        w_wing_lb = 0.0103 * ((w_dg_lb * n_ult) ** 0.50) * (s_w_ft2 ** 0.622) * (ar ** 0.785) * (tc ** -0.40) * ((1.0 + taper) ** 0.05) * (cos_sw ** -1.0) * ((0.12 * s_w_ft2) ** 0.04)
        w_ht_lb = 0.0034 * ((w_dg_lb * n_ult) ** 0.413) * (s_ht_ft2 ** 0.896)
        w_vt_lb = 0.019 * ((w_dg_lb * n_ult) ** 0.363) * (s_vt_ft2 ** 0.873) * (cos_sw ** -0.5)
        w_fuse_lb = 0.499 * (w_dg_lb ** 0.35) * (n_ult ** 0.25) * (lf_ft ** 0.5) * (df_ft ** 0.849) * ((lf_ft / max(df_ft, 1.0)) ** 0.1)
        wing_kg = (w_wing_lb / _LB_PER_KG) * composite_factor
        htail_kg = (w_ht_lb / _LB_PER_KG) * composite_factor
        vtail_kg = (w_vt_lb / _LB_PER_KG) * composite_factor
        fuse_kg = (w_fuse_lb / _LB_PER_KG) * composite_factor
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
            # Raymer Eq. 15.25–15.33 (Cargo/Transport)
            w_wing_lb = 0.0051 * (w_dg_lb * n_ult) ** 0.557 * s_w_ft2 ** 0.649 * ar ** 0.5 * tc ** -0.4 * (1.0 + taper) ** 0.1 * cos_sw ** -1.0 * (0.15 * s_w_ft2) ** 0.1
            w_ht_lb = 0.0379 * (w_dg_lb ** 0.639) * (n_ult ** 0.1) * (s_ht_ft2 ** 0.75) * ((0.45 * lf_ft) ** -0.296)
            w_vt_lb = 0.0026 * (w_dg_lb ** 0.556) * (n_ult ** 0.536) * (s_vt_ft2 ** 0.5) * (cos_sw ** -1.0)
            w_fuse_lb = 0.3280 * 1.06 * (w_dg_lb * n_ult) ** 0.5 * (lf_ft ** 0.25) * (s_fuse_wet_ft2 ** 0.302) * ((lf_ft / max(df_ft, 0.5)) ** 0.1)
            w_lg_lb = 0.043 * w_dg_lb
            w_sys_lb = 0.105 * w_dg_lb
        elif ac_class == "uav":
            # Composite UAV scaled structure (Torenbeek / Gundlach composite scaling)
            w_wing_lb = 0.028 * (s_w_ft2 ** 0.758) * (ar / (cos_sw ** 2)) ** 0.55 * (q_psf ** 0.006) * (taper ** 0.04) * ((100.0 * tc / cos_sw) ** -0.3) * ((n_ult * w_dg_lb) ** 0.49)
            w_ht_lb = 0.014 * (n_ult * w_dg_lb) ** 0.414 * (q_psf ** 0.168) * (s_ht_ft2 ** 0.896)
            w_vt_lb = 0.065 * (n_ult * w_dg_lb) ** 0.376 * (q_psf ** 0.122) * (s_vt_ft2 ** 0.873)
            w_fuse_lb = 0.045 * (s_fuse_wet_ft2 ** 1.05) * (n_ult * w_dg_lb) ** 0.23
            w_lg_lb = float(params.get("landing_gear_fraction", 0.025)) * w_dg_lb
            w_sys_lb = 0.075 * w_dg_lb
        else:
            # GA, eVTOL & Hybrid fixed-wing airframe (Raymer Eq. 15.46–15.53)
            w_wing_lb = 0.036 * (s_w_ft2 ** 0.758) * (w_fuel_lb ** 0.0035) * (ar / (cos_sw ** 2)) ** 0.6 * (q_psf ** 0.006) * (taper ** 0.04) * ((100.0 * tc / cos_sw) ** -0.3) * ((n_ult * w_dg_lb) ** 0.49)
            w_ht_lb = 0.016 * (n_ult * w_dg_lb) ** 0.414 * (q_psf ** 0.168) * (s_ht_ft2 ** 0.896) * ((100.0 * tc) ** -0.12)
            w_vt_lb = 0.073 * (n_ult * w_dg_lb) ** 0.376 * (q_psf ** 0.122) * (s_vt_ft2 ** 0.873) * ((100.0 * tc) ** -0.49)
            w_fuse_lb = 0.052 * (s_fuse_wet_ft2 ** 1.086) * (n_ult * w_dg_lb) ** 0.177 * ((0.45 * lf_ft) ** -0.051) * ((lf_ft / max(df_ft, 0.5)) ** -0.072) * (q_psf ** 0.241)
            w_lg_lb = (0.042 if ac_class == "evtol" else 0.057) * w_dg_lb
            w_sys_lb = (0.11 if ac_class in {"evtol", "hybrid"} else 0.095) * w_dg_lb

        wing_kg = (w_wing_lb / _LB_PER_KG) * composite_factor
        htail_kg = (w_ht_lb / _LB_PER_KG) * composite_factor
        vtail_kg = (w_vt_lb / _LB_PER_KG) * composite_factor
        fuse_kg = (w_fuse_lb / _LB_PER_KG) * composite_factor
        lg_kg = w_lg_lb / _LB_PER_KG
        sys_kg = w_sys_lb / _LB_PER_KG

        if params.get("propulsion_mass_kg") is not None:
            prop_kg = float(params["propulsion_mass_kg"])
        elif params.get("engine_dry_mass_kg") is not None:
            prop_kg = 1.35 * float(params["engine_dry_mass_kg"])
        elif ac_class == "evtol":
            prop_kg = 0.11 * mtow_kg
        elif ac_class == "hybrid":
            prop_kg = 0.155 * mtow_kg  # ICE/turbine + electric motor/inverter + thermal bus
        else:
            prop_kg = 0.12 * mtow_kg

    empty_kg = wing_kg + htail_kg + vtail_kg + fuse_kg + lg_kg + prop_kg + sys_kg
    energy_kg = fuel_kg + batt_kg
    total_est = empty_kg + energy_kg + payload_kg
    residual = mtow_kg - total_est

    primary_lift_comp = "MainRotor" if ac_class == "helicopter" else "MainWing"
    vspkit_mass_plan = [
        {"component": primary_lift_comp, "mass_kg": round(wing_kg, 4), "note": "Pass to vspkit.set_mass_props(id, mass_kg=...)"},
        {"component": "Fuselage", "mass_kg": round(fuse_kg + lg_kg + sys_kg, 4), "note": "Fuselage + landing gear + avionics/systems"},
        {"component": "HTail", "mass_kg": round(htail_kg, 4), "note": "Horizontal stabilizer"},
        {"component": "VTail", "mass_kg": round(vtail_kg, 4), "note": "Vertical stabilizer / tail rotor group"},
        {"component": "Propulsion", "mass_kg": round(prop_kg, 4), "note": "Engine/motor/propeller/transmission group"},
    ]
    return {
        "aircraft_class": ac_class,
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
        "empty_weight_fraction": round(empty_kg / mtow_kg, 5),
        "vspkit_mass_plan": vspkit_mass_plan,
        "domain_warnings": domain_warnings,
        "fidelity": fidelity_card("class2_weights"),
    }


def cg_potato_envelope(buildup: dict[str, Any] | None, wb: dict[str, Any] | None, extra_stations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build Payload-Fuel CG travel (Potato) trajectory from MassProp, load_cases, and optional stations."""
    points: list[dict[str, Any]] = []
    if isinstance(wb, dict) and isinstance(wb.get("cases"), list):
        for row in wb["cases"]:
            if isinstance(row.get("mass_kg"), (int, float)) and isinstance(row.get("cg_m"), list):
                points.append({
                    "name": row["name"], "mass_kg": round(float(row["mass_kg"]), 4),
                    "xcg_m": round(float(row["cg_m"][0]), 5),
                    "static_margin": round(float(row["static_margin"]), 5) if isinstance(row.get("static_margin"), (int, float)) else None,
                })
    # Optional synthetic loading stations (e.g. fuel tank & payload bay) on top of empty mass
    mass_base = (buildup or {}).get("mass") if isinstance(buildup, dict) else None
    if not points and isinstance(mass_base, dict) and mass_base.get("mass_kg"):
        m0 = float(mass_base["mass_kg"])
        x0 = float(mass_base["cg"][0])
        points.append({"name": "empty", "mass_kg": round(m0, 4), "xcg_m": round(x0, 5), "static_margin": None})
    if extra_stations and isinstance(mass_base, dict) and mass_base.get("mass_kg"):
        m0 = float(mass_base["mass_kg"])
        x0 = float(mass_base["cg"][0])
        m_acc, mx_acc = m0, m0 * x0
        for st in extra_stations:
            dm = float(st["mass_kg"])
            dx = float(st["xcg_m"])
            m_acc += dm
            mx_acc += dm * dx
            points.append({"name": f"+{st['name']}", "mass_kg": round(m_acc, 4), "xcg_m": round(mx_acc / m_acc, 5), "static_margin": None})

    if not points:
        return {"status": "unverified", "reason": "Requires MassProp baseline and load cases", "points": []}
    xs = [p["xcg_m"] for p in points]
    xnp = (wb or {}).get("neutral_point_m") if isinstance(wb, dict) else None
    cref = ((buildup or {}).get("reference") or {}).get("cref") if isinstance(buildup, dict) else None
    if isinstance(xnp, (int, float)) and isinstance(cref, (int, float)) and cref > 0:
        for p in points:
            if p["static_margin"] is None:
                p["static_margin"] = round((float(xnp) - p["xcg_m"]) / float(cref), 5)
    return {
        "status": "pass",
        "forward_cg_m": min(xs), "aft_cg_m": max(xs),
        "cg_travel_m": round(max(xs) - min(xs), 5),
        "neutral_point_m": round(float(xnp), 5) if isinstance(xnp, (int, float)) else None,
        "points": points,
    }


def vn_envelope(params: dict[str, Any], buildup: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute FAR-23/25 maneuver & Pratt gust V-n diagram + Step 4 VSPAERO_Load root bending moment."""
    mtow_kg = float(params["mtow_kg"])
    sref_m2 = float(params["sref_m2"])
    cref_m = float(params.get("cref_m") or ((buildup or {}).get("reference") or {}).get("cref") or sqrt(sref_m2 / 8.0))
    bref_m = float(params.get("bref_m") or ((buildup or {}).get("reference") or {}).get("bref") or (sref_m2 / max(cref_m, 1e-3)))
    altitude_m = float(params.get("altitude_m", 0.0))
    cl_max = float(params.get("cl_max", 1.5))
    cl_min = float(params.get("cl_min", -0.8))
    cl_alpha = float(params.get("cl_alpha_per_rad", 5.0))
    v_c = float(params["v_cruise_m_s"])
    v_d = float(params.get("v_dive_m_s") or 1.25 * v_c)
    reg = str(params.get("category") or "normal").lower()

    w_lb = mtow_kg * _LB_PER_KG
    if params.get("n_max") is not None:
        n_max = float(params["n_max"])
    elif reg == "transport":
        n_max = min(3.8, max(2.5, 2.1 + 24000.0 / (w_lb + 10000.0)))
    elif reg == "utility":
        n_max = 4.4
    elif reg == "aerobatic":
        n_max = 6.0
    else:
        n_max = min(3.8, max(2.5, 2.1 + 24000.0 / (w_lb + 10000.0)))
    n_min = float(params["n_min"]) if params.get("n_min") is not None else (-0.4 * n_max if reg != "aerobatic" else -3.0)

    rho0 = 1.225
    rho = float(asb.Atmosphere(altitude=altitude_m, method="isa").density())
    ws = (mtow_kg * G) / sref_m2
    v_s1 = sqrt(2.0 * ws / (rho * cl_max))
    v_s_neg = sqrt(2.0 * ws / (rho * abs(cl_min)))
    v_a = v_s1 * sqrt(n_max)
    v_g_neg = v_s_neg * sqrt(abs(n_min))
    v_c = max(v_c, v_a * 1.05)
    v_d = max(v_d, v_c * 1.15)

    # Pratt & Walker discrete gust alleviation factor (FAR 23.341 / 25.341)
    mu_g = (2.0 * ws) / (rho * cref_m * abs(cl_alpha) * G)
    k_g = (0.88 * mu_g) / (5.3 + mu_g)
    u_de_vc = float(params.get("gust_vc_m_s", 15.24))  # 50 ft/s EAS
    u_de_vd = float(params.get("gust_vd_m_s", 7.62))   # 25 ft/s EAS
    dn_vc = (rho0 * k_g * u_de_vc * v_c * sqrt(rho / rho0) * abs(cl_alpha)) / (2.0 * ws)
    dn_vd = (rho0 * k_g * u_de_vd * v_d * sqrt(rho / rho0) * abs(cl_alpha)) / (2.0 * ws)
    n_gust_vc_pos, n_gust_vc_neg = 1.0 + dn_vc, 1.0 - dn_vc
    n_gust_vd_pos, n_gust_vd_neg = 1.0 + dn_vd, 1.0 - dn_vd
    n_design_pos = max(n_max, n_gust_vc_pos, n_gust_vd_pos)
    n_design_neg = min(n_min, n_gust_vc_neg, n_gust_vd_neg)

    # Sample positive & negative maneuver curves for clean pure-SVG plotting
    v_pos_stall = np.linspace(0.0, v_a, 14)
    pos_curve = [{"v_m_s": round(float(v), 3), "n": round(min(n_max, 0.5 * rho * v * v * cl_max / ws), 4)} for v in v_pos_stall]
    pos_curve.extend([{"v_m_s": round(v_c, 3), "n": round(n_max, 4)}, {"v_m_s": round(v_d, 3), "n": round(n_max, 4)}])

    v_neg_stall = np.linspace(0.0, v_g_neg, 10)
    neg_curve = [{"v_m_s": round(float(v), 3), "n": round(max(n_min, -0.5 * rho * v * v * abs(cl_min) / ws), 4)} for v in v_neg_stall]
    neg_curve.extend([
        {"v_m_s": round(v_c, 3), "n": round(n_min, 4)},
        {"v_m_s": round(v_d, 3), "n": 0.0 if reg in {"normal", "transport"} else round(n_min, 4)},
    ])

    gust_pos = [
        {"v_m_s": 0.0, "n": 1.0},
        {"v_m_s": round(v_c, 3), "n": round(n_gust_vc_pos, 4)},
        {"v_m_s": round(v_d, 3), "n": round(n_gust_vd_pos, 4)},
    ]
    gust_neg = [
        {"v_m_s": 0.0, "n": 1.0},
        {"v_m_s": round(v_c, 3), "n": round(n_gust_vc_neg, 4)},
        {"v_m_s": round(v_d, 3), "n": round(n_gust_vd_neg, 4)},
    ]

    # Wing root bending moment from Step 4 VSPAERO_Load (if present in buildup)
    rbm_check: dict[str, Any] = {"source": "unverified", "note": "Run vspaero_sweep buildup to couple native VSPAERO_Load root bending moment."}
    spanwise = (buildup or {}).get("spanwise") if isinstance(buildup, dict) else None
    cl_ref = (buildup or {}).get("lift") if isinstance(buildup, dict) else None
    if isinstance(spanwise, list) and spanwise and isinstance(cl_ref, (int, float)) and abs(cl_ref) > 1e-4:
        main_surf = max(
            (s for s in spanwise if isinstance(s, dict) and isinstance(s.get("root_bending_moment_coeff"), (int, float))),
            key=lambda s: float(s["root_bending_moment_coeff"]),
            default=None,
        )
        if main_surf is not None:
            cmr = float(main_surf["root_bending_moment_coeff"])
            m_1g_nm = (mtow_kg * G / abs(float(cl_ref))) * bref_m * cmr
            rbm_check = {
                "source": "native:VSPAERO_Load",
                "vortex_sheet": main_surf.get("vortex_sheet"),
                "root_bending_moment_coeff": round(cmr, 6),
                "moment_1g_nm": round(m_1g_nm, 2),
                "moment_limit_nm": round(m_1g_nm * n_design_pos, 2),
                "moment_ultimate_nm": round(m_1g_nm * n_design_pos * 1.5, 2),
                "governing_load_factor": round(n_design_pos, 4),
            }

    return {
        "status": "pass",
        "category": reg,
        "speeds_m_s": {
            "V_S1": round(v_s1, 3), "V_S_neg": round(v_s_neg, 3),
            "V_A": round(v_a, 3), "V_C": round(v_c, 3), "V_D": round(v_d, 3),
        },
        "load_factors": {
            "n_max_maneuver": round(n_max, 4), "n_min_maneuver": round(n_min, 4),
            "n_gust_vc_pos": round(n_gust_vc_pos, 4), "n_gust_vc_neg": round(n_gust_vc_neg, 4),
            "n_gust_vd_pos": round(n_gust_vd_pos, 4), "n_gust_vd_neg": round(n_gust_vd_neg, 4),
            "n_design_pos": round(n_design_pos, 4), "n_design_neg": round(n_design_neg, 4),
            "n_ultimate_pos": round(1.5 * n_design_pos, 4),
        },
        "gust_model": {"mu_g": round(mu_g, 4), "K_g": round(k_g, 4), "U_de_vc_m_s": u_de_vc, "U_de_vd_m_s": u_de_vd},
        "maneuver_positive": pos_curve, "maneuver_negative": neg_curve,
        "gust_positive": gust_pos, "gust_negative": gust_neg,
        "wing_root_bending": rbm_check,
        "fidelity": fidelity_card("vn_envelope"),
    }


def analyze_loads_weight(request: dict[str, Any], buildup: dict[str, Any] | None = None, wb: dict[str, Any] | None = None) -> dict[str, Any]:
    """Combined Class II weight, CG Potato envelope, and FAR-23/25 V-n loads package."""
    w_res = class2_component_weights(request) if request.get("run_class2", True) else None
    cg_res = cg_potato_envelope(buildup, wb, request.get("loading_stations"))
    vn_res = vn_envelope(request, buildup)
    warnings = list((w_res or {}).get("domain_warnings") or [])
    return {
        "status": "pass",
        "method": "Raymer/Roskam Class II + FAR-23/25 V-n (Pratt gust) + Native VSPAERO_Load bending",
        "class2_weights": w_res,
        "cg_potato": cg_res,
        "vn_envelope": vn_res,
        "warnings": warnings,
        "priors": method_cards("prior.raymer.class2.weights", "prior.far23_25.vn_envelope"),
        "fidelity": fidelity_card("vn_envelope"),
    }
