"""Phase 2 comparison tests."""
from app.domain.schemas import Layout, Propulsion
from app.skills.concepts.comparison import ConceptCandidate, compare_concepts, default_candidates
from app.skills.requirements.analyze import analyze


def test_default_comparison_produces_three_distinct_candidates():
    requirements = analyze("10 kg，50 km/h，2 小时，常规布局，电动").requirements
    requirements.aircraft.sizing_profile = "small_prop_fixed_wing_v1"
    candidates = default_candidates(requirements)
    assert len(candidates) == 3
    assert candidates[0].layout is Layout.conventional
    assert len({candidate.id for candidate in candidates}) == 3


def test_comparison_uses_the_same_sizing_model_for_each_candidate():
    requirements = analyze("10 kg，50 km/h，2 小时，电动").requirements
    requirements.aircraft.sizing_profile = "small_prop_fixed_wing_v1"
    comparison = compare_concepts(requirements)
    assert len(comparison.results) == 3
    assert all(result.propulsion is Propulsion.electric for result in comparison.results)
    assert comparison.recommended_id is None
    assert comparison.recommendation_reason


def test_requested_flying_wing_is_first_but_alternatives_remain():
    requirements = analyze("25 kg，25 km/h，5 小时，飞翼，电动").requirements
    requirements.aircraft.sizing_profile = "small_prop_fixed_wing_v1"
    candidates = default_candidates(requirements)
    assert candidates[0].layout is Layout.flying_wing
    comparison = compare_concepts(requirements, candidates)
    assert len(comparison.results) == 3
    flying = next(result for result in comparison.results if result.layout is Layout.flying_wing)
    assert any("电动长航时" in warning for warning in flying.warnings)
