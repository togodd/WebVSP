"""Concept-level sizing: the first real engineering numbers.

Everything here is deterministic and explicit about its assumptions. The output is
a first-order estimate, not a converged design: it exists to compare concepts and
to decide whether the requirements can be met at all.

Formulas (all SI):
    W        = mtow * g
    S        = W / (W/S)                      wing area from an assumed wing loading
    b        = min(span_limit, sqrt(AR * S))  span from aspect ratio, capped by limits
    AR       = b^2 / S
    V_stall  = sqrt(2 W / (rho S CLmax))
    D        = q S Cd0 + W^2 / (q pi b^2 e)   drag at the cruise point
    P        = D * V                          power required at the propeller
    E        = P * t / (eta_prop * eta_sys)   electric energy, or fuel burn for combustion
"""
from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.schemas import (
    Concept,
    Constraint,
    ConstraintCategory,
    Layout,
    Propulsion,
    Requirements,
)

G = 9.80665
RHO_SL = 1.225
PROFILE = "small_prop_fixed_wing_v1"
PROFILE_MAX_KG = 25.0  # Deliberately narrow applicability of the legacy empirical coefficients.


class SizingInputError(ValueError):
    def __init__(self, message: str, code: str, **details):
        super().__init__(message)
        self.code, self.details = code, details

# Layout assumptions: CLmax, zero-lift drag, Oswald efficiency, empty-mass fraction.
LAYOUT_ASSUMPTIONS: dict[Layout, dict[str, float]] = {
    Layout.conventional: {"clmax": 1.35, "cd0": 0.030, "oswald": 0.80, "empty_fraction": 0.38},
    Layout.canard: {"clmax": 1.25, "cd0": 0.032, "oswald": 0.78, "empty_fraction": 0.40},
    Layout.tailless: {"clmax": 1.10, "cd0": 0.026, "oswald": 0.75, "empty_fraction": 0.36},
    Layout.flying_wing: {"clmax": 1.05, "cd0": 0.024, "oswald": 0.72, "empty_fraction": 0.34},
}

# Wing loading targets by class (N/m^2). Small electric UAVs sit around 60-120.
WING_LOADING_TARGET = {"electric": 70.0, "combustion": 95.0}

DEFAULTS = {
    "stall_speed_limit_mps": 18.0,
    "battery_specific_energy_wh_per_kg": 250.0,
    "battery_usable_fraction": 0.85,
    "motor_specific_power_w_per_kg": 3000.0,
    "motor_efficiency": 0.85,
    "esc_mass_fraction": 0.10,
    "avionics_mass_kg": 0.5,
    "propeller_efficiency": 0.78,
    "bsfc_kg_per_kwh": 0.50,
    "fuel_specific_energy_wh_per_kg": 12000.0,
    "engine_specific_power_w_per_kg": 1500.0,
    "tank_mass_fraction": 0.10,
}


class MassBreakdown(BaseModel):
    structure_kg: float
    propulsion_kg: float
    energy_storage_kg: float
    avionics_kg: float
    payload_kg: float
    total_kg: float
    closure_error_kg: float
    closure_error_fraction: float
    spare_kg: float | None = None


class ConstraintStatus(BaseModel):
    name: str
    expression: str
    status: Literal["satisfied", "violated", "inconclusive", "not_applicable"]
    measured: float | None = None
    limit: float | None = None
    unit: str | None = None
    severity: Literal["hard", "soft"] = "hard"
    basis: str = "concept sizing estimate"


class SizingResult(BaseModel):
    concept_id: str
    layout: Layout
    propulsion: Propulsion

    wing_area_m2: float
    span_m: float
    aspect_ratio: float
    mean_chord_m: float

    wing_loading_n_m2: float
    stall_speed_mps: float
    cruise_speed_mps: float
    cruise_power_w: float
    lift_to_drag: float

    energy_wh: float
    endurance_h: float
    range_km: float

    mass: MassBreakdown
    constraints: list[ConstraintStatus] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    assumptions: dict[str, float] = Field(default_factory=dict)
    profile: str | None = None
    mission_basis: str | None = None


def _optional(quantity, name: str, unit: str, *, allow_zero: bool = False) -> float | None:
    if quantity is None:
        return None
    value = quantity.normalized_value
    if (quantity.normalized_unit != unit or not math.isfinite(value) or value < 0 or (not allow_zero and value == 0)):
        raise SizingInputError(f"{name} requires a finite {'nonnegative' if allow_zero else 'positive'} value in {unit}",
                               "SIZING_INVALID_INPUT", field=name)
    return value


def _require(value: float | None, name: str) -> float:
    if value is None:
        raise SizingInputError(f"sizing needs {name}", "SIZING_INPUTS_REQUIRED", missing=[name])
    return value


def _constraint(name: str, expression: str, status: str, measured: float | None,
                limit: float | None, unit: str | None) -> ConstraintStatus:
    return ConstraintStatus(name=name, expression=expression, status=status,  # type: ignore[arg-type]
                            measured=measured, limit=limit, unit=unit)


def size_concept(requirements: Requirements, concept: Concept) -> SizingResult:
    """Size one concept from the requirements; raises when a required number is missing.

    The user's MTOW is the design mass. At concept level the structure is taken as
    a fraction of it; the remaining budget must carry payload, avionics, propulsion
    and energy. A positive spare means the mission fits, a negative one does not.
    """
    aircraft = requirements.aircraft
    mission = requirements.mission
    propulsion_type = concept.propulsion if concept.propulsion is not Propulsion.unknown else requirements.propulsion.type
    mtow = _require(_optional(aircraft.mtow, "aircraft.mtow", "kg"), "aircraft.mtow")
    cruise = _require(_optional(mission.cruise_speed, "mission.cruise_speed", "m/s"), "mission.cruise_speed")
    max_speed = _optional(mission.max_speed, "mission.max_speed", "m/s")
    if max_speed is not None and mission.max_speed_role == "limit" and cruise > max_speed:
        raise SizingInputError("巡航速度超过用户设置的速度上限。", "SIZING_CONFLICT",
                               constraints=[_constraint("cruise_speed_limit", "V_cruise <= V_limit", "violated", cruise, max_speed, "m/s").model_dump()])
    endurance_requested = _optional(mission.endurance, "mission.endurance", "s")
    distance = _optional(mission.range, "mission.range", "m")
    if distance is not None and mission.model != "steady_cruise_no_wind":
        raise SizingInputError("把航程换算为时间需要明确采用等速、无风的单一巡航段估算。",
                               "SIZING_INPUTS_REQUIRED", missing=["mission.model"])
    endurance = max(endurance_requested or 0, (distance or 0) / cruise)
    if endurance <= 0:
        _require(None, "mission.endurance_or_range")
    if aircraft.sizing_profile != PROFILE:
        raise SizingInputError("请明确选用适用的尺寸估算方法；现有系数仅适用于小型螺旋桨固定翼。",
                               "SIZING_INPUTS_REQUIRED", missing=["aircraft.sizing_profile"])
    if propulsion_type not in (Propulsion.electric, Propulsion.combustion) or mtow > PROFILE_MAX_KG:
        raise SizingInputError(f"{PROFILE} 仅支持不超过 {PROFILE_MAX_KG:g} kg 的电动或燃油螺旋桨固定翼。",
                               "SIZING_PROFILE_UNSUPPORTED", profile=PROFILE, mtow_kg=mtow, propulsion=propulsion_type.value)
    payload = _optional(mission.payload_mass, "mission.payload_mass", "kg", allow_zero=True) or 0.0
    span_limit = _optional(aircraft.wingspan_limit, "aircraft.wingspan_limit", "m")
    requested_stall = _optional(aircraft.stall_speed_limit, "aircraft.stall_speed_limit", "m/s")

    layout = concept.layout
    assumptions = dict(LAYOUT_ASSUMPTIONS[layout])
    warnings: list[str] = ["采用小型螺旋桨固定翼经验系数和海平面密度；以下是筛选估算，不是性能验证。"]
    if mission.cruise_altitude and mission.cruise_altitude.normalized_value != 0:
        raise SizingInputError("当前尺寸方法仅使用海平面密度，不可替代非零巡航高度下的估算。",
                               "SIZING_PROFILE_UNSUPPORTED", field="mission.cruise_altitude")
    if mission.payload_mass is None:
        warnings.append("未指定载荷，质量账本仅按零载荷情景计算。")
    eta_prop = requirements.propulsion.propeller_efficiency
    eta_prop = DEFAULTS["propeller_efficiency"] if eta_prop is None else eta_prop
    if not math.isfinite(eta_prop) or not 0 < eta_prop <= 1:
        raise SizingInputError("propeller efficiency must be in (0, 1]", "SIZING_INVALID_INPUT", field="propulsion.propeller_efficiency")
    stall_limit = requested_stall or DEFAULTS["stall_speed_limit_mps"]

    weight = mtow * G
    area = max(weight / WING_LOADING_TARGET[propulsion_type.value],
               2 * weight / (RHO_SL * assumptions["clmax"] * stall_limit ** 2))
    ar_target = {
        Layout.conventional: 10.0,
        Layout.canard: 9.0,
        Layout.tailless: 7.0,
        Layout.flying_wing: 6.5,
    }[layout]
    span = math.sqrt(ar_target * area)
    if span_limit is not None and span > span_limit:
        span = span_limit
        warnings.append("翼展受限制，实际展弦比低于目标值")
    aspect = span * span / area
    chord = area / span

    q = 0.5 * RHO_SL * cruise * cruise
    drag = (q * area * assumptions["cd0"]
            + (weight * weight) / (q * math.pi * span * span * assumptions["oswald"]))
    power = drag * cruise
    lift_to_drag = weight / drag if drag > 0 else 0.0

    shaft_power = power / eta_prop
    if propulsion_type is Propulsion.electric:
        eta_sys = DEFAULTS["motor_efficiency"]
        energy_wh = power * (endurance / 3600.0) / (eta_prop * eta_sys)
        energy_mass = energy_wh / (DEFAULTS["battery_specific_energy_wh_per_kg"]
                                   * DEFAULTS["battery_usable_fraction"])
        motor_kg = (shaft_power / DEFAULTS["motor_specific_power_w_per_kg"]) * 1.5
        propulsion_mass = motor_kg * (1 + DEFAULTS["esc_mass_fraction"])
    else:
        fuel_kg = DEFAULTS["bsfc_kg_per_kwh"] * (shaft_power / 1000.0) * (endurance / 3600.0)
        propulsion_mass = (shaft_power / DEFAULTS["engine_specific_power_w_per_kg"]) * 2.0 \
            + fuel_kg * DEFAULTS["tank_mass_fraction"]
        energy_mass = fuel_kg
        energy_wh = fuel_kg * DEFAULTS["fuel_specific_energy_wh_per_kg"]

    structure = mtow * assumptions["empty_fraction"]
    budget = mtow - structure
    used = payload + DEFAULTS["avionics_mass_kg"] + energy_mass + propulsion_mass
    spare = budget - used
    total = structure + used

    stall = math.sqrt(2 * weight / (RHO_SL * area * assumptions["clmax"]))

    constraints = [_constraint("stall_speed", f"V_stall <= {stall_limit} m/s",
                               "satisfied" if stall <= stall_limit + 1e-6 else "violated", round(stall, 3), stall_limit, "m/s")]
    if requested_stall is None:
        constraints[0].severity = "soft"
        constraints[0].basis = "profile screening limit, not a user requirement"
    constraints.append(_constraint("cruise_above_stall", "V_cruise > estimated V_stall",
                                   "satisfied" if cruise > stall else "violated", cruise, round(stall, 3), "m/s"))
    if max_speed is not None:
        if mission.max_speed_role == "limit":
            constraints.append(_constraint("cruise_speed_limit", "V_cruise <= V_limit", "satisfied", cruise, max_speed, "m/s"))
        else:
            constraints.append(ConstraintStatus(name="max_speed", expression="maximum attainable airspeed >= target",
                status="inconclusive", limit=max_speed, unit="m/s", basis="needs verified thrust/power available at target speed"))
    for name, target, scale, unit in (("endurance", endurance_requested, 3600, "h"), ("range", distance, 1000, "km")):
        if target is not None:
            constraints.append(ConstraintStatus(name=name, expression=f"achievable {name} >= mission requirement",
                status="inconclusive", limit=target / scale, unit=unit,
                basis="mission target used to size energy storage; not independent performance evidence"))
    if span_limit is not None:
        constraints.append(_constraint(
            "wingspan", f"span <= {span_limit} m",
            "satisfied" if span <= span_limit + 1e-6 else "violated",
            round(span, 3), span_limit, "m"))
    constraints.append(_constraint(
        "mass_budget", "payload + avionics + propulsion + energy <= MTOW - structure",
        "satisfied" if spare >= -1e-6 else "violated",
        round(used, 3), round(budget, 3), "kg"))
    constraints.append(_constraint(
        "mass_closure", "structure + payload + systems <= MTOW",
        "satisfied" if total <= mtow + 1e-6 else "violated",
        round(total, 3), mtow, "kg"))

    if cruise <= stall:
        warnings.append("巡航速度不高于估计失速速度；巡航功率只是公式外推，不能作为可行方案。")
    if distance is not None:
        warnings.append("航程按等速无风单航段换算；尺寸结果中的续航和航程是输入目标，不是可达性能。")
    if spare < 0:
        warnings.append(
            f"质量预算不足 {abs(spare):.2f} kg：载荷、推进和能源超出结构预留后的可用质量"
        )
    if stall > stall_limit:
        warnings.append(f"失速速度 {stall:.1f} m/s 超过限制 {stall_limit} m/s")
    if propulsion_type is Propulsion.electric and endurance >= 4 * 3600:
        warnings.append("电动长航时：电池质量占 MTOW 比例可能不可接受")

    return SizingResult(
        concept_id=concept.id,
        layout=layout,
        propulsion=propulsion_type,
        wing_area_m2=round(area, 4),
        span_m=round(span, 4),
        aspect_ratio=round(aspect, 3),
        mean_chord_m=round(chord, 4),
        wing_loading_n_m2=round(weight / area, 2),
        stall_speed_mps=round(stall, 3),
        cruise_speed_mps=round(cruise, 3),
        cruise_power_w=round(power, 1),
        lift_to_drag=round(lift_to_drag, 2),
        energy_wh=round(energy_wh, 1),
        endurance_h=round(endurance / 3600.0, 3),
        range_km=round(cruise * endurance / 1000.0, 2),
        mass=MassBreakdown(
            structure_kg=round(structure, 3),
            propulsion_kg=round(propulsion_mass, 3),
            energy_storage_kg=round(energy_mass, 3),
            avionics_kg=DEFAULTS["avionics_mass_kg"],
            payload_kg=payload,
            total_kg=round(total, 3),
            closure_error_kg=round(total - mtow, 3),
            closure_error_fraction=round((total - mtow) / mtow, 4),
            spare_kg=round(spare, 3),
        ),
        constraints=constraints,
        warnings=warnings,
        assumptions={**assumptions, **DEFAULTS, "propeller_efficiency": eta_prop, "stall_speed_limit_mps": stall_limit},
        profile=PROFILE,
        mission_basis=mission.model or "specified_duration_single_cruise_segment",
    )


def constraints_as_domain(result: SizingResult) -> list[Constraint]:
    """The sizing constraints in the domain shape the API and reports use."""
    category = {
        "stall_speed": ConstraintCategory.speed,
        "wingspan": ConstraintCategory.geometry,
        "endurance": ConstraintCategory.endurance,
        "mass_closure": ConstraintCategory.mass,
    }
    return [
        Constraint(
            id=f"{result.concept_id}-{item.name}",
            name=item.name,
            expression=item.expression,
            category=category.get(item.name, ConstraintCategory.mission),
            severity=item.severity,
            target=item.limit,
            unit=item.unit,
            status=item.status,
            measured_value=item.measured,
        )
        for item in result.constraints
    ]
