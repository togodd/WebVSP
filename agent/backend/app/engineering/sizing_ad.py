"""CasADi reverse-mode automatic differentiation sensitivities & elasticities for conceptual sizing.

Delegates all sizing physics to the single-source `sizing_core.evaluate_sizing_closure` kernel.
"""
from __future__ import annotations

from math import isfinite, sqrt
from typing import Any

import aerosandbox as asb
import casadi as ca

from .atmosphere import (
    DEFAULT_HYBRID_POWER_RATIO,
    G0,
    effective_tsfc_kg_n_hr,
    flight_point,
)
from .sizing import source_cards
from .sizing_core import (
    DEFAULT_BATTERY_WH_KG,
    DEFAULT_FIGURE_OF_MERIT,
    DEFAULT_HOVER_DISK_LOADING_PA,
    DEFAULT_HOVER_DRIVETRAIN_EFF,
    DEFAULT_HOVER_DURATION_S,
    HoverParams,
    evaluate_sizing_closure,
    resolve_hover_params,
    resolve_hybrid_power_ratio,
)

# Re-export canonical TSFC converter for backwards-compatible internal imports.
_effective_tsfc_kg_n_hr = effective_tsfc_kg_n_hr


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
    hover_duration_s: float = DEFAULT_HOVER_DURATION_S,
    hover_disk_loading_pa: float = DEFAULT_HOVER_DISK_LOADING_PA,
    figure_of_merit: float = DEFAULT_FIGURE_OF_MERIT,
    hover_drivetrain_efficiency: float = DEFAULT_HOVER_DRIVETRAIN_EFF,
    hybrid_power_ratio: float = DEFAULT_HYBRID_POWER_RATIO,
    battery_specific_energy_wh_kg: float = DEFAULT_BATTERY_WH_KG,
    shroud_augmentation: float = 1.0,
):
    """Build exact CasADi symbolic sizing graph via `sizing_core.evaluate_sizing_closure`."""
    ar = ca.SX.sym("aspect_ratio")
    ws = ca.SX.sym("wing_loading_pa")
    cd0 = ca.SX.sym("cd0")
    we_frac = ca.SX.sym("empty_weight_fraction")
    driver5 = ca.SX.sym("propulsion_driver")
    x = ca.vertcat(ar, ws, cd0, we_frac, driver5)
    m0_ref = ca.SX.sym("m0_ref")

    q = 0.5 * rho * speed_m_s * speed_m_s
    e_sym: Any = driver5 if propulsion_type == "unpowered" else oswald_e
    if propulsion_type in {"fuel", "hybrid"}:
        tsfc_sym: Any = (driver5 * speed_m_s / (1000.0 * propulsive_efficiency)) if uses_bsfc else driver5
        batt_sym: Any = float(battery_specific_energy_wh_kg)
    elif propulsion_type in {"electric", "evtol"}:
        tsfc_sym = tsfc_kg_n_hr
        batt_sym = driver5
    else:
        tsfc_sym = tsfc_kg_n_hr
        batt_sym = float(battery_specific_energy_wh_kg)

    res = evaluate_sizing_closure(
        propulsion_type=propulsion_type,
        ar=ar,
        ws=ws,
        cd0=cd0,
        we_frac=we_frac,
        rho_kg_m3=rho,
        q_pa=q,
        speed_m_s=speed_m_s,
        duration_s=duration_s,
        payload_mass_kg=payload_mass_kg,
        oswald_e=e_sym,
        propulsive_efficiency=propulsive_efficiency,
        reserve_fraction=reserve_fraction,
        cd_wave=cd_wave,
        tsfc_eff_kg_n_hr=tsfc_sym,
        battery_wh_kg=batt_sym,
        hybrid_power_ratio=hybrid_power_ratio,
        hover=HoverParams(
            duration_s=hover_duration_s,
            disk_loading_pa=hover_disk_loading_pa,
            figure_of_merit=figure_of_merit,
            drivetrain_efficiency=hover_drivetrain_efficiency,
            shroud_augmentation=shroud_augmentation,
        ),
        m0_ref=m0_ref,
    )

    fn_vals = ca.Function(
        "sizing_vals",
        [x],
        [res.mtow, res.objective_val, res.cl, res.cd, res.ld, res.f_prop, res.denom, res.f_fuel, res.f_batt],
    )
    fn_grad_mtow = ca.Function("grad_mtow", [x], [ca.gradient(res.mtow, x)])
    fn_grad_obj = ca.Function("grad_obj", [x], [ca.gradient(res.objective_val, x)])
    fn_range = ca.Function("sizing_range", [x, m0_ref], [res.range_km])
    fn_grad_range = ca.Function("grad_range", [x, m0_ref], [ca.gradient(res.range_km, x)])
    return fn_vals, fn_grad_mtow, fn_grad_obj, fn_range, fn_grad_range


def analytical_sensitivity(params: dict[str, Any]) -> dict[str, Any]:
    """Compute exact CasADi reverse-mode AD partial derivatives & elasticities at the nominal point."""
    prop_type = params.get("propulsion_type") or "electric"
    flight = flight_point(params["altitude_m"], params["speed_m_s"])
    rho = flight.rho_kg_m3
    cd_wave = float(params.get("cd_wave") or 0.0)
    tsfc_eff, uses_bsfc = effective_tsfc_kg_n_hr(
        params, float(params["speed_m_s"]), float(params["propulsive_efficiency"])
    )
    if prop_type in {"fuel", "hybrid"}:
        if uses_bsfc:
            bsfc_val = float(params["bsfc_kg_kw_hr"]) if params.get("bsfc_kg_kw_hr") is not None else 0.30
            driver5_name, driver5_unit, driver5_val = ("bsfc_kg_kw_hr", "kg/(kW*hr)", bsfc_val)
        else:
            driver5_name, driver5_unit, driver5_val = ("tsfc_kg_n_hr", "kg/(N*hr)", tsfc_eff)
    elif prop_type == "unpowered":
        driver5_name, driver5_unit, driver5_val = ("oswald_e", "1", float(params["oswald_e"]))
    else:
        driver5_name, driver5_unit, driver5_val = (
            "battery_specific_energy_wh_kg", "Wh/kg", float(params["battery_specific_energy_wh_kg"])
        )
    obj_unit = "kg" if prop_type in {"fuel", "hybrid"} else ("m/s" if prop_type == "unpowered" else "Wh")
    hv = resolve_hover_params(params)
    hp_ratio = resolve_hybrid_power_ratio(params)
    batt_wh_kg = (
        float(params["battery_specific_energy_wh_kg"])
        if params.get("battery_specific_energy_wh_kg") is not None
        else DEFAULT_BATTERY_WH_KG
    )
    fn_vals, fn_g_mtow, fn_g_obj, fn_range, fn_g_range = _build_ad_sizing_model(
        propulsion_type=prop_type,
        rho=rho,
        speed_m_s=params["speed_m_s"],
        duration_s=params["duration_s"],
        payload_mass_kg=params["payload_mass_kg"],
        oswald_e=params["oswald_e"],
        propulsive_efficiency=params["propulsive_efficiency"],
        reserve_fraction=params["reserve_fraction"],
        cd_wave=cd_wave,
        tsfc_kg_n_hr=tsfc_eff,
        uses_bsfc=uses_bsfc,
        hover_duration_s=hv.duration_s,
        hover_disk_loading_pa=hv.disk_loading_pa,
        figure_of_merit=hv.figure_of_merit,
        hover_drivetrain_efficiency=hv.drivetrain_efficiency,
        hybrid_power_ratio=hp_ratio,
        battery_specific_energy_wh_kg=batt_wh_kg,
        shroud_augmentation=hv.shroud_augmentation,
    )
    x0 = [
        float(params["aspect_ratio"]),
        float(params["wing_loading_pa"]),
        float(params["cd0"]),
        float(params["empty_weight_fraction"]),
        driver5_val,
    ]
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
    dp: dict[str, Any] = {
        "mtow_kg": mtow,
        "objective_value": obj_val,
        "objective_unit": obj_unit,
        "range_km": range_km, "cl": cl, "cd": cd, "ld": ld,
        "propulsion_mass_fraction": f_prop,
        "sref_m2": (mtow * G0) / params["wing_loading_pa"],
        "span_m": sqrt(params["aspect_ratio"] * (mtow * G0) / params["wing_loading_pa"]),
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
