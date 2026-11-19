"""Compare several layout/propulsion concepts using the same sizing model.

This is intentionally deterministic: the LLM may choose the candidates later, but
ranking and numbers must come from the same sizing function for every candidate.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.schemas import Concept, Layout, Propulsion, Requirements
from app.skills.sizing.sizing import SizingResult, size_concept


class ConceptCandidate(BaseModel):
    id: str
    name: str
    layout: Layout
    propulsion: Propulsion
    rationale: str


class ConceptComparison(BaseModel):
    candidates: list[ConceptCandidate]
    results: list[SizingResult]
    recommended_id: str | None = None
    recommendation_reason: str = ""
    warnings: list[str] = Field(default_factory=list)


def default_candidates(requirements: Requirements) -> list[ConceptCandidate]:
    propulsion = requirements.propulsion.type
    if propulsion is Propulsion.unknown:
        propulsion = Propulsion.electric
    requested = requirements.aircraft.layout
    layouts = [requested] if requested else [Layout.conventional, Layout.flying_wing, Layout.canard]
    # Do not duplicate a requested layout; retain a deterministic order.
    layouts += [layout for layout in (Layout.conventional, Layout.flying_wing, Layout.canard, Layout.tailless)
                if layout not in layouts]
    return [
        ConceptCandidate(
            id=f"concept-{layout.value}",
            name={Layout.conventional: "常规布局", Layout.flying_wing: "飞翼布局",
                  Layout.canard: "鸭式布局", Layout.tailless: "无尾布局"}[layout],
            layout=layout,
            propulsion=propulsion,
            rationale="用户指定布局" if layout is requested else "用于概念级对比",
        )
        for layout in layouts[:3]
    ]


def compare_concepts(requirements: Requirements,
                     candidates: list[ConceptCandidate] | None = None) -> ConceptComparison:
    candidates = candidates or default_candidates(requirements)
    results: list[SizingResult] = []
    warnings: list[str] = []
    for candidate in candidates:
        concept = Concept(
            id=candidate.id,
            name=candidate.name,
            layout=candidate.layout,
            propulsion=candidate.propulsion,
        )
        try:
            results.append(size_concept(requirements, concept))
        except ValueError as error:
            warnings.append(f"{candidate.id}: {error}")

    if not results:
        return ConceptComparison(candidates=candidates, results=[], warnings=warnings)

    def score(result: SizingResult) -> tuple[int, float, float]:
        violated = sum(item.status == "violated" for item in result.constraints)
        # Feasible concepts first, then lower power, then lower empty/system mass.
        return violated, result.cruise_power_w, result.mass.total_kg

    recommended = min(results, key=score)
    return ConceptComparison(
        candidates=candidates,
        results=results,
        recommended_id=recommended.concept_id,
        recommendation_reason="优先满足硬约束，再比较巡航功率和概念级质量预算",
        warnings=warnings,
    )
