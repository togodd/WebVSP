"""Continuous AeroSandbox IPOPT optimization and 2D Pareto front.

Delegates all sizing physics to the single-source `sizing_core.evaluate_sizing_closure` kernel.
"""
from __future__ import annotations

from math import isfinite
from typing import Any

import aerosandbox as asb
import numpy as np

from .atmosphere import effective_tsfc_kg_n_hr, flight_point
from .fidelity import fidelity_card
from .sizing import _resolve_wave_drag, source_cards
from .sizing_ad import (
    _build_ad_sizing_model as _build_ad_sizing_model,
)
from .sizing_ad import (
    _effective_tsfc_kg_n_hr as _effective_tsfc_kg_n_hr,
)
from .sizing_ad import (
    analytical_sensitivity as analytical_sensitivity,
)
from .sizing_core import (
    DEFAULT_BATTERY_WH_KG,
    effective_tw_available,
    evaluate_sizing_closure,
    resolve_hover_params,
    resolve_hybrid_power_ratio,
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

    hp_ratio = resolve_hybrid_power_ratio(study)
    tw_avail_alt, _ = effective_tw_available(
        tw_avail, prop_type, study.get("engine_type"), rho, hybrid_power_ratio=hp_ratio
    )
    tsfc_eff, _ = effective_tsfc_kg_n_hr(study, speed_m_s, eta_p)
    e_batt = (
        float(study["battery_specific_energy_wh_kg"])
        if study.get("battery_specific_energy_wh_kg") is not None
        else DEFAULT_BATTERY_WH_KG
    )
    hv = resolve_hover_params(study)

    opti = asb.Opti()
    ar = opti.variable(init_guess=0.5 * (ar_lo + ar_hi), lower_bound=ar_lo, upper_bound=ar_hi)
    ws_guess = min(0.5 * (ws_lo + ws_hi), 0.85 * cl_max * q)
    ws = opti.variable(init_guess=max(ws_lo, ws_guess), lower_bound=ws_lo, upper_bound=min(ws_hi, cl_max * q))

    res = evaluate_sizing_closure(
        propulsion_type=prop_type,
        ar=ar,
        ws=ws,
        cd0=cd0,
        we_frac=we_frac,
        rho_kg_m3=rho,
        q_pa=q,
        speed_m_s=speed_m_s,
        duration_s=duration_s,
        payload_mass_kg=payload_kg,
        oswald_e=oswald_e,
        propulsive_efficiency=eta_p,
        reserve_fraction=reserve,
        cd_wave=cd_wave,
        tsfc_eff_kg_n_hr=tsfc_eff,
        battery_wh_kg=e_batt,
        hybrid_power_ratio=hp_ratio,
        hover=hv,
    )
    if (
        prop_type == "evtol"
        and hv.power_weight_available_w_n is not None
        and res.hover_power_w_n is not None
        and res.hover_power_w_n > hv.power_weight_available_w_n
    ):
        return None

    if prop_type != "unpowered":
        opti.subject_to(res.tw_required <= tw_avail_alt)
    opti.subject_to(res.denom >= 0.05)
    if span_cap is not None:
        opti.subject_to(res.span <= span_cap)

    opti.minimize(res.span if objective == "min_span" else res.objective_val)
    try:
        sol = opti.solve(verbose=False, max_iter=150)
    except RuntimeError:
        return None

    ar_v, ws_v = float(sol(ar)), float(sol(ws))
    mtow_v, cost_v, span_v, sref_v = float(sol(res.mtow)), float(sol(res.objective_val)), float(sol(res.span)), float(sol(res.sref))
    cl_v, cd_v, ld_v, tw_v = float(sol(res.cl)), float(sol(res.cd)), float(sol(res.ld)), float(sol(res.tw_required))
    fp_v = 0.0 if prop_type == "unpowered" else float(sol(res.f_prop))
    ff_v = float(sol(res.f_fuel)) if prop_type in {"fuel", "hybrid"} else 0.0
    fb_v = float(sol(res.f_batt)) if prop_type in {"electric", "evtol", "hybrid"} else 0.0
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
    point: dict[str, Any] = {
        "aspect_ratio": round(ar_v, 4), "wing_loading_pa": round(ws_v, 3),
        "mtow_kg": round(mtow_v, 4),
        "objective_value": round(cost_v, 4), "objective_unit": res.objective_unit,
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

    flight = flight_point(study["altitude_m"], study["speed_m_s"])
    mach = flight.mach
    cd_w, wave_gap = _resolve_wave_drag(mach, buildup, study.get("cd_wave"))
    if wave_gap:
        return {"status": "unverified", "reason": wave_gap, "mach": round(mach, 4), "priors": source_cards()}

    rho = flight.rho_kg_m3
    q = flight.dynamic_pressure_pa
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
