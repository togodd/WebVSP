"""Cruise performance from real aero results.

The concept sizing gives areas, masses and a power estimate from an assumed L/D.
This module replaces that assumption with the sweep: it finds the lift coefficient
the aircraft needs at cruise, takes the matching drag from the polar, and recomputes
power, endurance and range. When the aero data does not cover the needed CL the
result says so instead of extrapolating silently.
"""
from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, Field

from app.domain.schemas import Layout, Propulsion, Requirements
from app.skills.sizing.sizing import G, RHO_SL, SizingResult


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
    lift_to_drag: float
    cd: float
    cruise_power_w: float
    thrust_n: float
    energy_available_wh: float
    endurance_h: float
    range_km: float
    stall_speed_mps: float
    constraints: list[PerformanceConstraint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    assumptions: dict[str, Any] = Field(default_factory=dict)


def compute_performance(
    requirements: Requirements,
    sizing: SizingResult,
    cases: list[dict[str, Any]],
    *,
    eta_prop: float = 0.78,
    eta_system: float = 0.85,
) -> PerformanceResult:
    cruise = sizing.cruise_speed_mps
    area = sizing.wing_area_m2
    mass = sizing.mass.total_kg
    weight = mass * G
    warnings: list[str] = []

    usable = [case for case in cases
              if case.get("cl") is not None and case.get("cd") is not None and case.get("cd") > 0]
    if not usable:
        raise ValueError("performance needs at least one aero case with CL and CD")

    required_cl = weight / (0.5 * RHO_SL * cruise * cruise * area)
    matched = min(usable, key=lambda case: abs(float(case["cl"]) - required_cl))
    cl = float(matched["cl"])
    cd = float(matched["cd"])
    ld = cl / cd if cd else 0.0
    if ld <= 0:
        warnings.append("匹配工况的 CL 与 CD 符号不一致，L/D 不可用")

    ordered = sorted(usable, key=lambda case: float(case["alpha"] if case.get("alpha") is not None else 0.0))
    if ordered and matched is ordered[0] or matched is ordered[-1]:
        warnings.append("匹配工况位于扫描边界，巡航点可能被外推；建议扩大攻角范围")

    if abs(cl - required_cl) > 0.1 * max(abs(required_cl), 1e-6):
        warnings.append(
            f"扫描没有覆盖所需 CL={required_cl:.3f}，最近工况为 CL={cl:.3f}；"
            "结果按该工况给出，需要补充扫描点"
        )

    power = weight * cruise / ld / eta_prop if ld > 0 else float("inf")
    thrust = weight / ld if ld > 0 else float("inf")

    energy_wh = sizing.energy_wh
    if sizing.propulsion is Propulsion.electric:
        endurance_h = (energy_wh * eta_system * eta_prop / power) if power > 0 else 0.0
    else:
        endurance_h = (energy_wh * eta_prop / power) if power > 0 else 0.0
    endurance_h = max(0.0, min(endurance_h, 24.0))
    range_km = cruise * endurance_h * 3600 / 1000.0

    cl_max = max(float(case["cl"]) for case in usable)
    stall = math.sqrt(2 * weight / (RHO_SL * area * max(cl_max, 0.1)))
    if cl_max < 0.8:
        warnings.append(f"扫描的最大 CL 只有 {cl_max:.2f}，失速速度按此估算会偏保守")

    target_endurance = (requirements.mission.endurance.normalized_value / 3600.0
                        if requirements.mission.endurance else None)
    constraints = [
        PerformanceConstraint(
            name="cruise_cl_coverage",
            expression="required CL inside the swept range",
            status="satisfied" if abs(cl - required_cl) <= 0.1 * max(abs(required_cl), 1e-6) else "inconclusive",
            measured=round(required_cl, 4), limit=round(cl, 4),
        ),
        PerformanceConstraint(
            name="stall_speed",
            expression="V_stall <= 18 m/s",
            status="satisfied" if stall <= 18.0 else "violated",
            measured=round(stall, 3), limit=18.0, unit="m/s",
        ),
    ]
    if target_endurance is not None:
        constraints.append(PerformanceConstraint(
            name="endurance",
            expression=f"endurance >= {target_endurance:.2f} h",
            status="satisfied" if endurance_h >= target_endurance else "violated",
            measured=round(endurance_h, 3), limit=round(target_endurance, 3), unit="h",
        ))

    return PerformanceResult(
        cruise_speed_mps=cruise,
        required_cl=round(required_cl, 4),
        matched_alpha_deg=matched.get("alpha"),
        lift_to_drag=round(ld, 2),
        cd=cd,
        cruise_power_w=round(power, 1),
        thrust_n=round(thrust, 2),
        energy_available_wh=round(energy_wh, 1),
        endurance_h=round(endurance_h, 3),
        range_km=round(range_km, 2),
        stall_speed_mps=round(stall, 3),
        constraints=constraints,
        warnings=warnings,
        assumptions={
            "eta_prop": eta_prop,
            "eta_system": eta_system if sizing.propulsion is Propulsion.electric else 1.0,
            "aero_cases": len(cases),
            "mass_kg": mass,
            "wing_area_m2": area,
            "layout": sizing.layout.value if isinstance(sizing.layout, Layout) else str(sizing.layout),
        },
    )
