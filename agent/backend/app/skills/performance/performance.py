"""First-order steady cruise performance with explicit power and evidence boundaries."""
from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, Field

from app.domain.schemas import Propulsion, Requirements
from app.skills.sizing.sizing import DEFAULTS, G, SizingResult


class PerformanceConstraint(BaseModel):
    name: str
    expression: str
    status: str
    measured: float | None = None
    limit: float | None = None
    unit: str | None = None


class PerformanceResult(BaseModel):
    cruise_speed_mps: float
    required_cl: float
    matched_alpha_deg: float | None
    lift_to_drag: float | None
    cd: float | None
    cruise_power_w: float | None  # compatibility: shaft power, not electrical input
    aero_power_w: float | None = None
    shaft_power_w: float | None = None
    electrical_power_w: float | None = None
    fuel_flow_kg_per_h: float | None = None
    thrust_n: float | None
    energy_available_wh: float | None
    endurance_h: float | None
    range_km: float | None
    stall_speed_mps: float | None
    constraints: list[PerformanceConstraint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    assumptions: dict[str, Any] = Field(default_factory=dict)


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def compute_performance(
    requirements: Requirements,
    sizing: SizingResult,
    cases: list[dict[str, Any]],
    *,
    reference_area_m2: float,
    air_density_kg_m3: float,
    eta_prop: float | None = None,
    eta_system: float | None = None,
    available_electric_wh: float | None = None,
    usable_fuel_kg: float | None = None,
    bsfc_kg_per_kwh: float | None = None,
    evidence_compatible: bool = False,
) -> PerformanceResult:
    """Estimate one steady no-wind cruise point; caller establishes flow/area provenance."""
    cruise, mass = sizing.cruise_speed_mps, sizing.mass.total_kg
    area, rho = reference_area_m2, air_density_kg_m3
    if not all(_number(value) and value > 0 for value in (cruise, mass, area, rho)):
        raise ValueError("performance requires positive finite mass, airspeed, SI reference area and density")
    if not cases:
        raise ValueError("performance requires aerodynamic cases")
    defaults = getattr(sizing, "assumptions", {})
    if eta_prop is None:
        eta_prop = requirements.propulsion.propeller_efficiency
    if eta_prop is None:
        eta_prop = defaults.get("propeller_efficiency", DEFAULTS["propeller_efficiency"])
    if eta_system is None:
        eta_system = defaults.get("motor_efficiency", DEFAULTS["motor_efficiency"])
    if not all(_number(value) and 0 < value <= 1 for value in (eta_prop, eta_system)):
        raise ValueError("propeller and motor-system efficiency must be in (0, 1]")
    for value in (available_electric_wh, usable_fuel_kg, bsfc_kg_per_kwh):
        if value is not None and (not _number(value) or value <= 0):
            raise ValueError("energy, fuel and BSFC inputs must be finite and positive")

    q = .5 * rho * cruise * cruise
    required_cl = mass * G / (q * area)
    # Sort by alpha, not CL: non-monotonic regions can contain multiple branches.
    rows = sorted((row for row in cases if _number(row.get("alpha"))), key=lambda row: row["alpha"])

    def usable(row):
        return (row.get("converged") is True and _number(row.get("cl")) and _number(row.get("cd")) and row["cd"] > 0)

    matches = [(row["alpha"], row["cd"]) for row in rows
               if evidence_compatible and usable(row) and math.isclose(row["cl"], required_cl, rel_tol=1e-7)]
    if evidence_compatible and not matches:
        for left, right in zip(rows, rows[1:]):
            if not (usable(left) and usable(right) and left["cl"] < required_cl < right["cl"] and left["alpha"] < right["alpha"]):
                continue
            frac = (required_cl - left["cl"]) / (right["cl"] - left["cl"])
            matches.append((left["alpha"] + frac * (right["alpha"] - left["alpha"]), left["cd"] + frac * (right["cd"] - left["cd"])))
    match = matches[0] if len(matches) == 1 else None
    warnings = ([] if match else ["收敛扫描没有覆盖所需 CL，或存在多个可匹配分支；不外推性能。"]
                if evidence_compatible else ["扫描与巡航工况、模型和参考面积的对应尚未验证；不推算性能。"])
    alpha, cd = match if match else (None, None)
    thrust = q * area * cd if cd is not None else None
    aero_power = thrust * cruise if thrust is not None else None
    shaft_power = aero_power / eta_prop if aero_power is not None else None
    electrical_power = fuel_flow = energy = endurance = None
    energy_source = "not_available"
    if sizing.propulsion is Propulsion.electric:
        electrical_power = shaft_power / eta_system if shaft_power is not None else None
        energy = available_electric_wh
        if energy is None and _number(sizing.energy_wh) and sizing.energy_wh > 0:
            energy = sizing.energy_wh
            energy_source = "concept_sizing_planned_usable_energy"
            warnings.append("使用同一尺寸方案的计划可用电量，未验证实际电池容量。")
        elif energy is not None:
            energy_source = "explicit_usable_electrical_energy"
        if energy is not None and electrical_power is not None:
            endurance = energy / electrical_power
    elif sizing.propulsion is Propulsion.combustion:
        bsfc = bsfc_kg_per_kwh or defaults.get("bsfc_kg_per_kwh")
        if bsfc is not None and shaft_power is not None and _number(bsfc) and bsfc > 0:
            fuel_flow = bsfc * shaft_power / 1000
        fuel = usable_fuel_kg if usable_fuel_kg is not None else sizing.mass.energy_storage_kg
        if fuel_flow and _number(fuel) and fuel > 0:
            endurance = fuel / fuel_flow
            energy_source = "explicit_usable_fuel" if usable_fuel_kg is not None else "concept_sizing_planned_fuel"
    range_km = cruise * endurance * 3.6 if endurance is not None else None
    constraints = [PerformanceConstraint(name="cruise_cl_coverage", expression="required CL measured or bracketed on one converged branch",
                                         status="satisfied" if match else "inconclusive", measured=round(required_cl, 4))]
    # A steady attached-flow polar is not CLmax evidence.
    warnings.append("该稳态扫描不能确定失速速度；尺寸阶段的经验值不是失速验证。")
    for name, quantity, scale, value, unit in (
        ("endurance", requirements.mission.endurance, 3600, endurance, "h"),
        ("range", requirements.mission.range, 1000, range_km, "km"),
    ):
        if quantity is not None:
            target = quantity.normalized_value / scale
            status = "inconclusive" if value is None else "satisfied" if value >= target else "violated"
            constraints.append(PerformanceConstraint(name=name, expression=f"{name} >= {target:.3g} {unit}", status=status,
                                                     measured=round(value, 3) if value is not None else None, limit=target, unit=unit))

    def rounded(value, digits):
        return round(value, digits) if value is not None else None

    return PerformanceResult(
        cruise_speed_mps=cruise, required_cl=round(required_cl, 4), matched_alpha_deg=alpha,
        lift_to_drag=rounded(required_cl / cd if cd is not None else None, 2), cd=cd,
        cruise_power_w=rounded(shaft_power, 1), aero_power_w=rounded(aero_power, 1), shaft_power_w=rounded(shaft_power, 1),
        electrical_power_w=rounded(electrical_power, 1), fuel_flow_kg_per_h=rounded(fuel_flow, 6), thrust_n=rounded(thrust, 2),
        energy_available_wh=rounded(energy, 1), endurance_h=rounded(endurance, 3), range_km=rounded(range_km, 2),
        stall_speed_mps=None, constraints=constraints, warnings=warnings,
        assumptions={"method": "steady_cruise_no_wind_v2", "air_density_kg_m3": rho, "reference_area_m2": area,
                     "mass_kg": mass, "eta_prop": eta_prop, "eta_system": eta_system, "energy_source": energy_source},
    )
