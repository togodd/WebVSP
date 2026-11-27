"""Phase 2 tests: concept-level sizing and its constraint checks."""
from __future__ import annotations

import pytest

from app.domain.schemas import Concept, Layout, Propulsion
from app.skills.requirements.analyze import analyze
from app.skills.sizing.sizing import size_concept

BENCHMARK_A = (
    "设计一架 10 kg、巡航速度 50 km/h、续航 2 小时的电动固定翼无人机，"
    "常规布局，载荷 1 kg，最大翼展 3 米。"
)
BENCHMARK_B = "25 kg，续航 5 小时，巡航 25 km/h，飞翼布局，电动"


def concept_for(text: str, propulsion: Propulsion | None = None) -> tuple[Concept, object]:
    analysis = analyze(text)
    requirements = analysis.requirements
    requirements.aircraft.sizing_profile = "small_prop_fixed_wing_v1"
    concept = Concept(
        id="concept-test",
        name="test",
        layout=requirements.aircraft.layout or Layout.conventional,
        propulsion=propulsion or requirements.propulsion.type,
    )
    return concept, requirements


def test_benchmark_a_sizes_within_its_limits():
    concept, requirements = concept_for(BENCHMARK_A)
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
    concept, requirements = concept_for(BENCHMARK_A)
    base = size_concept(requirements, concept)
    # A wing-loading target that would stall above the limit must be overridden.
    assert base.wing_loading_n_m2 <= 100


def test_benchmark_b_flags_the_battery_share():
    concept, requirements = concept_for(BENCHMARK_B)
    result = size_concept(requirements, concept)
    battery = result.mass.energy_storage_kg
    assert battery / result.mass.total_kg > 0.3
    assert any("电动长航时" in warning for warning in result.warnings)


def test_combustion_uses_fuel_mass():
    concept, requirements = concept_for(BENCHMARK_B, Propulsion.combustion)
    result = size_concept(requirements, concept)
    electric_concept, electric_requirements = concept_for(BENCHMARK_B)
    electric = size_concept(electric_requirements, electric_concept)
    assert result.propulsion is Propulsion.combustion
    assert result.mass.energy_storage_kg > 0
    assert result.energy_wh > 0
    # Kerosene stores far more energy per kg than a battery pack.
    assert result.mass.energy_storage_kg < electric.mass.energy_storage_kg


def test_missing_requirements_raise():
    analysis = analyze("帮我设计一架无人机")
    concept = Concept(id="c", name="x", layout=Layout.conventional, propulsion=Propulsion.electric)
    with pytest.raises(ValueError):
        size_concept(analysis.requirements, concept)
