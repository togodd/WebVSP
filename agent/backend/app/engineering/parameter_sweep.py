"""2-variable conceptual parameter sweep & carpet-plot grid generator (Phase A · C1).

Reuses the exact ISA atmosphere, propulsion altitude lapse, and Breguet/battery/eVTOL
sizing closure equations from `atmosphere.py` and `sizing_ad.py` over an N x M grid.
"""
from __future__ import annotations

from math import exp, isfinite, pi, sqrt
from typing import Any

from .atmosphere import RHO0, propulsion_lapse
from .fidelity import fidelity_card
from .sizing import G, _flight
from .sizing_ad import _effective_tsfc_kg_n_hr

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

    flight = _flight(altitude_m, speed_m_s)
    rho = float(flight.atmosphere.density())
    q = float(flight.dynamic_pressure())
    mach = float(flight.mach())
    if not isfinite(q) or q <= 1e-6 or ar <= 0.1 or ws <= 1.0 or oswald_e <= 0.05:
        return _empty_cell("non_physical_point", mach)

    cl = ws / q
    k = 1.0 / (pi * ar * oswald_e)
    cd = cd0 + cd_wave + k * cl * cl
    if not isfinite(cl) or not isfinite(cd) or cd <= 1e-9 or cl <= 1e-9:
        return _empty_cell("non_finite_aero", mach)
    ld = cl / cd
    tw_req = cd / cl
    if not isfinite(ld) or ld <= 1e-9 or not isfinite(tw_req):
        return _empty_cell("non_finite_aero", mach)

    sigma = max(0.05, rho / RHO0)
    hp_ratio = float(params["hybrid_power_ratio"]) if params.get("hybrid_power_ratio") is not None else 0.25
    lapse = propulsion_lapse(prop_type, engine_type, sigma, hybrid_power_ratio=hp_ratio)
    tw_avail_alt = tw_avail * max(0.05, lapse)

    if prop_type == "fuel":
        tsfc_eff, _ = _effective_tsfc_kg_n_hr(params, speed_m_s, eta_p)
        c_t_s = tsfc_eff / 3600.0
        f_prop = (1.0 - exp(-c_t_s * G * duration_s / ld)) / (1.0 - reserve)
    elif prop_type == "hybrid":
        hp = min(max(hp_ratio, 0.0), 0.95)
        tsfc_eff, _ = _effective_tsfc_kg_n_hr(params, speed_m_s, eta_p)
        c_t_s = tsfc_eff / 3600.0
        f_fuel = (1.0 - exp(-c_t_s * G * duration_s * (1.0 - hp) / ld)) / (1.0 - reserve)
        e_batt = float(params["battery_specific_energy_wh_kg"]) if params.get("battery_specific_energy_wh_kg") is not None else 220.0
        eta_elec = eta_p * 0.90
        f_batt = ((G * speed_m_s * duration_s * hp) / (eta_elec * ld * 3600.0 * (1.0 - reserve))) / e_batt
        f_prop = f_fuel + f_batt
    elif prop_type == "unpowered":
        f_prop = 0.0
    elif prop_type == "evtol":
        e_batt = float(params["battery_specific_energy_wh_kg"]) if params.get("battery_specific_energy_wh_kg") is not None else 220.0
        h_dur = float(params["hover_duration_s"]) if params.get("hover_duration_s") is not None else 120.0
        h_dl = float(params["hover_disk_loading_pa"]) if params.get("hover_disk_loading_pa") is not None else 450.0
        h_fm = float(params["figure_of_merit"]) if params.get("figure_of_merit") is not None else 0.72
        h_eta = float(params["hover_drivetrain_efficiency"]) if params.get("hover_drivetrain_efficiency") is not None else 0.85
        e_cruise = (G * speed_m_s * duration_s) / (eta_p * ld * 3600.0)
        e_hover = (G / h_fm) * sqrt(h_dl / (2.0 * rho)) / h_eta * h_dur / 3600.0
        f_prop = ((e_cruise + e_hover) / (1.0 - reserve)) / e_batt
    else:
        e_batt = float(params["battery_specific_energy_wh_kg"]) if params.get("battery_specific_energy_wh_kg") is not None else 220.0
        e_per_kg = (G * speed_m_s * duration_s) / (eta_p * ld * 3600.0 * (1.0 - reserve))
        f_prop = e_per_kg / e_batt

    if not isfinite(f_prop):
        return _empty_cell("non_finite_propulsion", mach)

    denom = 1.0 - we_frac - f_prop
    stall_ok = cl <= cl_max
    thrust_ok = True if prop_type == "unpowered" else (tw_req <= tw_avail_alt)
    closure_ok = denom >= 0.05
    feasible = stall_ok and thrust_ok and closure_ok
    mtow_kg = (payload_kg / denom) if closure_ok else None
    if mtow_kg is not None and not isfinite(mtow_kg):
        mtow_kg = None
        closure_ok = False
        feasible = False
    energy_mass_kg = (mtow_kg * f_prop) if (mtow_kg is not None and isfinite(mtow_kg)) else None
    sref_m2 = ((mtow_kg * G) / ws) if mtow_kg is not None else None
    span_m = sqrt(ar * sref_m2) if (sref_m2 is not None and sref_m2 > 0) else None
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
        "sref_m2": round(sref_m2, 4) if (sref_m2 is not None and isfinite(sref_m2)) else None,
        "span_m": round(span_m, 4) if (span_m is not None and isfinite(span_m)) else None,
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
