"""Concept-level sizing and its constraint checks."""

from __future__ import annotations

import pytest

from app.domain.schemas import (
    AircraftRequirements,
    Concept,
    Layout,
    MissionRequirements,
    Propulsion,
    PropulsionRequirements,
    Quantity,
    Requirements,
)
from app.engineering.sizing import size_concept


def _m(value: float) -> Quantity:
    return Quantity(value=value, unit="m", normalized_value=value, normalized_unit="m")


def _kg(value: float) -> Quantity:
    return Quantity(value=value, unit="kg", normalized_value=value, normalized_unit="kg")


def _requirements(
    *,
    mtow_kg: float,
    cruise_kmh: float,
    endurance_h: float,
    layout: Layout,
    propulsion: Propulsion = Propulsion.electric,
    wingspan_m: float | None = None,
    payload_kg: float | None = None,
) -> Requirements:
    return Requirements(
        mission=MissionRequirements(
            cruise_speed=Quantity(
                value=cruise_kmh,
                unit="km/h",
                normalized_value=cruise_kmh / 3.6,
                normalized_unit="m/s",
            ),
            endurance=Quantity(
                value=endurance_h,
                unit="h",
                normalized_value=endurance_h * 3600,
                normalized_unit="s",
            ),
            payload_mass=_kg(payload_kg) if payload_kg is not None else None,
        ),
        aircraft=AircraftRequirements(
            mtow=_kg(mtow_kg),
            layout=layout,
            wingspan_limit=_m(wingspan_m) if wingspan_m is not None else None,
            sizing_profile="small_prop_fixed_wing_v1",
        ),
        propulsion=PropulsionRequirements(type=propulsion),
    )


def _benchmark_a(propulsion: Propulsion = Propulsion.electric) -> tuple[Concept, Requirements]:
    requirements = _requirements(
        mtow_kg=10,
        cruise_kmh=50,
        endurance_h=2,
        layout=Layout.conventional,
        propulsion=propulsion,
        wingspan_m=3,
        payload_kg=1,
    )
    concept = Concept(
        id="concept-test",
        name="test",
        layout=Layout.conventional,
        propulsion=propulsion,
    )
    return concept, requirements


def _benchmark_b(propulsion: Propulsion = Propulsion.electric) -> tuple[Concept, Requirements]:
    requirements = _requirements(
        mtow_kg=25,
        cruise_kmh=25,
        endurance_h=5,
        layout=Layout.flying_wing,
        propulsion=propulsion,
    )
    concept = Concept(
        id="concept-test",
        name="test",
        layout=Layout.flying_wing,
        propulsion=propulsion,
    )
    return concept, requirements


def test_benchmark_a_sizes_within_its_limits():
    concept, requirements = _benchmark_a()
    result = size_concept(requirements, concept)

    assert result.wing_area_m2 > 0
    assert result.span_m <= 3.0 + 1e-6
    assert result.stall_speed_mps <= 18.0
    assert result.cruise_power_w > 0
    assert result.lift_to_drag > 5
    assert result.mass.payload_kg == pytest.approx(1.0)
    status = {item.name: item.status for item in result.constraints}
    assert status["stall_speed"] == "satisfied"
    assert status["wingspan"] == "satisfied"
    assert status["mass_budget"] == "satisfied"


def test_stall_limit_drives_area_up():
    concept, requirements = _benchmark_a()
    base = size_concept(requirements, concept)
    # A wing-loading target that would stall above the limit must be overridden.
    assert base.wing_loading_n_m2 <= 100


def test_benchmark_b_flags_the_battery_share():
    concept, requirements = _benchmark_b()
    result = size_concept(requirements, concept)
    battery = result.mass.energy_storage_kg
    assert battery / result.mass.total_kg > 0.3
    assert any("电动长航时" in warning for warning in result.warnings)


def test_combustion_uses_fuel_mass():
    concept, requirements = _benchmark_b(Propulsion.combustion)
    result = size_concept(requirements, concept)
    electric_concept, electric_requirements = _benchmark_b()
    electric = size_concept(electric_requirements, electric_concept)
    assert result.propulsion is Propulsion.combustion
    assert result.mass.energy_storage_kg > 0
    assert result.energy_wh > 0
    # Kerosene stores far more energy per kg than a battery pack.
    assert result.mass.energy_storage_kg < electric.mass.energy_storage_kg


def test_missing_requirements_raise():
    concept = Concept(
        id="c", name="x", layout=Layout.conventional, propulsion=Propulsion.electric
    )
    with pytest.raises(ValueError):
        size_concept(Requirements(), concept)
