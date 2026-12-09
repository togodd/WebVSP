"""Payload-Fuel CG Potato envelope, FAR-23/25 V-n diagram, and combined loads-weight package."""
from __future__ import annotations

from math import isfinite, pi, sqrt
from typing import Any

import numpy as np

from .atmosphere import RHO0, isa_atmosphere
from .builtin_priors import method_cards
from .class2_weights import _CLASS2_CLASSES as _CLASS2_CLASSES
from .class2_weights import class2_component_weights as class2_component_weights
from .fidelity import fidelity_card
from .sizing import G
from .taxonomy import resolve_vehicle_taxonomy
from .units import convert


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
    buildup_unit = str((buildup or {}).get("length_unit") or "m").strip().lower()
    l_to_m = float(convert(1.0, buildup_unit, "m")) if buildup_unit != "m" else 1.0
    mass_base = (buildup or {}).get("mass") if isinstance(buildup, dict) else None
    if not points and isinstance(mass_base, dict) and mass_base.get("mass_kg"):
        m0 = float(mass_base["mass_kg"])
        x0 = float(mass_base["cg"][0]) * l_to_m
        points.append({"name": "empty", "mass_kg": round(m0, 4), "xcg_m": round(x0, 5), "static_margin": None})
    if extra_stations and isinstance(mass_base, dict) and mass_base.get("mass_kg"):
        m0 = float(mass_base["mass_kg"])
        x0 = float(mass_base["cg"][0]) * l_to_m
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
    raw_cref = ((buildup or {}).get("reference") or {}).get("cref") if isinstance(buildup, dict) else None
    cref = (float(raw_cref) * l_to_m) if isinstance(raw_cref, (int, float)) else None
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
    """Compute FAR-23/25 / CS-22 / rotorcraft / fighter maneuver & Pratt gust V-n diagram + VSPAERO_Load RBM."""
    buildup_unit = str((buildup or {}).get("length_unit") or "m").strip().lower()
    l_to_m = float(convert(1.0, buildup_unit, "m")) if buildup_unit != "m" else 1.0
    mtow_kg = float(params["mtow_kg"])
    taxonomy = resolve_vehicle_taxonomy(params)
    ac_class = str(params.get("aircraft_class") or "ga").lower()
    is_wingless_cfg = ac_class == "helicopter" or taxonomy["is_wingless"]
    if params.get("sref_m2") is not None:
        sref_m2 = float(params["sref_m2"])
    elif is_wingless_cfg:
        n_rotors = max(1, int(params["n_rotors"])) if params.get("n_rotors") is not None else 1
        default_dl = 120.0 if (n_rotors >= 2 or taxonomy["vtol_mode"] == "multicopter") else 150.0
        if params.get("rotor_diameter_m") is not None:
            rotor_d = float(params["rotor_diameter_m"])
            if not isfinite(rotor_d) or rotor_d <= 0.0:
                raise ValueError("rotor_diameter_m must be finite and positive")
        else:
            rotor_d = sqrt(4.0 * mtow_kg * G / (pi * default_dl * n_rotors))
        sref_m2 = n_rotors * pi * (0.5 * rotor_d) ** 2
    else:
        raise ValueError("V-n envelope requires positive sref_m2 for winged configurations")
    if not isfinite(sref_m2) or sref_m2 <= 0.0:
        raise ValueError("V-n envelope requires finite positive sref_m2")
    b_ref = (buildup or {}).get("reference") or {}
    cref_m = float(params.get("cref_m") or ((float(b_ref["cref"]) * l_to_m) if b_ref.get("cref") else sqrt(sref_m2 / 8.0)))
    bref_m = float(params.get("bref_m") or ((float(b_ref["bref"]) * l_to_m) if b_ref.get("bref") else (sref_m2 / max(cref_m, 1e-3))))
    altitude_m = float(params.get("altitude_m", 0.0))
    cl_max = float(params.get("cl_max", 1.5))
    cl_min = float(params.get("cl_min", -0.8))
    native_cl_a = ((((buildup or {}).get("stability") or {}).get("derivatives") or {}).get("static") or {}).get("CL_alpha")
    if "cl_alpha_per_rad" in params and params["cl_alpha_per_rad"] is not None:
        cl_alpha = float(params["cl_alpha_per_rad"])
    elif isinstance(native_cl_a, (int, float)) and isfinite(native_cl_a) and abs(float(native_cl_a)) > 1.0:
        cl_alpha = abs(float(native_cl_a))
    else:
        cl_alpha = 5.0
    v_c = float(params["v_cruise_m_s"])
    v_d = float(params.get("v_dive_m_s") or 1.25 * v_c)
    reg = str(params.get("category") or "normal").lower()

    w_lb = float(convert(mtow_kg, "kg", "lbm"))
    raw_n_max = params["n_max"] if params.get("n_max") is not None else params.get("n_limit")
    if raw_n_max is not None:
        n_max = float(raw_n_max)
    elif ac_class == "glider":
        n_max = 5.3
    elif is_wingless_cfg:
        n_max = 3.5
    elif ac_class == "supersonic":
        n_max = 7.33
    elif reg == "transport" or ac_class == "transport":
        n_max = min(3.8, max(2.5, 2.1 + 24000.0 / (w_lb + 10000.0)))
    elif reg == "utility":
        n_max = 4.4
    elif reg == "aerobatic":
        n_max = 6.0
    else:
        n_max = min(3.8, max(2.5, 2.1 + 24000.0 / (w_lb + 10000.0)))
    if params.get("n_min") is not None:
        n_min = float(params["n_min"])
    elif ac_class == "glider":
        n_min = -2.65
    elif is_wingless_cfg or reg == "transport" or ac_class == "transport":
        n_min = -1.0
    elif ac_class == "supersonic":
        n_min = -3.0
    else:
        n_min = -0.4 * n_max if reg != "aerobatic" else -3.0

    rho0 = RHO0
    rho = isa_atmosphere(altitude_m)["rho_kg_m3"]
    ws = (mtow_kg * G) / sref_m2
    v_s1 = sqrt(2.0 * ws / (rho * cl_max))
    v_s_neg = sqrt(2.0 * ws / (rho * abs(cl_min)))
    v_a = v_s1 * sqrt(n_max)
    v_g_neg = v_s_neg * sqrt(abs(n_min))
    v_c = max(v_c, v_a * 1.05)
    v_d = max(v_d, v_c * 1.15)

    mu_g = (2.0 * ws) / (rho * cref_m * abs(cl_alpha) * G)
    k_g = (0.88 * mu_g) / (5.3 + mu_g)
    gust_atten = 1.0
    if (reg == "transport" or ac_class == "transport") and altitude_m > 6096.0:
        frac = min(1.0, (altitude_m - 6096.0) / (15240.0 - 6096.0))
        gust_atten = 1.0 - 0.5 * frac
    u_de_vc = float(params["gust_vc_m_s"]) if params.get("gust_vc_m_s") is not None else 15.24 * gust_atten
    u_de_vd = float(params["gust_vd_m_s"]) if params.get("gust_vd_m_s") is not None else 7.62 * gust_atten
    dn_vc = (rho0 * k_g * u_de_vc * v_c * sqrt(rho / rho0) * abs(cl_alpha)) / (2.0 * ws)
    dn_vd = (rho0 * k_g * u_de_vd * v_d * sqrt(rho / rho0) * abs(cl_alpha)) / (2.0 * ws)
    n_gust_vc_pos, n_gust_vc_neg = 1.0 + dn_vc, 1.0 - dn_vc
    n_gust_vd_pos, n_gust_vd_neg = 1.0 + dn_vd, 1.0 - dn_vd
    n_design_pos = max(n_max, n_gust_vc_pos, n_gust_vd_pos)
    n_design_neg = min(n_min, n_gust_vc_neg, n_gust_vd_neg)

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
    inputs_used = {
        k: v for k, v in request.items()
        if k != "component_overrides_kg" and v is not None
    }
    return {
        "status": "pass",
        "method": "Raymer/Roskam Class II + FAR-23/25 V-n (Pratt gust) + Native VSPAERO_Load bending",
        "class2_weights": w_res,
        "cg_potato": cg_res,
        "vn_envelope": vn_res,
        "inputs_used": inputs_used,
        "warnings": warnings,
        "priors": method_cards("prior.raymer.class2.weights", "prior.far23_25.vn_envelope"),
        "fidelity": fidelity_card("vn_envelope"),
    }
