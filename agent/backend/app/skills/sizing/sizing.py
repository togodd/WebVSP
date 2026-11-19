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


class ConstraintStatus(BaseModel):
    name: str
    expression: str
    status: Literal["satisfied", "violated", "inconclusive"]
    measured: float | None = None
    limit: float | None = None
    unit: str | None = None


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


def _require(value: float | None, name: str) -> float:
    if value is None:
        raise ValueError(f"sizing needs {name}")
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
    if propulsion_type is Propulsion.unknown:
        raise ValueError("sizing needs a propulsion type")

    mtow = _require(aircraft.mtow.normalized_value if aircraft.mtow else None, "aircraft.mtow")
    cruise = _require(mission.cruise_speed.normalized_value if mission.cruise_speed else None,
                      "mission.cruise_speed")
    endurance = _require(mission.endurance.normalized_value if mission.endurance else None,
                         "mission.endurance")
    payload = mission.payload_mass.normalized_value if mission.payload_mass else 0.0
    span_limit = aircraft.wingspan_limit.normalized_value if aircraft.wingspan_limit else None

    layout = concept.layout
    assumptions = dict(LAYOUT_ASSUMPTIONS[layout])
    warnings: list[str] = []
    eta_prop = requirements.propulsion.propeller_efficiency or DEFAULTS["propeller_efficiency"]
    stall_limit = DEFAULTS["stall_speed_limit_mps"]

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

    if propulsion_type is Propulsion.electric:
        eta_sys = DEFAULTS["motor_efficiency"]
        energy_wh = power * (endurance / 3600.0) / (eta_prop * eta_sys)
        energy_mass = energy_wh / (DEFAULTS["battery_specific_energy_wh_per_kg"]
                                   * DEFAULTS["battery_usable_fraction"])
        motor_kg = (power / DEFAULTS["motor_specific_power_w_per_kg"]) * 1.5
        propulsion_mass = motor_kg * (1 + DEFAULTS["esc_mass_fraction"])
    else:
        fuel_kg = DEFAULTS["bsfc_kg_per_kwh"] * (power / 1000.0) * (endurance / 3600.0)
        propulsion_mass = (power / DEFAULTS["engine_specific_power_w_per_kg"]) * 2.0 \
            + fuel_kg * DEFAULTS["tank_mass_fraction"]
        energy_mass = fuel_kg
        energy_wh = fuel_kg * DEFAULTS["fuel_specific_energy_wh_per_kg"]

    structure = mtow * assumptions["empty_fraction"]
    budget = mtow - structure
    used = payload + DEFAULTS["avionics_mass_kg"] + energy_mass + propulsion_mass
    spare = budget - used
    total = structure + used

    stall = math.sqrt(2 * weight / (RHO_SL * area * assumptions["clmax"]))

    constraints: list[ConstraintStatus] = []
    constraints.append(_constraint(
        "stall_speed", f"V_stall <= {stall_limit} m/s",
        "satisfied" if stall <= stall_limit + 1e-6 else "violated",
        round(stall, 3), stall_limit, "m/s"))
    if span_limit is not None:
        constraints.append(_constraint(
            "wingspan", f"span <= {span_limit} m",
            "satisfied" if span <= span_limit + 1e-6 else "violated",
            round(span, 3), span_limit, "m"))
    constraints.append(_constraint(
        "mass_budget", "payload + avionics + propulsion + energy <= MTOW - structure",
        "satisfied" if spare >= -1e-6 else "violated",
        round(spare, 3), round(budget, 3), "kg"))
    constraints.append(_constraint(
        "mass_closure", "structure + payload + systems <= MTOW",
        "satisfied" if total <= mtow + 1e-6 else "violated",
        round(total, 3), mtow, "kg"))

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
        ),
        constraints=constraints,
        warnings=warnings,
        assumptions={**assumptions, **DEFAULTS},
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
            severity="hard",
            target=item.limit,
            unit=item.unit,
            status=item.status,
            measured_value=item.measured,
        )
        for item in result.constraints
    ]
