"""Continuous AeroSandbox IPOPT optimization, 2D Pareto front, and CasADi reverse-mode AD sensitivities."""
from __future__ import annotations

from math import isfinite, pi, sqrt
from typing import Any

import aerosandbox as asb
import casadi as ca
import numpy as np

from .sizing import G, _flight, _resolve_wave_drag, source_cards
from .fidelity import fidelity_card


def _effective_tsfc_kg_n_hr(
    params: dict[str, Any], speed_m_s: float, propulsive_efficiency: float
) -> tuple[float, bool]:
    """Return (equivalent tsfc [kg/(N*hr)], uses_bsfc) consistent with sizing.py."""
    engine_type = (params.get("engine_type") or "").strip().lower()
    bsfc = params.get("bsfc_kg_kw_hr")
    tsfc = params.get("tsfc_kg_n_hr")
    if engine_type in {"turboprop", "piston"} or (bsfc is not None and tsfc is None):
        bsfc_val = float(bsfc if bsfc is not None else 0.30)
        return (bsfc_val * speed_m_s) / (1000.0 * max(propulsive_efficiency, 1e-6)), True
    return float(tsfc if tsfc is not None else 0.07), False


def _build_ad_sizing_model(
    propulsion_type: str,
    rho: float,
    speed_m_s: float,
    duration_s: float,
    payload_mass_kg: float,
    oswald_e: float,
    propulsive_efficiency: float,
    reserve_fraction: float,
    cd_wave: float = 0.0,
    tsfc_kg_n_hr: float = 0.07,
    uses_bsfc: bool = False,
    hover_duration_s: float = 120.0,
    hover_disk_loading_pa: float = 450.0,
    figure_of_merit: float = 0.72,
):
    """Build exact CasADi symbolic sizing graph for electric, fuel (jet/turboprop/piston), or eVTOL reverse-mode AD."""
    ar = ca.SX.sym("aspect_ratio")
    ws = ca.SX.sym("wing_loading_pa")
    cd0 = ca.SX.sym("cd0")
    we_frac = ca.SX.sym("empty_weight_fraction")
    driver5 = ca.SX.sym("propulsion_driver")
    x = ca.vertcat(ar, ws, cd0, we_frac, driver5)

    q = 0.5 * rho * speed_m_s * speed_m_s
    k = 1.0 / (pi * ar * oswald_e)
    cl = ws / q
    cd = cd0 + cd_wave + k * cl * cl
    ld = cl / cd

    if propulsion_type == "fuel":
        # driver5 == bsfc_kg_kw_hr (turboprop/piston) or tsfc_kg_n_hr (jet) -> Breguet fuel fraction
        tsfc_eff = (driver5 * speed_m_s / (1000.0 * propulsive_efficiency)) if uses_bsfc else driver5
        c_t_s = tsfc_eff / 3600.0
        f_fuel_cruise = 1.0 - ca.exp(-c_t_s * G * duration_s / ld)
        f_prop = f_fuel_cruise / (1.0 - reserve_fraction)
        denom = 1.0 - we_frac - f_prop
        mtow = payload_mass_kg / denom
        objective_val = mtow * f_prop  # fuel mass [kg]
        m0_ref = ca.SX.sym("m0_ref")
        f_avail = (1.0 - we_frac - payload_mass_kg / m0_ref) * (1.0 - reserve_fraction)
        range_km = (speed_m_s * ld / (G * c_t_s)) * ca.log(1.0 / ca.fmax(1.0 - f_avail, 1e-4)) / 1000.0
    elif propulsion_type == "evtol":
        # driver5 == battery_specific_energy_wh_kg; includes momentum hover + cruise energy
        e_cruise = (G * speed_m_s * duration_s) / (propulsive_efficiency * ld * 3600.0)
        p_hover_per_kg = (G / figure_of_merit) * sqrt(hover_disk_loading_pa / (2.0 * rho)) / 0.85
        e_hover = p_hover_per_kg * hover_duration_s / 3600.0
        e_per_kg = (e_cruise + e_hover) / (1.0 - reserve_fraction)
        f_prop = e_per_kg / driver5
        denom = 1.0 - we_frac - f_prop
        mtow = payload_mass_kg / denom
        objective_val = mtow * e_per_kg  # total energy [Wh]
        m0_ref = ca.SX.sym("m0_ref")
        f_batt_avail = 1.0 - we_frac - payload_mass_kg / m0_ref
        e_cruise_avail = ca.fmax(f_batt_avail * driver5 * (1.0 - reserve_fraction) - e_hover, 1e-3)
        range_km = (3.6 * propulsive_efficiency * ld * e_cruise_avail) / G
    else:
        # electric fixed-wing: driver5 == battery_specific_energy_wh_kg
        e_per_kg = (G * speed_m_s * duration_s) / (propulsive_efficiency * ld * 3600.0 * (1.0 - reserve_fraction))
        f_prop = e_per_kg / driver5
        denom = 1.0 - we_frac - f_prop
        mtow = payload_mass_kg / denom
        objective_val = mtow * e_per_kg  # energy [Wh]
        m0_ref = ca.SX.sym("m0_ref")
        f_batt_avail = 1.0 - we_frac - payload_mass_kg / m0_ref
        range_km = (3.6 * propulsive_efficiency * ld * f_batt_avail * driver5 * (1.0 - reserve_fraction)) / G

    fn_vals = ca.Function("sizing_vals", [x], [mtow, objective_val, cl, cd, ld, f_prop, denom])
    fn_grad_mtow = ca.Function("grad_mtow", [x], [ca.gradient(mtow, x)])
    fn_grad_obj = ca.Function("grad_obj", [x], [ca.gradient(objective_val, x)])
    fn_range = ca.Function("sizing_range", [x, m0_ref], [range_km])
    fn_grad_range = ca.Function("grad_range", [x, m0_ref], [ca.gradient(range_km, x)])
    return fn_vals, fn_grad_mtow, fn_grad_obj, fn_range, fn_grad_range


def analytical_sensitivity(params: dict[str, Any]) -> dict[str, Any]:
    """Compute exact CasADi reverse-mode AD partial derivatives & elasticities at the nominal point."""
    prop_type = params.get("propulsion_type") or "electric"
    flight = _flight(params["altitude_m"], params["speed_m_s"])
    rho = float(flight.atmosphere.density())
    cd_wave = float(params.get("cd_wave") or 0.0)
    tsfc_eff, uses_bsfc = _effective_tsfc_kg_n_hr(params, float(params["speed_m_s"]), float(params["propulsive_efficiency"]))
    if prop_type == "fuel":
        if uses_bsfc:
            driver5_name, driver5_unit, driver5_val = (
                "bsfc_kg_kw_hr", "kg/(kW*hr)", float(params.get("bsfc_kg_kw_hr") or 0.30)
            )
        else:
            driver5_name, driver5_unit, driver5_val = ("tsfc_kg_n_hr", "kg/(N*hr)", tsfc_eff)
    else:
        driver5_name, driver5_unit, driver5_val = (
            "battery_specific_energy_wh_kg", "Wh/kg", float(params["battery_specific_energy_wh_kg"])
        )
    fn_vals, fn_g_mtow, fn_g_obj, fn_range, fn_g_range = _build_ad_sizing_model(
        propulsion_type=prop_type, rho=rho, speed_m_s=params["speed_m_s"],
        duration_s=params["duration_s"], payload_mass_kg=params["payload_mass_kg"],
        oswald_e=params["oswald_e"], propulsive_efficiency=params["propulsive_efficiency"],
        reserve_fraction=params["reserve_fraction"], cd_wave=cd_wave,
        tsfc_kg_n_hr=tsfc_eff,
        uses_bsfc=uses_bsfc,
        hover_duration_s=float(params.get("hover_duration_s") or 120.0),
        hover_disk_loading_pa=float(params.get("hover_disk_loading_pa") or 450.0),
        figure_of_merit=float(params.get("figure_of_merit") or 0.72),
    )
    x0 = [float(params["aspect_ratio"]), float(params["wing_loading_pa"]),
          float(params["cd0"]), float(params["empty_weight_fraction"]), driver5_val]
    mtow, obj_val, cl, cd, ld, f_prop, denom = [float(v) for v in fn_vals(x0)]
    range_km = float(fn_range(x0, mtow))
    if denom <= 0.05 or not all(isfinite(v) for v in (mtow, obj_val, range_km)):
        raise ValueError(f"Design point does not close mass fraction (remaining useful fraction={denom:.4f}).")
    g_mtow = [float(v) for v in fn_g_mtow(x0).full().ravel()]
    g_obj = [float(v) for v in fn_g_obj(x0).full().ravel()]
    g_range = [float(v) for v in fn_g_range(x0, mtow).full().ravel()]
    var_specs = (
        ("aspect_ratio", "1"), ("wing_loading_pa", "Pa"), ("cd0", "1"),
        ("empty_weight_fraction", "1"), (driver5_name, driver5_unit),
    )
    rows = []
    for idx, (name, unit) in enumerate(var_specs):
        xv = x0[idx]
        rows.append({
            "variable": name, "unit": unit, "value": xv,
            "d_mtow_dx": g_mtow[idx], "d_energy_wh_dx": g_obj[idx], "d_range_km_dx": g_range[idx],
            "elasticity_mtow": (xv / mtow) * g_mtow[idx],
            "elasticity_energy": (xv / obj_val) * g_obj[idx],
            "elasticity_range": (xv / range_km) * g_range[idx] if range_km > 0 else 0.0,
        })
    rows.sort(key=lambda r: abs(r["elasticity_energy"]), reverse=True)
    return {
        "method": f"AeroSandbox + CasADi reverse-mode AD ({prop_type})",
        "propulsion_type": prop_type,
        "aerosandbox_version": asb.__version__,
        "design_point": {
            "mtow_kg": mtow, "energy_wh": obj_val,
            **({"fuel_mass_kg": obj_val} if prop_type == "fuel" else {}),
            "range_km": range_km, "cl": cl, "cd": cd, "ld": ld,
            "propulsion_mass_fraction": f_prop, "battery_mass_fraction": f_prop,
            "sref_m2": (mtow * G) / params["wing_loading_pa"],
            "span_m": sqrt(params["aspect_ratio"] * (mtow * G) / params["wing_loading_pa"]),
        },
        "ranked_sensitivities": rows,
        "priors": source_cards(),
    }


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
    opti.subject_to(tw_req <= tw_avail)

    if prop_type == "fuel":
        tsfc_eff, _ = _effective_tsfc_kg_n_hr(study, speed_m_s, eta_p)
        c_t_s = tsfc_eff / 3600.0
        f_prop = (1.0 - ca.exp(-c_t_s * G * duration_s / ld)) / (1.0 - reserve)
    elif prop_type == "evtol":
        e_batt = float(study["battery_specific_energy_wh_kg"])
        h_dur = float(study.get("hover_duration_s") or 120.0)
        h_dl = float(study.get("hover_disk_loading_pa") or 450.0)
        h_fm = float(study.get("figure_of_merit") or 0.72)
        e_cruise = (G * speed_m_s * duration_s) / (eta_p * ld * 3600.0)
        e_hover = (G / h_fm) * sqrt(h_dl / (2.0 * rho)) / 0.85 * h_dur / 3600.0
        f_prop = ((e_cruise + e_hover) / (1.0 - reserve)) / e_batt
    else:
        e_batt = float(study["battery_specific_energy_wh_kg"])
        e_per_kg = (G * speed_m_s * duration_s) / (eta_p * ld * 3600.0 * (1.0 - reserve))
        f_prop = e_per_kg / e_batt

    denom = 1.0 - we_frac - f_prop
    opti.subject_to(denom >= 0.05)
    mtow = payload_kg / denom
    cost = (mtow * f_prop) if prop_type == "fuel" else (mtow * f_prop * float(study["battery_specific_energy_wh_kg"]))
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
    cl_v, cd_v, ld_v, tw_v, fp_v = float(sol(cl)), float(sol(cd)), float(sol(ld)), float(sol(tw_req)), float(sol(f_prop))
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
    if abs(tw_v - tw_avail) < 1e-3:
        active.append("thrust_weight_available")
    if span_cap is not None and abs(span_v - span_cap) < 1e-3:
        active.append("span_cap")
    return {
        "aspect_ratio": round(ar_v, 4), "wing_loading_pa": round(ws_v, 3),
        "mtow_kg": round(mtow_v, 4), "energy_wh": round(cost_v, 4),
        **({"fuel_mass_kg": round(cost_v, 4)} if prop_type == "fuel" else {}),
        "span_m": round(span_v, 4), "sref_m2": round(sref_v, 4),
        "cl": round(cl_v, 5), "cd": round(cd_v, 6), "ld": round(ld_v, 4),
        "tw_required": round(tw_v, 5), "battery_mass_fraction": round(fp_v, 5),
        "propulsion_mass_fraction": round(fp_v, 5), "active_constraints": active,
    }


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

    # Continuous epsilon-constraint sweep across [p_span.span_m, p_cost.span_m] via IPOPT
    raw_front = [p_cost]
    if p_cost["span_m"] - p_span["span_m"] > 1e-3:
        caps = np.linspace(p_cost["span_m"], p_span["span_m"], n_points)[1:-1]
        for cap in caps:
            pt = _solve_ipopt_point(study, rho, q, float(cd0), float(cd_w), objective="min_cost", span_cap=float(cap))
            if pt:
                raw_front.append(pt)
        raw_front.append(p_span)

    # Deduplicate and filter strict non-dominated Pareto front
    raw_front.sort(key=lambda p: (p["energy_wh"], p["span_m"]))
    sampled = []
    best_span = float("inf")
    for pt in raw_front:
        if pt["span_m"] < best_span - 1e-4:
            sampled.append(pt)
            best_span = pt["span_m"]

    if len(sampled) >= 3:
        e_min, e_max = sampled[0]["energy_wh"], sampled[-1]["energy_wh"]
        s_min, s_max = sampled[-1]["span_m"], sampled[0]["span_m"]
        def _utopia(pt):
            de = (pt["energy_wh"] - e_min) / max(e_max - e_min, 1e-9)
            ds = (pt["span_m"] - s_min) / max(s_max - s_min, 1e-9)
            return de * de + ds * ds
        knee_idx = min(range(len(sampled)), key=lambda i: _utopia(sampled[i]))
        if knee_idx in (0, len(sampled) - 1):
            knee_idx = len(sampled) // 2
        roles = [("min_fuel" if prop_type == "fuel" else "min_energy", sampled[0]),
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
        e0, e1 = top_candidates[0]["energy_wh"], top_candidates[1]["energy_wh"]
        energy_gap_rel = abs(e1 - e0) / max(e0, 1e-9)
    rank_flip = [
        {
            "variable": row["variable"], "elasticity_energy": round(row["elasticity_energy"], 4),
            "impact_per_10pct": round(abs(row["elasticity_energy"]) * 0.10, 4),
            "can_flip_top2_rank": abs(row["elasticity_energy"]) * 0.10 >= max(energy_gap_rel, 0.01),
        }
        for row in sens["ranked_sensitivities"]
    ]
    return {
        "status": "pass",
        "method": f"AeroSandbox Opti (IPOPT) continuous 2D Pareto + CasADi reverse-mode AD ({prop_type})",
        "propulsion_type": prop_type,
        "aerosandbox_version": asb.__version__,
        "objectives": ["minimize_fuel_kg" if prop_type == "fuel" else "minimize_energy_wh", "minimize_span_m"],
        "bounds": {"aspect_ratio": list(study["ar_bounds"]), "wing_loading_pa": list(study["ws_bounds"])},
        "cd0_used": float(cd0), "cd_wave_used": float(cd_w), "mach": round(mach, 4),
        "assumption_source": study["assumption_source"],
        "ipopt_solves": len(raw_front),
        "pareto_front": sampled, "top_candidates": top_candidates,
        "sensitivity": sens, "rank_flip_assumptions": rank_flip,
        "priors": source_cards(),
        "fidelity": fidelity_card("pareto_tradeoff"),
    }
