"""The design flow as plain functions: concepts, comparison, sizing.

This used to be a LangGraph graph with an interrupt. The interrupt only existed to wait
for a human choice, which our approvals table already models, so the flow is ordinary
code now: prepare the concepts and the approval payload, then finalize with the chosen
concept. The agent calls the same steps as tools.
"""
from __future__ import annotations

from typing import Any

from app.domain.schemas import (
    Concept,
    ConceptScreening,
    Layout,
    Propulsion,
    Requirements,
)
from app.skills.concepts.comparison import compare_concepts
from app.skills.sizing.sizing import SizingResult, size_concept

CONCEPT_SEEDS: dict[Layout, dict[str, Any]] = {
    Layout.conventional: {
        "name": "高展弦比常规布局",
        "geometry_strategy": "high aspect ratio wing, conventional tail",
        "advantages": ["效率高", "结构和工艺成熟"],
        "risks": ["翼展接近限制", "结构重量对翼展敏感"],
    },
    Layout.flying_wing: {
        "name": "飞翼布局",
        "geometry_strategy": "blended wing body, elevon control",
        "advantages": ["浸润面积小", "结构效率潜力高"],
        "risks": ["配平和稳定性需要验证", "低速控制面效率有限"],
    },
    Layout.canard: {
        "name": "鸭式布局",
        "geometry_strategy": "canard foreplane, swept main wing",
        "advantages": ["配平阻力可能更低"],
        "risks": ["鸭翼下洗影响主翼", "失速顺序需要验证"],
    },
    Layout.tailless: {
        "name": "无尾布局",
        "geometry_strategy": "swept tailless wing with elevons",
        "advantages": ["部件少", "阻力面积小"],
        "risks": ["纵向稳定性裕度小"],
    },
}


CONCEPT_SUMMARY = "请选择一个设计概念"


def feasibility_concerns(requirements: Requirements) -> list[dict[str, Any]]:
    concerns: list[dict[str, Any]] = []
    if requirements.aircraft.mtow and requirements.mission.cruise_speed:
        speed = requirements.mission.cruise_speed.normalized_value
        if speed < 8.0:
            concerns.append({"severity": "high",
                             "reason": "巡航速度很低，翼载和翼面积可能超出合理范围",
                             "field": "mission.cruise_speed"})
    if requirements.mission.endurance and requirements.propulsion.type is Propulsion.unknown:
        concerns.append({"severity": "medium",
                         "reason": "续航目标需要推进方式和能源形式才能闭合",
                         "field": "propulsion.type"})
    return concerns


def generate_concepts(requirements: Requirements) -> dict[str, Any]:
    """Concepts, comparison and the payload a human chooses from."""
    comparison = compare_concepts(requirements)
    concepts: list[dict[str, Any]] = []
    for candidate in comparison.candidates:
        result = next((item for item in comparison.results if item.concept_id == candidate.id), None)
        seed = CONCEPT_SEEDS[candidate.layout]
        concepts.append(Concept(
            id=candidate.id,
            name=candidate.name,
            layout=candidate.layout,
            propulsion=candidate.propulsion,
            geometry_strategy=seed["geometry_strategy"],
            advantages=list(seed["advantages"]),
            risks=list(seed["risks"]) + ([result.warnings[0]] if result and result.warnings else []),
            screening=ConceptScreening(
                estimated_mass_kg=result.mass.total_kg if result else None,
                wing_area_m2=result.wing_area_m2 if result else None,
                aspect_ratio=result.aspect_ratio if result else None,
                stall_speed_mps=result.stall_speed_mps if result else None,
                cruise_power_w=result.cruise_power_w if result else None,
                endurance_h=result.endurance_h if result else None,
            ),
        ).model_dump(mode="json"))
    return {"concepts": concepts, "comparison": comparison.model_dump(mode="json"),
            "summary": CONCEPT_SUMMARY}


def finalize_sizing(requirements: Requirements, concept_id: str,
                    concepts: list[dict[str, Any]]) -> SizingResult:
    concept = next((Concept.model_validate(item) for item in concepts
                    if item.get("id") == concept_id), None)
    if concept is None:
        raise ValueError(f"批准的概念不存在：{concept_id}")
    return size_concept(requirements, concept)
