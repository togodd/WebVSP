"""2-variable conceptual parameter sweep & carpet-plot grid generator (Phase A · C1).

Delegates ISA atmosphere, altitude lapse, and multi-propulsion sizing closure
to the single-source `atmosphere.py` and `sizing_core.py` kernels.
"""
from __future__ import annotations

from math import isfinite
from typing import Any

from .atmosphere import effective_tsfc_kg_n_hr, flight_point
from .fidelity import fidelity_card
from .sizing_core import (
    DEFAULT_BATTERY_WH_KG,
    effective_tw_available,
    evaluate_sizing_closure,
    resolve_hover_params,
    resolve_hybrid_power_ratio,
)

SWEEPABLE_PARAMS = (
    "aspect_ratio",
    "wing_loading_pa",
    "cd0",
    "oswald_e",
    "speed_m_s",
    "altitude_m",
    "battery_specific_energy_wh_kg",
    "empty_weight_fraction",
)


def _linspace(lo: float, hi: float, steps: int) -> list[float]:
    if steps <= 1:
        return [float(lo)]
    span = float(hi) - float(lo)
    return [round(float(lo) + span * i / (steps - 1), 6) for i in range(steps)]


def _empty_cell(reason: str, mach: float | None = None) -> dict[str, Any]:
    return {
        "feasible": False,
        "stall_ok": False,
        "thrust_ok": False,
        "closure_ok": False,
        "mtow_kg": None,
        "energy_mass_kg": None,
        "ld_cruise": None,
        "tw_required": None,
        "cl_cruise": None,
        "sref_m2": None,
        "span_m": None,
        "sink_rate_m_s": None,
        "mach": round(mach, 4) if (mach is not None and isfinite(mach)) else None,
        "reason": reason,
    }


def _evaluate_point(params: dict[str, Any]) -> dict[str, Any]:
    prop_type = str(params.get("propulsion_type") or "electric")
    engine_type = params.get("engine_type")
    ar = float(params["aspect_ratio"])
    ws = float(params["wing_loading_pa"])
    cd0 = float(params["cd0"])
    cd_wave = float(params.get("cd_wave") or 0.0)
    oswald_e = float(params["oswald_e"])
    cl_max = float(params["cl_max"])
    tw_avail = float(params["thrust_weight_available"])
    we_frac = float(params["empty_weight_fraction"])
    eta_p = float(params["propulsive_efficiency"])
    reserve = float(params["reserve_fraction"])
    payload_kg = float(params["payload_mass_kg"])
    duration_s = float(params["duration_s"])
    speed_m_s = float(params["speed_m_s"])
    altitude_m = float(params["altitude_m"])

    flight = flight_point(altitude_m, speed_m_s)
    rho = flight.rho_kg_m3
    q = flight.dynamic_pressure_pa
    mach = flight.mach
    if not isfinite(q) or q <= 1e-6 or ar <= 0.1 or ws <= 1.0 or oswald_e <= 0.05:
        return _empty_cell("non_physical_point", mach)

    hp_ratio = resolve_hybrid_power_ratio(params)
    tw_avail_alt, _ = effective_tw_available(
        tw_avail, prop_type, engine_type, rho, hybrid_power_ratio=hp_ratio
    )
    tsfc_eff, _ = effective_tsfc_kg_n_hr(params, speed_m_s, eta_p)
    e_batt = (
        float(params["battery_specific_energy_wh_kg"])
        if params.get("battery_specific_energy_wh_kg") is not None
        else DEFAULT_BATTERY_WH_KG
    )
    hv = resolve_hover_params(params)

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
    if res.ld is None or res.tw_required is None or res.f_prop is None or res.denom is None:
        return _empty_cell("non_finite_aero", mach)
    cl, cd, ld, tw_req, f_prop, denom = (
        float(res.cl), float(res.cd), float(res.ld), float(res.tw_required), float(res.f_prop), float(res.denom)
    )
    if not all(isfinite(v) for v in (cl, cd, ld, tw_req)) or cd <= 1e-9 or cl <= 1e-9 or ld <= 1e-9:
        return _empty_cell("non_finite_aero", mach)
    if not isfinite(f_prop):
        return _empty_cell("non_finite_propulsion", mach)

    stall_ok = cl <= cl_max
    hover_ok = True
    if (
        prop_type == "evtol"
        and hv.power_weight_available_w_n is not None
        and res.hover_power_w_n is not None
    ):
        hover_ok = res.hover_power_w_n <= hv.power_weight_available_w_n
    thrust_ok = True if prop_type == "unpowered" else ((tw_req <= tw_avail_alt) and hover_ok)
    closure_ok = denom >= 0.05
    feasible = stall_ok and thrust_ok and closure_ok
    mtow_kg = float(res.mtow) if (closure_ok and res.mtow is not None and isfinite(float(res.mtow))) else None
    if closure_ok and mtow_kg is None:
        closure_ok = False
        feasible = False
    energy_mass_kg = (mtow_kg * f_prop) if (mtow_kg is not None and isfinite(mtow_kg)) else None
    sref_m2 = float(res.sref) if (mtow_kg is not None and res.sref is not None and isfinite(float(res.sref))) else None
    span_m = float(res.span) if (mtow_kg is not None and res.span is not None and isfinite(float(res.span))) else None
    sink_rate_m_s = (speed_m_s / ld) if prop_type == "unpowered" else None

    return {
        "feasible": feasible,
        "stall_ok": stall_ok,
        "thrust_ok": thrust_ok,
        "closure_ok": closure_ok,
        "mtow_kg": round(mtow_kg, 4) if mtow_kg is not None else None,
        "energy_mass_kg": round(energy_mass_kg, 4) if (energy_mass_kg is not None and isfinite(energy_mass_kg)) else None,
        "ld_cruise": round(ld, 4),
        "tw_required": round(tw_req, 5),
        "cl_cruise": round(cl, 4),
        "sref_m2": round(sref_m2, 4) if sref_m2 is not None else None,
        "span_m": round(span_m, 4) if span_m is not None else None,
        "sink_rate_m_s": round(sink_rate_m_s, 4) if (sink_rate_m_s is not None and isfinite(sink_rate_m_s)) else None,
        "mach": round(mach, 4) if isfinite(mach) else None,
    }


def run_parameter_sweep(spec: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a 2-variable conceptual sizing sweep for carpet-plot rendering."""
    x_param = str(spec["x_param"])
    y_param = str(spec["y_param"])
    if x_param not in SWEEPABLE_PARAMS or y_param not in SWEEPABLE_PARAMS or x_param == y_param:
        raise ValueError("x_param and y_param must be two distinct sweepable design parameters")

    x_values = _linspace(float(spec["x_min"]), float(spec["x_max"]), int(spec.get("x_steps") or 6))
    y_values = _linspace(float(spec["y_min"]), float(spec["y_max"]), int(spec.get("y_steps") or 6))
    prop_type = str(spec.get("propulsion_type") or "electric")
    cd_wave = float(spec.get("cd_wave") or 0.0)

    grid: list[list[dict[str, Any]]] = []
    feasible_points: list[dict[str, Any]] = []
    max_mach = 0.0
    for y_val in y_values:
        row: list[dict[str, Any]] = []
        for x_val in x_values:
            pt_params = dict(spec)
            pt_params[x_param] = x_val
            pt_params[y_param] = y_val
            ev = _evaluate_point(pt_params)
            cell = {"x": x_val, "y": y_val, **ev}
            if isinstance(cell.get("mach"), (int, float)):
                max_mach = max(max_mach, float(cell["mach"]))
            row.append(cell)
            if cell["feasible"] and cell["mtow_kg"] is not None:
                feasible_points.append(cell)
        grid.append(row)

    warnings: list[str] = []
    if max_mach >= 0.7 and cd_wave <= 0.0:
        warnings.append(
            f"Sweep reaches Mach {max_mach:.2f} >= 0.70 with cd_wave=0; compressibility/wave drag is not modeled unless cd_wave is supplied."
        )

    if feasible_points:
        if prop_type == "unpowered":
            best_point = min(
                feasible_points,
                key=lambda c: (
                    c["sink_rate_m_s"] if c.get("sink_rate_m_s") is not None else float("inf"),
                    -(c["ld_cruise"] if c.get("ld_cruise") is not None else 0.0),
                ),
            )
        else:
            best_point = min(feasible_points, key=lambda c: c["mtow_kg"])
    else:
        best_point = None

    total_pts = len(x_values) * len(y_values)
    return {
        "status": "pass" if feasible_points else "infeasible",
        "method": "2D conceptual sizing carpet sweep (ISA 1976 + Raymer/Breguet/momentum closure)",
        "propulsion_type": prop_type,
        "engine_type": spec.get("engine_type"),
        "x_param": x_param,
        "y_param": y_param,
        "x_values": x_values,
        "y_values": y_values,
        "grid": grid,
        "feasible_count": len(feasible_points),
        "total_count": total_pts,
        "best_point": best_point,
        "warnings": warnings,
        "fidelity": fidelity_card("parameter_sweep"),
    }
