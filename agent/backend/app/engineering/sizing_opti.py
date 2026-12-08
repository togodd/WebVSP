"""Continuous AeroSandbox IPOPT optimization and 2D Pareto front."""
from __future__ import annotations

from math import isfinite, pi, sqrt
from typing import Any

import aerosandbox as asb
import casadi as ca
import numpy as np

from .atmosphere import RHO0, propulsion_lapse
from .fidelity import fidelity_card
from .sizing import G, _flight, _resolve_wave_drag, source_cards
from .sizing_ad import (
    _build_ad_sizing_model as _build_ad_sizing_model,
)
from .sizing_ad import (
    _effective_tsfc_kg_n_hr as _effective_tsfc_kg_n_hr,
)
from .sizing_ad import (
    analytical_sensitivity as analytical_sensitivity,
)


def _solve_ipopt_point(
    study: dict[str, Any], rho: float, q: float, cd0: float, cd_wave: float,
    *, objective: str = "min_cost", span_cap: float | None = None,
) -> dict[str, Any] | None:
    """Solve one continuous NLP sizing point using AeroSandbox Opti (IPOPT)."""
    prop_type = study.get("propulsion_type") or "electric"
    ar_lo, ar_hi = float(study["ar_bounds"][0]), float(study["ar_bounds"][1])
    ws_lo, ws_hi = float(study["ws_bounds"][0]), float(study["ws_bounds"][1])
    cl_max = float(study["cl_max"])
    tw_avail = float(study["thrust_weight_available"])
    oswald_e = float(study["oswald_e"])
    we_frac = float(study["empty_weight_fraction"])
    eta_p = float(study["propulsive_efficiency"])
    reserve = float(study["reserve_fraction"])
    payload_kg = float(study["payload_mass_kg"])
    duration_s = float(study["duration_s"])
    speed_m_s = float(study["speed_m_s"])

    opti = asb.Opti()
    ar = opti.variable(init_guess=0.5 * (ar_lo + ar_hi), lower_bound=ar_lo, upper_bound=ar_hi)
    ws_guess = min(0.5 * (ws_lo + ws_hi), 0.85 * cl_max * q)
    ws = opti.variable(init_guess=max(ws_lo, ws_guess), lower_bound=ws_lo, upper_bound=min(ws_hi, cl_max * q))

    cl = ws / q
    k = 1.0 / (pi * ar * oswald_e)
    cd = cd0 + cd_wave + k * cl * cl
    ld = cl / cd
    tw_req = cd / cl
    sigma = max(0.05, rho / RHO0)
    hp_ratio = float(study.get("hybrid_power_ratio") if study.get("hybrid_power_ratio") is not None else 0.25)
    lapse = propulsion_lapse(prop_type, study.get("engine_type"), sigma, hybrid_power_ratio=hp_ratio)
    tw_avail_alt = tw_avail * max(0.05, lapse)
    if prop_type != "unpowered":
        opti.subject_to(tw_req <= tw_avail_alt)

    f_fuel_expr = None
    f_batt_expr = None
    if prop_type == "fuel":
        tsfc_eff, _ = _effective_tsfc_kg_n_hr(study, speed_m_s, eta_p)
        c_t_s = tsfc_eff / 3600.0
        f_prop = (1.0 - ca.exp(-c_t_s * G * duration_s / ld)) / (1.0 - reserve)
        f_fuel_expr = f_prop
    elif prop_type == "hybrid":
        hp = min(max(hp_ratio, 0.0), 0.95)
        tsfc_eff, _ = _effective_tsfc_kg_n_hr(study, speed_m_s, eta_p)
        c_t_s = tsfc_eff / 3600.0
        f_fuel_expr = (1.0 - ca.exp(-c_t_s * G * duration_s * (1.0 - hp) / ld)) / (1.0 - reserve)
        e_batt = float(study["battery_specific_energy_wh_kg"])
        eta_elec = eta_p * 0.90
        f_batt_expr = ((G * speed_m_s * duration_s * hp) / (eta_elec * ld * 3600.0 * (1.0 - reserve))) / e_batt
        f_prop = f_fuel_expr + f_batt_expr
    elif prop_type == "unpowered":
        f_prop = 0.0
    elif prop_type == "evtol":
        e_batt = float(study["battery_specific_energy_wh_kg"])
        h_dur = float(study.get("hover_duration_s") or 120.0)
        h_dl = float(study.get("hover_disk_loading_pa") or 450.0)
        h_fm = float(study.get("figure_of_merit") or 0.72)
        h_eta = float(study.get("hover_drivetrain_efficiency") or 0.85)
        pw_avail = study.get("hover_power_weight_available_w_n")
        if pw_avail is not None:
            p_hover_w_n = sqrt(h_dl / (2.0 * rho)) / (h_fm * h_eta)
            if p_hover_w_n > float(pw_avail):
                return None
        e_cruise = (G * speed_m_s * duration_s) / (eta_p * ld * 3600.0)
        e_hover = (G / h_fm) * sqrt(h_dl / (2.0 * rho)) / h_eta * h_dur / 3600.0
        f_batt_expr = ((e_cruise + e_hover) / (1.0 - reserve)) / e_batt
        f_prop = f_batt_expr
    else:
        e_batt = float(study["battery_specific_energy_wh_kg"])
        e_per_kg = (G * speed_m_s * duration_s) / (eta_p * ld * 3600.0 * (1.0 - reserve))
        f_batt_expr = e_per_kg / e_batt
        f_prop = f_batt_expr

    denom = 1.0 - we_frac - f_prop
    opti.subject_to(denom >= 0.05)
    mtow = payload_kg / denom
    if prop_type == "fuel":
        cost = mtow * f_prop
    elif prop_type == "hybrid":
        cost = mtow * f_fuel_expr
    elif prop_type == "unpowered":
        cost = speed_m_s / ld
    else:
        cost = mtow * f_prop * float(study["battery_specific_energy_wh_kg"])
    sref = (mtow * G) / ws
    span = ca.sqrt(ar * sref)
    if span_cap is not None:
        opti.subject_to(span <= span_cap)

    opti.minimize(span if objective == "min_span" else cost)
    try:
        sol = opti.solve(verbose=False, max_iter=150)
    except RuntimeError:
        return None

    ar_v, ws_v = float(sol(ar)), float(sol(ws))
    mtow_v, cost_v, span_v, sref_v = float(sol(mtow)), float(sol(cost)), float(sol(span)), float(sol(sref))
    cl_v, cd_v, ld_v, tw_v = float(sol(cl)), float(sol(cd)), float(sol(ld)), float(sol(tw_req))
    fp_v = 0.0 if prop_type == "unpowered" else float(sol(f_prop))
    ff_v = float(sol(f_fuel_expr)) if f_fuel_expr is not None else 0.0
    fb_v = float(sol(f_batt_expr)) if f_batt_expr is not None else 0.0
    active = []
    if abs(ar_v - ar_lo) < 1e-3:
        active.append("ar_lower")
    if abs(ar_v - ar_hi) < 1e-3:
        active.append("ar_upper")
    if abs(ws_v - ws_lo) < 1e-2:
        active.append("ws_lower")
    if abs(ws_v - ws_hi) < 1e-2:
        active.append("ws_upper")
    if abs(cl_v - cl_max) < 1e-3:
        active.append("cl_max")
    if prop_type != "unpowered" and abs(tw_v - tw_avail_alt) < 1e-3:
        active.append("thrust_weight_available")
    if span_cap is not None and abs(span_v - span_cap) < 1e-3:
        active.append("span_cap")
    obj_unit = "kg" if prop_type in {"fuel", "hybrid"} else ("m/s" if prop_type == "unpowered" else "Wh")
    point: dict[str, Any] = {
        "aspect_ratio": round(ar_v, 4), "wing_loading_pa": round(ws_v, 3),
        "mtow_kg": round(mtow_v, 4),
        "objective_value": round(cost_v, 4), "objective_unit": obj_unit,
        "span_m": round(span_v, 4), "sref_m2": round(sref_v, 4),
        "cl": round(cl_v, 5), "cd": round(cd_v, 6), "ld": round(ld_v, 4),
        "tw_required": round(tw_v, 5),
        "propulsion_mass_fraction": round(fp_v, 5), "active_constraints": active,
    }
    if prop_type in {"electric", "evtol"}:
        point["energy_wh"] = round(cost_v, 4)
        point["battery_mass_fraction"] = round(fb_v, 5)
    elif prop_type == "fuel":
        point["fuel_mass_kg"] = round(cost_v, 4)
        point["fuel_mass_fraction"] = round(ff_v, 5)
    elif prop_type == "hybrid":
        point["fuel_mass_kg"] = round(cost_v, 4)
        point["fuel_mass_fraction"] = round(ff_v, 5)
        point["battery_mass_fraction"] = round(fb_v, 5)
    elif prop_type == "unpowered":
        point["sink_rate_m_s"] = round(cost_v, 4)
    return point


def pareto_tradeoff(study: dict[str, Any], buildup: dict[str, Any] | None = None) -> dict[str, Any]:
    """Continuous IPOPT Pareto front (min cost vs min span) + CasADi AD sensitivity + rank-flip audit."""
    prop_type = study.get("propulsion_type") or "electric"
    cd0 = study.get("cd0")
    if cd0 is None and buildup and buildup.get("drag", {}).get("parasite") is not None:
        cd0 = float(buildup["drag"]["parasite"])
    if cd0 is None or not isfinite(cd0) or cd0 <= 0:
        raise ValueError("Provide positive cd0 or complete a native ParasiteDrag buildup first")

    flight = _flight(study["altitude_m"], study["speed_m_s"])
    mach = float(flight.mach())
    cd_w, wave_gap = _resolve_wave_drag(mach, buildup, study.get("cd_wave"))
    if wave_gap:
        return {"status": "unverified", "reason": wave_gap, "mach": round(mach, 4), "priors": source_cards()}

    rho = float(flight.atmosphere.density())
    q = float(flight.dynamic_pressure())
    n_points = int(study.get("n_points", 7))

    p_cost = _solve_ipopt_point(study, rho, q, float(cd0), float(cd_w), objective="min_cost")
    p_span = _solve_ipopt_point(study, rho, q, float(cd0), float(cd_w), objective="min_span")
    if not p_cost or not p_span:
        raise ValueError("IPOPT found no feasible design inside the declared AR/wing-loading bounds and CLmax/T-W limits")

    raw_front = [p_cost]
    if p_cost["span_m"] - p_span["span_m"] > 1e-3:
        caps = np.linspace(p_cost["span_m"], p_span["span_m"], n_points)[1:-1]
        for cap in caps:
            pt = _solve_ipopt_point(study, rho, q, float(cd0), float(cd_w), objective="min_cost", span_cap=float(cap))
            if pt:
                raw_front.append(pt)
        raw_front.append(p_span)

    raw_front.sort(key=lambda p: (p["objective_value"], p["span_m"]))
    sampled = []
    best_span = float("inf")
    for pt in raw_front:
        if pt["span_m"] < best_span - 1e-4:
            sampled.append(pt)
            best_span = pt["span_m"]

    best_role = "min_fuel" if prop_type in {"fuel", "hybrid"} else ("min_sink" if prop_type == "unpowered" else "min_energy")
    if len(sampled) >= 3:
        e_min, e_max = sampled[0]["objective_value"], sampled[-1]["objective_value"]
        s_min, s_max = sampled[-1]["span_m"], sampled[0]["span_m"]
        def _utopia(pt):
            de = (pt["objective_value"] - e_min) / max(e_max - e_min, 1e-9)
            ds = (pt["span_m"] - s_min) / max(s_max - s_min, 1e-9)
            return de * de + ds * ds
        knee_idx = min(range(len(sampled)), key=lambda i: _utopia(sampled[i]))
        if knee_idx in (0, len(sampled) - 1):
            knee_idx = len(sampled) // 2
        roles = [(best_role, sampled[0]),
                 ("balanced_knee", sampled[knee_idx]), ("compact_span", sampled[-1])]
    else:
        roles = [(f"pareto_{i+1}", pt) for i, pt in enumerate(sampled)]

    top_candidates = [{**pt, "role": role} for role, pt in roles]
    nominal = top_candidates[min(1, len(top_candidates) - 1)]
    sens = analytical_sensitivity({
        **study,
        "aspect_ratio": nominal["aspect_ratio"], "wing_loading_pa": nominal["wing_loading_pa"],
        "cd0": float(cd0), "cd_wave": float(cd_w),
    })
    energy_gap_rel = 0.0
    if len(top_candidates) >= 2:
        e0, e1 = top_candidates[0]["objective_value"], top_candidates[1]["objective_value"]
        energy_gap_rel = abs(e1 - e0) / max(e0, 1e-9)
    rank_flip = [
        {
            "variable": row["variable"], "elasticity_energy": round(row["elasticity_energy"], 4),
            "impact_per_10pct": round(abs(row["elasticity_energy"]) * 0.10, 4),
            "can_flip_top2_rank": abs(row["elasticity_energy"]) * 0.10 >= max(energy_gap_rel, 0.01),
        }
        for row in sens["ranked_sensitivities"]
    ]
    obj_name = "minimize_fuel_kg" if prop_type in {"fuel", "hybrid"} else ("minimize_sink_m_s" if prop_type == "unpowered" else "minimize_energy_wh")
    return {
        "status": "pass",
        "method": f"AeroSandbox Opti (IPOPT) continuous 2D Pareto + CasADi reverse-mode AD ({prop_type})",
        "propulsion_type": prop_type,
        "objective_unit": sampled[0]["objective_unit"] if sampled else ("kg" if prop_type in {"fuel", "hybrid"} else "Wh"),
        "aerosandbox_version": asb.__version__,
        "objectives": [obj_name, "minimize_span_m"],
        "bounds": {"aspect_ratio": list(study["ar_bounds"]), "wing_loading_pa": list(study["ws_bounds"])},
        "cd0_used": float(cd0), "cd_wave_used": float(cd_w), "mach": round(mach, 4),
        "assumption_source": study["assumption_source"],
        "ipopt_solves": len(raw_front),
        "pareto_front": sampled, "top_candidates": top_candidates,
        "sensitivity": sens, "rank_flip_assumptions": rank_flip,
        "priors": source_cards(),
        "fidelity": fidelity_card("pareto_tradeoff"),
    }
