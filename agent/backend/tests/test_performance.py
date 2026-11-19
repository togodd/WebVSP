"""Performance is computed from the sweep, not from an assumed L/D."""
from __future__ import annotations

import pytest

from app.domain.schemas import Concept, Layout, Propulsion
from app.skills.performance.performance import compute_performance
from app.skills.requirements.analyze import analyze
from app.skills.sizing.sizing import size_concept

BENCHMARK_A = (
    "设计一架 10 kg、巡航速度 50 km/h、续航 2 小时的电动固定翼无人机，"
    "常规布局，载荷 1 kg，最大翼展 3 米。"
)
CASES = [
    {"alpha": -2.0, "cl": -0.1355, "cd": 9.58e-3, "ld": -14.17},
    {"alpha": 0.0, "cl": 0.0, "cd": 8.90e-3, "ld": None},
    {"alpha": 2.0, "cl": 0.1355, "cd": 9.58e-3, "ld": 14.17},
    {"alpha": 4.0, "cl": 0.2707, "cd": 1.16e-2, "ld": 23.38},
]


def _sizing():
    requirements = analyze(BENCHMARK_A).requirements
    concept = Concept(id="c", name="A", layout=Layout.conventional, propulsion=Propulsion.electric)
    return requirements, size_concept(requirements, concept)


def test_performance_uses_the_matching_lift_coefficient():
    requirements, sizing = _sizing()
    result = compute_performance(requirements, sizing, CASES)
    assert result.required_cl == pytest.approx(
        sizing.mass.total_kg * 9.80665 / (0.5 * 1.225 * sizing.cruise_speed_mps ** 2 * sizing.wing_area_m2),
        rel=1e-3,
    )
    assert result.matched_alpha_deg == 4.0
    assert result.lift_to_drag == pytest.approx(0.2707 / 1.16e-2, rel=0.05)
    assert result.cruise_power_w > 0
    assert result.endurance_h > 0
    assert result.range_km > 0


def test_missing_coverage_is_reported():
    requirements, sizing = _sizing()
    narrow = [case for case in CASES if case["cl"] <= 0.14]
    result = compute_performance(requirements, sizing, narrow)
    assert any("没有覆盖" in warning for warning in result.warnings)
    coverage = next(c for c in result.constraints if c.name == "cruise_cl_coverage")
    assert coverage.status == "inconclusive"


def test_endurance_constraint_compares_with_the_requirement():
    requirements, sizing = _sizing()
    result = compute_performance(requirements, sizing, CASES)
    endurance = next(c for c in result.constraints if c.name == "endurance")
    assert endurance.limit == 2.0
    assert endurance.status in ("satisfied", "violated")
    if endurance.status == "violated":
        assert endurance.measured < 2.0


def test_no_cases_is_an_error():
    requirements, sizing = _sizing()
    with pytest.raises(ValueError):
        compute_performance(requirements, sizing, [])
