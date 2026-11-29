"""Performance is computed from the sweep, not from an assumed L/D."""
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
from app.engineering.performance import compute_performance
from app.engineering.sizing import size_concept

CASES = [
    {"converged": True, "alpha": -2.0, "cl": -0.1355, "cd": 9.58e-3, "ld": -14.17},
    {"converged": True, "alpha": 0.0, "cl": 0.0, "cd": 8.90e-3, "ld": None},
    {"converged": True, "alpha": 2.0, "cl": 0.1355, "cd": 9.58e-3, "ld": 14.17},
    {"converged": True, "alpha": 4.0, "cl": 0.2707, "cd": 1.16e-2, "ld": 23.38},
    {"converged": True, "alpha": 12.0, "cl": 1.4, "cd": .065},
]


def _sizing():
    requirements = Requirements(
        mission=MissionRequirements(
            cruise_speed=Quantity(
                value=50, unit="km/h", normalized_value=50 / 3.6, normalized_unit="m/s"
            ),
            endurance=Quantity(
                value=2, unit="h", normalized_value=7200, normalized_unit="s"
            ),
        ),
        aircraft=AircraftRequirements(
            mtow=Quantity(
                value=10, unit="kg", normalized_value=10, normalized_unit="kg"
            ),
            layout=Layout.conventional,
            sizing_profile="small_prop_fixed_wing_v1",
        ),
        propulsion=PropulsionRequirements(type=Propulsion.electric),
    )
    concept = Concept(
        id="c", name="A", layout=Layout.conventional, propulsion=Propulsion.electric
    )
    return requirements, size_concept(requirements, concept)


def _compute(requirements, sizing, cases, **kwargs):
    return compute_performance(requirements, sizing, cases, reference_area_m2=sizing.wing_area_m2,
                               air_density_kg_m3=1.225, evidence_compatible=True, **kwargs)


def test_performance_uses_the_matching_lift_coefficient():
    requirements, sizing = _sizing()
    result = _compute(requirements, sizing, CASES)
    assert result.required_cl == pytest.approx(
        sizing.mass.total_kg * 9.80665 / (0.5 * 1.225 * sizing.cruise_speed_mps ** 2 * sizing.wing_area_m2),
        rel=1e-3,
    )
    assert 4 < result.matched_alpha_deg < 12
    assert result.lift_to_drag == pytest.approx(result.required_cl / result.cd, rel=.002)
    assert result.cruise_power_w > 0
    assert result.endurance_h > 0
    assert result.range_km > 0


def test_missing_coverage_is_reported():
    requirements, sizing = _sizing()
    narrow = [case for case in CASES if case["cl"] <= 0.14]
    result = _compute(requirements, sizing, narrow)
    assert any("没有覆盖" in warning for warning in result.warnings)
    coverage = next(c for c in result.constraints if c.name == "cruise_cl_coverage")
    assert coverage.status == "inconclusive"


def test_endurance_constraint_compares_with_the_requirement():
    requirements, sizing = _sizing()
    result = _compute(requirements, sizing, CASES)
    endurance = next(c for c in result.constraints if c.name == "endurance")
    assert endurance.limit == 2.0
    assert endurance.status in ("satisfied", "violated")
    if endurance.status == "violated":
        assert endurance.measured < 2.0


def test_no_cases_is_an_error():
    requirements, sizing = _sizing()
    with pytest.raises(ValueError):
        _compute(requirements, sizing, [])


def test_electric_energy_balance_applies_each_conversion_once():
    from types import SimpleNamespace as NS

    sizing = NS(cruise_speed_mps=20., wing_area_m2=1., mass=NS(total_kg=10.),
                propulsion=Propulsion.electric, energy_wh=100.)
    cl = 10 * 9.80665 / (.5 * 1.225 * 20 ** 2)
    cases = [{"alpha": 2., "cl": cl, "cd": cl / 10, "converged": True}]
    result = _compute(Requirements(), sizing, cases, eta_prop=.78, eta_system=.85, available_electric_wh=100)
    assert result.stall_speed_mps is None
    assert result.endurance_h == pytest.approx(.338)
    assert result.aero_power_w == pytest.approx(196.1)
    assert result.shaft_power_w == pytest.approx(251.5)
    assert result.electrical_power_w == pytest.approx(295.8)
    cases[0]["converged"] = False
    unknown = _compute(Requirements(), sizing, cases)
    assert unknown.model_dump(mode="json")["endurance_h"] is None
    assert unknown.cruise_power_w is None


def test_combustion_uses_fuel_flow_not_chemical_energy():
    from types import SimpleNamespace as NS

    sizing = NS(cruise_speed_mps=20., wing_area_m2=1., mass=NS(total_kg=10., energy_storage_kg=.5),
                propulsion=Propulsion.combustion, energy_wh=6000., assumptions={})
    cl = 10 * 9.80665 / (.5 * 1.225 * 20 ** 2)
    cases = [{"alpha": 2., "cl": cl, "cd": cl / 10, "converged": True}]
    result = _compute(Requirements(), sizing, cases, eta_prop=.8, usable_fuel_kg=.5, bsfc_kg_per_kwh=.5)
    assert result.fuel_flow_kg_per_h == pytest.approx(.122583)
    assert result.endurance_h == pytest.approx(4.079)
    assert result.energy_available_wh is None
