"""Fixed-wing Raymer screening, AeroSandbox AD sensitivities, and bounded 2D Pareto tradeoff."""
from functools import lru_cache
from math import asin, cos, isclose, isfinite, pi, sqrt

import aerosandbox as asb
import casadi as ca
import numpy as np

from .builtin_priors import load_bundle

G = 9.80665


@lru_cache(maxsize=1)
def source_cards():
    bundle = load_bundle()
    selected = {"prior.webvsp.atmosphere.geopotential", "prior.openvsp.parasite.method",
                "prior.faa.phak.empty-weight-definition"}
    return [{"id": card.card_id, "version": card.version, "sha256": card.card_sha256,
             "source": card.source_id} for card in bundle["cards"] if card.card_id in selected]


def _flight(altitude_m, speed_m_s):
    atmosphere = asb.Atmosphere(altitude=altitude_m, method="isa")
    return asb.OperatingPoint(atmosphere=atmosphere, velocity=speed_m_s)


def _flight_requirement(point, climb_m_s, loading, cd0, induced):
    pressure = float(point.dynamic_pressure())
    gamma = np.arcsin(climb_m_s / point.velocity)
    lift = loading * np.cos(gamma) / pressure
    thrust_weight = pressure * (cd0 + induced * lift**2) / loading + np.sin(gamma)
    return lift, thrust_weight


def constraint_envelope(request, buildup):
    if buildup["drag"].get("parasite") is None:
        raise ValueError("Constraint screening requires a validated native ParasiteDrag component")
    grid = sorted(set(request.wing_loadings_pa))
    if len(grid) < 2 or any(not isfinite(value) or not 0 < value <= 1e6 for value in grid):
        raise ValueError("Provide distinct positive wing loadings in Pa")
    loading = np.asarray(grid)
    points = []
    cd0 = buildup["drag"]["parasite"]
    for condition in request.conditions:
        flight = _flight(condition.altitude_m, condition.speed_m_s)
        if float(flight.mach()) >= 0.7:
            raise ValueError("The fixed-wing parabolic screening polar requires Mach below 0.7")
        lift, thrust_weight = _flight_requirement(flight, condition.climb_m_s, loading, cd0, request.induced_factor)
        points.append({"name": condition.name, "cl": lift.tolist(), "thrust_weight": thrust_weight.tolist()})
    required = np.max([row["thrust_weight"] for row in points], axis=0)
    feasible = np.all([np.array(row["cl"]) <= request.cl_max for row in points], axis=0)
    feasible &= required <= request.thrust_weight_available
    return {"status": "pass" if feasible.any() else "fail", "method": "Raymer fixed-wing screening",
            "aerosandbox_version": asb.__version__, "priors": source_cards(), "assumptions": request.model_dump(),
            "wing_loading_pa": grid, "curves": points, "required_thrust_weight": required.tolist(),
            "feasible": feasible.tolist(), "cd0": cd0}


def mission_closure(mission, buildup, loaded, cl_max):
    if not mission or not mission["segments"]:
        return {"status": "unverified", "reason": "Define fixed-wing mission segments"}
    efficiency = mission["propulsive_efficiency"]
    available = mission["energy_available_wh"]
    if not efficiency or not available or not mission["assumption_source"]:
        return {"status": "unverified", "reason": "Supply sourced propulsion efficiency and usable pack energy"}
    drag = buildup["drag"].get("total")
    flow = buildup.get("condition") or {}
    if drag is None or not loaded:
        return {"status": "unverified", "reason": "Complete native drag, flow and MassProp before closing mission energy"}
    if buildup["length_unit"] != "m":
        return {"status": "unverified", "reason": "Mission screening requires SI native reference and flow"}
    area = buildup["reference"]["sref"]
    rows = []
    for case in loaded:
        weight = case["mass_kg"] * G
        for segment in mission["segments"]:
            flight = _flight(segment["altitude_m"], segment["speed_m_s"])
            gamma = asin(segment["climb_m_s"] / flight.velocity)
            dynamic_pressure = float(flight.dynamic_pressure())
            required_cl = weight * cos(gamma) / (dynamic_pressure * area)
            if required_cl > cl_max:
                return {"status": "fail", "reason": "Required segment CL exceeds the declared CLmax",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            if not all(isclose(value, flow[key], rel_tol=tolerance) for key, value, tolerance in (
                ("mach", float(flight.mach()), 0.02), ("rho", float(flight.atmosphere.density()), 0.02),
                ("vinf", flight.velocity, 0.01), ("cl", required_cl, 0.02),
            )):
                return {"status": "unverified", "reason": "Segment lift and flow require a matching converged native point",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            thrust = dynamic_pressure * area * drag + weight * segment["climb_m_s"] / flight.velocity
            power = thrust * flight.velocity / efficiency
            rows.append({"segment": segment["name"], "load_case": case["name"], "required_cl": required_cl,
                         "source_power_w": power, "energy_wh": power * segment["duration_s"] / 3600})
    required = max(sum(row["energy_wh"] for row in rows if row["load_case"] == case["name"]) for case in loaded)
    usable = available * (1 - mission["reserve_fraction"])
    return {"status": "pass" if required <= usable else "fail", "energy_wh": required,
            "available_after_reserve_wh": usable, "margin_wh": usable - required, "segments": rows,
            "assumption_source": mission["assumption_source"], "aerosandbox_version": asb.__version__, "priors": source_cards()}


def _build_ad_sizing_model(rho: float, speed_m_s: float, duration_s: float,
                           payload_mass_kg: float, oswald_e: float,
                           propulsive_efficiency: float, reserve_fraction: float):
    """Build exact CasADi symbolic sizing graph for reverse-mode automatic differentiation."""
    ar = ca.SX.sym("aspect_ratio")
    ws = ca.SX.sym("wing_loading_pa")
    cd0 = ca.SX.sym("cd0")
    we_frac = ca.SX.sym("empty_weight_fraction")
    e_batt = ca.SX.sym("battery_specific_energy_wh_kg")
    x = ca.vertcat(ar, ws, cd0, we_frac, e_batt)

    q = 0.5 * rho * speed_m_s * speed_m_s
    k = 1.0 / (pi * ar * oswald_e)
    cl = ws / q
    cd = cd0 + k * cl * cl
    ld = cl / cd
    # Electric mission specific energy required per unit MTOW [Wh/kg]
    e_per_kg = (G * speed_m_s * duration_s) / (propulsive_efficiency * ld * 3600.0 * (1.0 - reserve_fraction))
    f_batt = e_per_kg / e_batt
    denom = 1.0 - we_frac - f_batt
    mtow = payload_mass_kg / denom
    energy_wh = mtow * e_per_kg
    fn_vals = ca.Function("sizing_vals", [x], [mtow, energy_wh, cl, cd, ld, f_batt, denom])
    fn_grad_mtow = ca.Function("grad_mtow", [x], [ca.gradient(mtow, x)])
    fn_grad_energy = ca.Function("grad_energy", [x], [ca.gradient(energy_wh, x)])
    # Achievable electric Breguet range [km] at fixed design MTOW (holding m0_ref constant)
    m0_ref = ca.SX.sym("m0_ref")
    f_batt_avail = 1.0 - we_frac - payload_mass_kg / m0_ref
    range_km = (3.6 * propulsive_efficiency * ld * f_batt_avail * e_batt * (1.0 - reserve_fraction)) / G
    fn_range = ca.Function("sizing_range", [x, m0_ref], [range_km])
    fn_grad_range = ca.Function("grad_range", [x, m0_ref], [ca.gradient(range_km, x)])
    return fn_vals, fn_grad_mtow, fn_grad_energy, fn_range, fn_grad_range


_AD_VARS = (
    ("aspect_ratio", "1"),
    ("wing_loading_pa", "Pa"),
    ("cd0", "1"),
    ("empty_weight_fraction", "1"),
    ("battery_specific_energy_wh_kg", "Wh/kg"),
)


def analytical_sensitivity(params: dict) -> dict:
    """Compute exact reverse-mode AD partial derivatives & elasticities at the nominal design point."""
    flight = _flight(params["altitude_m"], params["speed_m_s"])
    rho = float(flight.atmosphere.density())
    fn_vals, fn_g_mtow, fn_g_energy, fn_range, fn_g_range = _build_ad_sizing_model(
        rho=rho,
        speed_m_s=params["speed_m_s"],
        duration_s=params["duration_s"],
        payload_mass_kg=params["payload_mass_kg"],
        oswald_e=params["oswald_e"],
        propulsive_efficiency=params["propulsive_efficiency"],
        reserve_fraction=params["reserve_fraction"],
    )
    x0 = [
        float(params["aspect_ratio"]),
        float(params["wing_loading_pa"]),
        float(params["cd0"]),
        float(params["empty_weight_fraction"]),
        float(params["battery_specific_energy_wh_kg"]),
    ]
    mtow, energy_wh, cl, cd, ld, f_batt, denom = [float(v) for v in fn_vals(x0)]
    range_km = float(fn_range(x0, mtow))
    if denom <= 0.05 or not all(isfinite(v) for v in (mtow, energy_wh, range_km)):
        raise ValueError(
            f"Design point does not close mass fraction (remaining useful fraction={denom:.4f}; "
            "reduce empty_weight_fraction or duration, or increase battery_specific_energy_wh_kg / L/D)."
        )
    g_mtow = [float(v) for v in fn_g_mtow(x0).full().ravel()]
    g_energy = [float(v) for v in fn_g_energy(x0).full().ravel()]
    g_range = [float(v) for v in fn_g_range(x0, mtow).full().ravel()]

    rows = []
    for idx, (name, unit) in enumerate(_AD_VARS):
        xv = x0[idx]
        rows.append({
            "variable": name,
            "unit": unit,
            "value": xv,
            "d_mtow_dx": g_mtow[idx],
            "d_energy_wh_dx": g_energy[idx],
            "d_range_km_dx": g_range[idx],
            "elasticity_mtow": (xv / mtow) * g_mtow[idx],
            "elasticity_energy": (xv / energy_wh) * g_energy[idx],
            "elasticity_range": (xv / range_km) * g_range[idx] if range_km > 0 else 0.0,
        })
    rows.sort(key=lambda r: abs(r["elasticity_energy"]), reverse=True)
    return {
        "method": "AeroSandbox + CasADi reverse-mode AD",
        "aerosandbox_version": asb.__version__,
        "design_point": {
            "mtow_kg": mtow,
            "energy_wh": energy_wh,
            "range_km": range_km,
            "cl": cl,
            "cd": cd,
            "ld": ld,
            "battery_mass_fraction": f_batt,
            "sref_m2": (mtow * G) / params["wing_loading_pa"],
            "span_m": sqrt(params["aspect_ratio"] * (mtow * G) / params["wing_loading_pa"]),
        },
        "ranked_sensitivities": rows,
        "priors": source_cards(),
    }


def pareto_tradeoff(study: dict, buildup: dict | None = None) -> dict:
    """Bounded 2D Pareto sampling (Energy vs Span) + AD sensitivity + rank-flip risk audit."""
    cd0 = study.get("cd0")
    if cd0 is None and buildup and buildup.get("drag", {}).get("parasite") is not None:
        cd0 = float(buildup["drag"]["parasite"])
    if cd0 is None or not isfinite(cd0) or cd0 <= 0:
        raise ValueError("Provide positive cd0 or complete a native ParasiteDrag buildup first")

    flight = _flight(study["altitude_m"], study["speed_m_s"])
    if float(flight.mach()) >= 0.7:
        raise ValueError("Parabolic AeroSandbox Pareto screening requires subsonic Mach < 0.7")
    q = float(flight.dynamic_pressure())

    ar_lo, ar_hi = float(study["ar_bounds"][0]), float(study["ar_bounds"][1])
    ws_lo, ws_hi = float(study["ws_bounds"][0]), float(study["ws_bounds"][1])
    n_points = int(study.get("n_points", 7))
    cl_max = float(study["cl_max"])
    tw_avail = float(study["thrust_weight_available"])
    oswald_e = float(study["oswald_e"])
    we_frac = float(study["empty_weight_fraction"])
    e_batt = float(study["battery_specific_energy_wh_kg"])
    eta_p = float(study["propulsive_efficiency"])
    reserve = float(study["reserve_fraction"])
    payload_kg = float(study["payload_mass_kg"])
    duration_s = float(study["duration_s"])
    speed_m_s = float(study["speed_m_s"])

    # Dense bounded grid inside physical limits -> exact non-dominated 2D Pareto front (min energy_wh, min span_m)
    ar_grid = np.linspace(ar_lo, ar_hi, 25)
    ws_grid = np.linspace(ws_lo, ws_hi, 25)
    feasible_pts = []
    for ar in ar_grid:
        k = 1.0 / (pi * float(ar) * oswald_e)
        for ws in ws_grid:
            ws_f = float(ws)
            cl = ws_f / q
            if cl > cl_max:
                continue
            cd = float(cd0) + k * cl * cl
            ld = cl / cd
            tw_req = cd / cl
            if tw_req > tw_avail:
                continue
            e_per_kg = (G * speed_m_s * duration_s) / (eta_p * ld * 3600.0 * (1.0 - reserve))
            f_batt = e_per_kg / e_batt
            denom = 1.0 - we_frac - f_batt
            if denom <= 0.05:
                continue
            mtow = payload_kg / denom
            energy_wh = mtow * e_per_kg
            sref = (mtow * G) / ws_f
            span = sqrt(float(ar) * sref)
            feasible_pts.append({
                "aspect_ratio": round(float(ar), 4),
                "wing_loading_pa": round(ws_f, 3),
                "mtow_kg": round(mtow, 4),
                "energy_wh": round(energy_wh, 4),
                "span_m": round(span, 4),
                "sref_m2": round(sref, 4),
                "cl": round(cl, 5),
                "cd": round(cd, 6),
                "ld": round(ld, 4),
                "tw_required": round(tw_req, 5),
                "battery_mass_fraction": round(f_batt, 5),
            })
    if not feasible_pts:
        raise ValueError(
            "No feasible Pareto points inside the declared AR/wing-loading bounds and CLmax/T-W limits"
        )

    # Filter non-dominated front minimizing (energy_wh, span_m)
    feasible_pts.sort(key=lambda p: (p["energy_wh"], p["span_m"]))
    front = []
    best_span = float("inf")
    for pt in feasible_pts:
        if pt["span_m"] < best_span - 1e-6:
            front.append(pt)
            best_span = pt["span_m"]

    # Subsample cleanly to at most n_points evenly distributed along the Pareto front
    if len(front) > n_points:
        idxs = sorted({int(round(i * (len(front) - 1) / (n_points - 1))) for i in range(n_points)})
        sampled = [front[i] for i in idxs]
    else:
        sampled = front

    # Pick Top 3 differentiated candidates: Min-Energy, Balanced Knee, Compact-Span
    if len(sampled) >= 3:
        e_min, e_max = sampled[0]["energy_wh"], sampled[-1]["energy_wh"]
        s_min, s_max = sampled[-1]["span_m"], sampled[0]["span_m"]
        def _utopia_dist(pt):
            de = (pt["energy_wh"] - e_min) / max(e_max - e_min, 1e-9)
            ds = (pt["span_m"] - s_min) / max(s_max - s_min, 1e-9)
            return de * de + ds * ds
        knee_idx = min(range(len(sampled)), key=lambda i: _utopia_dist(sampled[i]))
        if knee_idx in (0, len(sampled) - 1):
            knee_idx = len(sampled) // 2
        selected_roles = [
            ("min_energy", sampled[0]),
            ("balanced_knee", sampled[knee_idx]),
            ("compact_span", sampled[-1]),
        ]
    else:
        selected_roles = [(f"pareto_{i+1}", pt) for i, pt in enumerate(sampled)]

    top_candidates = [{**pt, "role": role} for role, pt in selected_roles]
    nominal = top_candidates[min(1, len(top_candidates) - 1)]
    sens = analytical_sensitivity({
        "altitude_m": study["altitude_m"],
        "speed_m_s": speed_m_s,
        "duration_s": duration_s,
        "payload_mass_kg": payload_kg,
        "oswald_e": oswald_e,
        "propulsive_efficiency": eta_p,
        "reserve_fraction": reserve,
        "aspect_ratio": nominal["aspect_ratio"],
        "wing_loading_pa": nominal["wing_loading_pa"],
        "cd0": float(cd0),
        "empty_weight_fraction": we_frac,
        "battery_specific_energy_wh_kg": e_batt,
    })

    # Identify assumptions whose +/-10% perturbation exceeds the energy gap between Top 2 candidates
    energy_gap_rel = 0.0
    if len(top_candidates) >= 2:
        e0, e1 = top_candidates[0]["energy_wh"], top_candidates[1]["energy_wh"]
        energy_gap_rel = abs(e1 - e0) / max(e0, 1e-9)
    rank_flip_assumptions = [
        {
            "variable": row["variable"],
            "elasticity_energy": round(row["elasticity_energy"], 4),
            "impact_per_10pct": round(abs(row["elasticity_energy"]) * 0.10, 4),
            "can_flip_top2_rank": abs(row["elasticity_energy"]) * 0.10 >= max(energy_gap_rel, 0.01),
        }
        for row in sens["ranked_sensitivities"]
    ]

    return {
        "status": "pass",
        "method": "AeroSandbox bounded 2D Pareto + CasADi reverse-mode AD",
        "aerosandbox_version": asb.__version__,
        "objectives": ["minimize_energy_wh", "minimize_span_m"],
        "bounds": {"aspect_ratio": [ar_lo, ar_hi], "wing_loading_pa": [ws_lo, ws_hi]},
        "cd0_used": float(cd0),
        "assumption_source": study["assumption_source"],
        "feasible_grid_count": len(feasible_pts),
        "pareto_front": sampled,
        "top_candidates": top_candidates,
        "sensitivity": sens,
        "rank_flip_assumptions": rank_flip_assumptions,
        "priors": source_cards(),
    }
