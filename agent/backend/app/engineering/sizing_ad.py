"""CasADi reverse-mode automatic differentiation sensitivities & elasticities for conceptual sizing."""
from __future__ import annotations

from math import isfinite, pi, sqrt
from typing import Any

import aerosandbox as asb
import casadi as ca

from .sizing import G, _flight, source_cards


def _effective_tsfc_kg_n_hr(
    params: dict[str, Any], speed_m_s: float, propulsive_efficiency: float
) -> tuple[float, bool]:
    """Return (equivalent tsfc [kg/(N*hr)], uses_bsfc) consistent with sizing.py."""
    engine_type = (params.get("engine_type") or "").strip().lower()
    bsfc = params.get("bsfc_kg_kw_hr")
    tsfc = params.get("tsfc_kg_n_hr")
    if engine_type == "jet":
        return float(tsfc if tsfc is not None else 0.07), False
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
    hover_drivetrain_efficiency: float = 0.85,
    hybrid_power_ratio: float = 0.25,
    battery_specific_energy_wh_kg: float = 220.0,
):
    """Build exact CasADi symbolic sizing graph for electric, fuel, eVTOL, hybrid, or unpowered reverse-mode AD."""
    ar = ca.SX.sym("aspect_ratio")
    ws = ca.SX.sym("wing_loading_pa")
    cd0 = ca.SX.sym("cd0")
    we_frac = ca.SX.sym("empty_weight_fraction")
    driver5 = ca.SX.sym("propulsion_driver")
    x = ca.vertcat(ar, ws, cd0, we_frac, driver5)

    q = 0.5 * rho * speed_m_s * speed_m_s
    e_sym = driver5 if propulsion_type == "unpowered" else oswald_e
    k = 1.0 / (pi * ar * e_sym)
    cl = ws / q
    cd = cd0 + cd_wave + k * cl * cl
    ld = cl / cd

    f_fuel_sym = ca.SX(0.0)
    f_batt_sym = ca.SX(0.0)
    if propulsion_type == "fuel":
        tsfc_eff = (driver5 * speed_m_s / (1000.0 * propulsive_efficiency)) if uses_bsfc else driver5
        c_t_s = tsfc_eff / 3600.0
        f_fuel_cruise = 1.0 - ca.exp(-c_t_s * G * duration_s / ld)
        f_fuel_sym = f_fuel_cruise / (1.0 - reserve_fraction)
        f_prop = f_fuel_sym
        denom = 1.0 - we_frac - f_prop
        mtow = payload_mass_kg / denom
        objective_val = mtow * f_prop
        m0_ref = ca.SX.sym("m0_ref")
        f_avail = (1.0 - we_frac - payload_mass_kg / m0_ref) * (1.0 - reserve_fraction)
        range_km = (speed_m_s * ld / (G * c_t_s)) * ca.log(1.0 / ca.fmax(1.0 - f_avail, 1e-4)) / 1000.0
    elif propulsion_type == "hybrid":
        hp = min(max(float(hybrid_power_ratio), 0.0), 0.95)
        tsfc_eff = (driver5 * speed_m_s / (1000.0 * propulsive_efficiency)) if uses_bsfc else driver5
        c_t_s = tsfc_eff / 3600.0
        f_fuel_sym = (1.0 - ca.exp(-c_t_s * G * duration_s * (1.0 - hp) / ld)) / (1.0 - reserve_fraction)
        eta_elec = propulsive_efficiency * 0.90
        e_elec_per_kg = (G * speed_m_s * duration_s * hp) / (eta_elec * ld * 3600.0 * (1.0 - reserve_fraction))
        f_batt_sym = e_elec_per_kg / max(float(battery_specific_energy_wh_kg), 20.0)
        f_prop = f_fuel_sym + f_batt_sym
        denom = 1.0 - we_frac - f_prop
        mtow = payload_mass_kg / denom
        objective_val = mtow * f_fuel_sym
        m0_ref = ca.SX.sym("m0_ref")
        f_fuel_avail = ca.fmax((1.0 - we_frac - payload_mass_kg / m0_ref - f_batt_sym) * (1.0 - reserve_fraction), 1e-4)
        r_elec_km = (3.6 * eta_elec * ld * f_batt_sym * max(float(battery_specific_energy_wh_kg), 20.0) * (1.0 - reserve_fraction)) / G
        r_fuel_km = (speed_m_s * ld / (G * ca.fmax(c_t_s, 1e-9))) * ca.log(1.0 / ca.fmax(1.0 - f_fuel_avail, 1e-4)) / 1000.0
        range_km = r_elec_km + r_fuel_km
    elif propulsion_type == "unpowered":
        f_prop = ca.SX(0.0)
        denom = 1.0 - we_frac
        mtow = payload_mass_kg / denom
        objective_val = speed_m_s / ld
        m0_ref = ca.SX.sym("m0_ref")
        range_km = ld * 1.0
    elif propulsion_type == "evtol":
        e_cruise = (G * speed_m_s * duration_s) / (propulsive_efficiency * ld * 3600.0)
        p_hover_per_kg = (G / figure_of_merit) * sqrt(hover_disk_loading_pa / (2.0 * rho)) / hover_drivetrain_efficiency
        e_hover = p_hover_per_kg * hover_duration_s / 3600.0
        e_per_kg = (e_cruise + e_hover) / (1.0 - reserve_fraction)
        f_batt_sym = e_per_kg / driver5
        f_prop = f_batt_sym
        denom = 1.0 - we_frac - f_prop
        mtow = payload_mass_kg / denom
        objective_val = mtow * e_per_kg
        m0_ref = ca.SX.sym("m0_ref")
        f_batt_avail = 1.0 - we_frac - payload_mass_kg / m0_ref
        e_cruise_avail = ca.fmax(f_batt_avail * driver5 * (1.0 - reserve_fraction) - e_hover, 1e-3)
        range_km = (3.6 * propulsive_efficiency * ld * e_cruise_avail) / G
    else:
        e_per_kg = (G * speed_m_s * duration_s) / (propulsive_efficiency * ld * 3600.0 * (1.0 - reserve_fraction))
        f_batt_sym = e_per_kg / driver5
        f_prop = f_batt_sym
        denom = 1.0 - we_frac - f_prop
        mtow = payload_mass_kg / denom
        objective_val = mtow * e_per_kg
        m0_ref = ca.SX.sym("m0_ref")
        f_batt_avail = 1.0 - we_frac - payload_mass_kg / m0_ref
        range_km = (3.6 * propulsive_efficiency * ld * f_batt_avail * driver5 * (1.0 - reserve_fraction)) / G

    fn_vals = ca.Function("sizing_vals", [x], [mtow, objective_val, cl, cd, ld, f_prop, denom, f_fuel_sym, f_batt_sym])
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
    if prop_type in {"fuel", "hybrid"}:
        if uses_bsfc:
            driver5_name, driver5_unit, driver5_val = (
                "bsfc_kg_kw_hr", "kg/(kW*hr)", float(params.get("bsfc_kg_kw_hr") or 0.30)
            )
        else:
            driver5_name, driver5_unit, driver5_val = ("tsfc_kg_n_hr", "kg/(N*hr)", tsfc_eff)
    elif prop_type == "unpowered":
        driver5_name, driver5_unit, driver5_val = ("oswald_e", "1", float(params["oswald_e"]))
    else:
        driver5_name, driver5_unit, driver5_val = (
            "battery_specific_energy_wh_kg", "Wh/kg", float(params["battery_specific_energy_wh_kg"])
        )
    obj_unit = "kg" if prop_type in {"fuel", "hybrid"} else ("m/s" if prop_type == "unpowered" else "Wh")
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
        hover_drivetrain_efficiency=float(params.get("hover_drivetrain_efficiency") or 0.85),
        hybrid_power_ratio=float(params.get("hybrid_power_ratio") if params.get("hybrid_power_ratio") is not None else 0.25),
        battery_specific_energy_wh_kg=float(params.get("battery_specific_energy_wh_kg") or 220.0),
    )
    x0 = [float(params["aspect_ratio"]), float(params["wing_loading_pa"]),
          float(params["cd0"]), float(params["empty_weight_fraction"]), driver5_val]
    mtow, obj_val, cl, cd, ld, f_prop, denom, f_fuel_v, f_batt_v = [float(v) for v in fn_vals(x0)]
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
        row = {
            "variable": name, "unit": unit, "value": xv,
            "d_mtow_dx": g_mtow[idx],
            "d_objective_dx": g_obj[idx], "objective_unit": obj_unit,
            "d_range_km_dx": g_range[idx],
            "elasticity_mtow": (xv / mtow) * g_mtow[idx],
            "elasticity_energy": (xv / obj_val) * g_obj[idx] if abs(obj_val) > 1e-12 else 0.0,
            "elasticity_range": (xv / range_km) * g_range[idx] if range_km > 0 else 0.0,
        }
        if prop_type in {"electric", "evtol"}:
            row["d_energy_wh_dx"] = g_obj[idx]
        elif prop_type in {"fuel", "hybrid"}:
            row["d_fuel_kg_dx"] = g_obj[idx]
        rows.append(row)
    rows.sort(key=lambda r: abs(r["elasticity_energy"]), reverse=True)
    dp = {
        "mtow_kg": mtow,
        "objective_value": obj_val,
        "objective_unit": obj_unit,
        "range_km": range_km, "cl": cl, "cd": cd, "ld": ld,
        "propulsion_mass_fraction": f_prop,
        "sref_m2": (mtow * G) / params["wing_loading_pa"],
        "span_m": sqrt(params["aspect_ratio"] * (mtow * G) / params["wing_loading_pa"]),
    }
    if prop_type in {"electric", "evtol"}:
        dp["energy_wh"] = obj_val
        dp["battery_mass_fraction"] = f_batt_v
    elif prop_type == "fuel":
        dp["fuel_mass_kg"] = obj_val
        dp["fuel_mass_fraction"] = f_fuel_v
    elif prop_type == "hybrid":
        dp["fuel_mass_kg"] = obj_val
        dp["fuel_mass_fraction"] = f_fuel_v
        dp["battery_mass_fraction"] = f_batt_v
    elif prop_type == "unpowered":
        dp["sink_rate_m_s"] = obj_val
    return {
        "method": f"AeroSandbox + CasADi reverse-mode AD ({prop_type})",
        "propulsion_type": prop_type,
        "objective_unit": obj_unit,
        "aerosandbox_version": asb.__version__,
        "design_point": dp,
        "ranked_sensitivities": rows,
        "priors": source_cards(),
    }
