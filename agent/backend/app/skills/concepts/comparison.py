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

    eligible = [result for result in results if all(item.severity != "hard" or item.status in {"satisfied", "not_applicable"}
                                                     for item in result.constraints)]
    recommended = min(eligible, key=lambda result: (result.cruise_power_w, result.mass.total_kg), default=None)
    return ConceptComparison(
        candidates=candidates,
        results=results,
        recommended_id=recommended.concept_id if recommended else None,
        recommendation_reason=("在满足适用硬性筛选条件的方案中比较巡航功率和概念级质量预算"
                               if recommended else "没有方案满足所有适用硬约束；未知项不能按通过处理"),
        warnings=warnings,
    )
