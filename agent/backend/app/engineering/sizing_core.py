"""Single-source multi-propulsion conceptual sizing closure kernel.

Evaluates identical Breguet / battery / hybrid / eVTOL / unpowered mass-fraction
equations seamlessly across:
  1. Plain Python floats (`parameter_sweep.py`)
  2. CasADi `SX` symbolic graphs (`sizing_ad.py` reverse-mode AD)
  3. AeroSandbox `asb.Opti` `MX` decision variables (`sizing_opti.py` IPOPT NLP)
"""
from __future__ import annotations

from dataclasses import dataclass
from math import exp as _m_exp
from math import isfinite as _m_isfinite
from math import log as _m_log
from math import pi
from math import sqrt as _m_sqrt
from typing import Any

import casadi as ca

from .atmosphere import (
    DEFAULT_HYBRID_POWER_RATIO,
    G0,
    RHO0,
    hover_power_per_weight_w_n,
    propulsion_lapse,
)

DEFAULT_BATTERY_WH_KG = 220.0
DEFAULT_HOVER_DURATION_S = 120.0
DEFAULT_HOVER_DISK_LOADING_PA = 450.0
DEFAULT_FIGURE_OF_MERIT = 0.72
DEFAULT_HOVER_DRIVETRAIN_EFF = 0.85


@dataclass(frozen=True, slots=True)
class HoverParams:
    """Normalized hover propulsion parameters shared by IPOPT, AD, and sweeps."""

    duration_s: float
    disk_loading_pa: float
    figure_of_merit: float
    drivetrain_efficiency: float
    shroud_augmentation: float = 1.0
    power_weight_available_w_n: float | None = None


@dataclass(frozen=True, slots=True)
class SizingClosureResult:
    """Single-point sizing closure outputs (scalar floats or CasADi symbolic expressions)."""

    cl: Any
    k_induced: Any
    cd: Any
    ld: Any
    tw_required: Any
    f_fuel: Any
    f_batt: Any
    f_prop: Any
    denom: Any
    mtow: Any
    objective_val: Any
    objective_unit: str
    sref: Any
    span: Any
    hover_power_w_n: float | None
    range_km: Any = None


def _symbolic_zero(*vals: Any) -> Any:
    if any(isinstance(v, ca.SX) for v in vals):
        return ca.SX(0.0)
    if any(isinstance(v, ca.MX) for v in vals):
        return ca.MX(0.0)
    return 0.0


def resolve_hover_params(params: dict[str, Any]) -> HoverParams:
    """Extract hover sizing parameters with canonical defaults."""
    pw = params.get("hover_power_weight_available_w_n")
    shroud = params.get("shroud_augmentation")
    return HoverParams(
        duration_s=float(params["hover_duration_s"]) if params.get("hover_duration_s") is not None else DEFAULT_HOVER_DURATION_S,
        disk_loading_pa=float(params["hover_disk_loading_pa"]) if params.get("hover_disk_loading_pa") is not None else DEFAULT_HOVER_DISK_LOADING_PA,
        figure_of_merit=float(params["figure_of_merit"]) if params.get("figure_of_merit") is not None else DEFAULT_FIGURE_OF_MERIT,
        drivetrain_efficiency=float(params["hover_drivetrain_efficiency"]) if params.get("hover_drivetrain_efficiency") is not None else DEFAULT_HOVER_DRIVETRAIN_EFF,
        shroud_augmentation=max(0.5, float(shroud)) if shroud is not None else 1.0,
        power_weight_available_w_n=float(pw) if pw is not None else None,
    )


def resolve_hybrid_power_ratio(params: dict[str, Any]) -> float:
    raw = params.get("hybrid_power_ratio")
    val = float(raw) if raw is not None else DEFAULT_HYBRID_POWER_RATIO
    return min(max(val, 0.0), 0.95)


def effective_tw_available(
    tw_avail_sl: float,
    propulsion_type: str,
    engine_type: str | None,
    rho_kg_m3: float,
    *,
    hybrid_power_ratio: float = DEFAULT_HYBRID_POWER_RATIO,
) -> tuple[float, float]:
    """Return `(tw_avail_at_altitude, lapse_factor)` using the unified ISA density ratio."""
    sigma = max(0.05, float(rho_kg_m3) / RHO0)
    lapse = propulsion_lapse(propulsion_type, engine_type, sigma, hybrid_power_ratio=hybrid_power_ratio)
    return float(tw_avail_sl) * max(0.05, lapse), lapse


def evaluate_sizing_closure(
    *,
    propulsion_type: str,
    ar: Any,
    ws: Any,
    cd0: Any,
    we_frac: Any,
    rho_kg_m3: float,
    q_pa: float,
    speed_m_s: float,
    duration_s: float,
    payload_mass_kg: float,
    oswald_e: Any,
    propulsive_efficiency: float,
    reserve_fraction: float,
    cd_wave: float = 0.0,
    tsfc_eff_kg_n_hr: Any = 0.07,
    battery_wh_kg: Any = DEFAULT_BATTERY_WH_KG,
    hybrid_power_ratio: float = DEFAULT_HYBRID_POWER_RATIO,
    hover: HoverParams | None = None,
    m0_ref: Any = None,
) -> SizingClosureResult:
    """Evaluate canonical 5-propulsion conceptual sizing closure on floats, `SX`, or `MX`.

    For numeric inputs, invalid aerodynamic points (`cl <= 1e-9` or `cd <= 1e-9`) or
    non-closing mass fractions (`denom <= 1e-9`) return `None` for uncomputable outputs
    rather than raising division/domain/overflow exceptions.
    """
    all_inputs = (ar, ws, cd0, we_frac, oswald_e, tsfc_eff_kg_n_hr, battery_wh_kg, m0_ref)
    sym = any(isinstance(v, (ca.SX, ca.MX, ca.DM)) for v in all_inputs)
    _exp = ca.exp if sym else _m_exp
    _sqrt = ca.sqrt if sym else _m_sqrt
    _log = ca.log if sym else _m_log
    _fmax = ca.fmax if sym else max
    zero = _symbolic_zero(*all_inputs)
    obj_unit = "kg" if propulsion_type in {"fuel", "hybrid"} else ("m/s" if propulsion_type == "unpowered" else "Wh")

    k_ind = 1.0 / (pi * ar * oswald_e)
    cl = ws / q_pa
    cd = cd0 + cd_wave + k_ind * cl * cl
    if not sym:
        if not (_m_isfinite(cl) and _m_isfinite(cd)) or cl <= 1e-9 or cd <= 1e-9:
            return SizingClosureResult(
                cl=cl, k_induced=k_ind, cd=cd, ld=None, tw_required=None,
                f_fuel=0.0, f_batt=0.0, f_prop=None, denom=None,
                mtow=None, objective_val=None, objective_unit=obj_unit,
                sref=None, span=None, hover_power_w_n=None, range_km=None,
            )
    ld = cl / cd
    tw_req = cd / cl

    f_fuel: Any = zero
    f_batt: Any = zero
    hover_pw_w_n: float | None = None
    e_per_kg: Any = None
    e_hover: float = 0.0
    c_t_s: Any = None
    eta_elec = float(propulsive_efficiency) * 0.90
    one_minus_res = 1.0 - float(reserve_fraction)

    if propulsion_type == "fuel":
        c_t_s = tsfc_eff_kg_n_hr / 3600.0
        f_fuel = (1.0 - _exp(-c_t_s * G0 * duration_s / ld)) / one_minus_res
        f_prop = f_fuel
    elif propulsion_type == "hybrid":
        hp = min(max(float(hybrid_power_ratio), 0.0), 0.95)
        c_t_s = tsfc_eff_kg_n_hr / 3600.0
        f_fuel = (1.0 - _exp(-c_t_s * G0 * duration_s * (1.0 - hp) / ld)) / one_minus_res
        e_elec_per_kg = (G0 * speed_m_s * duration_s * hp) / (eta_elec * ld * 3600.0 * one_minus_res)
        batt_safe = _fmax(battery_wh_kg, 20.0) if sym else max(float(battery_wh_kg), 20.0)
        f_batt = e_elec_per_kg / batt_safe
        f_prop = f_fuel + f_batt
    elif propulsion_type == "unpowered":
        f_prop = zero
    elif propulsion_type == "evtol":
        hv = hover or HoverParams(
            DEFAULT_HOVER_DURATION_S,
            DEFAULT_HOVER_DISK_LOADING_PA,
            DEFAULT_FIGURE_OF_MERIT,
            DEFAULT_HOVER_DRIVETRAIN_EFF,
        )
        hover_pw_w_n = hover_power_per_weight_w_n(
            hv.disk_loading_pa,
            rho_kg_m3,
            hv.figure_of_merit,
            drivetrain_efficiency=hv.drivetrain_efficiency,
            shroud_augmentation=hv.shroud_augmentation,
        )
        e_cruise = (G0 * speed_m_s * duration_s) / (propulsive_efficiency * ld * 3600.0)
        e_hover = (G0 * hover_pw_w_n) * hv.duration_s / 3600.0
        e_per_kg = (e_cruise + e_hover) / one_minus_res
        f_batt = e_per_kg / battery_wh_kg
        f_prop = f_batt
    else:
        e_per_kg = (G0 * speed_m_s * duration_s) / (propulsive_efficiency * ld * 3600.0 * one_minus_res)
        f_batt = e_per_kg / battery_wh_kg
        f_prop = f_batt

    denom = 1.0 - we_frac - f_prop
    numeric_closable = (
        not sym
        and isinstance(denom, (int, float))
        and _m_isfinite(denom)
        and denom > 1e-9
        and float(ws) > 0.0
        and float(ar) > 0.0
        and float(payload_mass_kg) >= 0.0
    )
    if sym or numeric_closable:
        mtow = payload_mass_kg / denom
        if propulsion_type == "fuel":
            obj_val = mtow * f_prop
        elif propulsion_type == "hybrid":
            obj_val = mtow * f_fuel
        elif propulsion_type == "unpowered":
            obj_val = speed_m_s / ld
        else:
            obj_val = mtow * e_per_kg
        sref = (mtow * G0) / ws
        span = _sqrt(ar * sref)
    else:
        mtow = None
        obj_val = (speed_m_s / ld) if propulsion_type == "unpowered" else None
        sref = None
        span = None

    range_km: Any = None
    if m0_ref is not None:
        if propulsion_type == "fuel":
            f_avail = (1.0 - we_frac - payload_mass_kg / m0_ref) * one_minus_res
            range_km = (speed_m_s * ld / (G0 * _fmax(c_t_s, 1e-9))) * _log(1.0 / _fmax(1.0 - f_avail, 1e-4)) / 1000.0
        elif propulsion_type == "hybrid":
            f_fuel_avail = _fmax((1.0 - we_frac - payload_mass_kg / m0_ref - f_batt) * one_minus_res, 1e-4)
            batt_safe = _fmax(battery_wh_kg, 20.0) if sym else max(float(battery_wh_kg), 20.0)
            r_elec_km = (3.6 * eta_elec * ld * f_batt * batt_safe * one_minus_res) / G0
            r_fuel_km = (speed_m_s * ld / (G0 * _fmax(c_t_s, 1e-9))) * _log(1.0 / _fmax(1.0 - f_fuel_avail, 1e-4)) / 1000.0
            range_km = r_elec_km + r_fuel_km
        elif propulsion_type == "unpowered":
            range_km = ld * 1.0
        elif propulsion_type == "evtol":
            f_batt_avail = 1.0 - we_frac - payload_mass_kg / m0_ref
            e_cruise_avail = _fmax(f_batt_avail * battery_wh_kg * one_minus_res - e_hover, 1e-3)
            range_km = (3.6 * propulsive_efficiency * ld * e_cruise_avail) / G0
        else:
            f_batt_avail = 1.0 - we_frac - payload_mass_kg / m0_ref
            range_km = (3.6 * propulsive_efficiency * ld * f_batt_avail * battery_wh_kg * one_minus_res) / G0

    return SizingClosureResult(
        cl=cl,
        k_induced=k_ind,
        cd=cd,
        ld=ld,
        tw_required=tw_req,
        f_fuel=f_fuel,
        f_batt=f_batt,
        f_prop=f_prop,
        denom=denom,
        mtow=mtow,
        objective_val=obj_val,
        objective_unit=obj_unit,
        sref=sref,
        span=span,
        hover_power_w_n=hover_pw_w_n,
        range_km=range_km,
    )
