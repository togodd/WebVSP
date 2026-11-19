"""The Phase 0 design workflow.

It is a real LangGraph graph, not a script: requirements are normalized, a
feasibility screen runs, concepts are generated, and the run *interrupts* until a
human approves one. Resuming with the chosen concept finalizes a design revision.

The graph is deliberately deterministic here. Later phases replace the concept
and sizing nodes with model-driven ones, and add the OpenVSP, VSPAERO and
optimization subgraphs behind the same state.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.domain.schemas import (
    Concept,
    ConceptScreening,
    Layout,
    Propulsion,
    Requirements,
)
from app.skills.concepts.comparison import compare_concepts
from app.skills.sizing.sizing import size_concept


class DesignGraphState(TypedDict, total=False):
    project_id: str
    requirements: dict[str, Any]
    missing_fields: list[str]
    feasibility: list[dict[str, Any]]
    concepts: list[dict[str, Any]]
    approved_concept_id: str | None
    comparison: dict[str, Any] | None
    sizing: dict[str, Any] | None
    stage: str
    notes: Annotated[list[str], lambda left, right: (left or []) + (right or [])]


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


def _requirements(state: DesignGraphState) -> Requirements:
    return Requirements.model_validate(state.get("requirements") or {})


def normalize_requirements(state: DesignGraphState) -> dict[str, Any]:
    requirements = _requirements(state)
    missing = requirements.missing_fields()
    notes = [f"缺少 {field}" for field in missing] if missing else []
    return {"missing_fields": missing, "stage": "requirements", "notes": notes}


def feasibility_screen(state: DesignGraphState) -> dict[str, Any]:
    requirements = _requirements(state)
    concerns: list[dict[str, Any]] = []
    if requirements.aircraft.mtow and requirements.mission.cruise_speed:
        speed = requirements.mission.cruise_speed.normalized_value
        if speed < 8.0:
            concerns.append(
                {
                    "severity": "high",
                    "reason": "巡航速度很低，翼载和翼面积可能超出合理范围",
                    "field": "mission.cruise_speed",
                }
            )
    if requirements.mission.endurance and requirements.propulsion.type is Propulsion.unknown:
        concerns.append(
            {
                "severity": "medium",
                "reason": "续航目标需要推进方式和能源形式才能闭合",
                "field": "propulsion.type",
            }
        )
    return {"feasibility": concerns, "stage": "feasibility"}


def generate_concepts(state: DesignGraphState) -> dict[str, Any]:
    requirements = _requirements(state)
    comparison = compare_concepts(requirements)
    concepts: list[dict[str, Any]] = []
    for candidate in comparison.candidates:
        result = next((item for item in comparison.results if item.concept_id == candidate.id), None)
        seed = CONCEPT_SEEDS[candidate.layout]
        concepts.append(
            Concept(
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
            ).model_dump(mode="json")
        )
    return {
        "concepts": concepts,
        "comparison": comparison.model_dump(mode="json"),
        "stage": "concepts",
    }


def await_concept_approval(state: DesignGraphState) -> dict[str, Any]:
    concepts = state.get("concepts") or []
    approved = interrupt(
        {
            "kind": "concept",
            "summary": "请选择一个设计概念",
            "concepts": concepts,
        }
    )
    return {"approved_concept_id": str(approved), "stage": "sizing"}


def finalize_revision(state: DesignGraphState) -> dict[str, Any]:
    approved = state.get("approved_concept_id")
    concepts = [Concept.model_validate(item) for item in state.get("concepts") or []]
    concept = next((item for item in concepts if item.id == approved), None)
    if concept is None:
        return {"stage": "sizing", "notes": [f"批准的概念不存在：{approved}"]}
    try:
        result = size_concept(_requirements(state), concept)
    except ValueError as error:
        return {"stage": "sizing", "notes": [f"初步尺寸失败：{error}"]}
    return {
        "stage": "sizing",
        "sizing": result.model_dump(mode="json"),
        "notes": [f"已批准概念 {approved}"],
    }


def route_after_requirements(state: DesignGraphState) -> Literal["feasibility", "concepts"]:
    # A missing hard requirement still gets a feasibility report, so the user sees
    # what is missing instead of an empty failure.
    return "feasibility"


def build_design_graph(checkpointer: InMemorySaver | None = None):
    graph = StateGraph(DesignGraphState)
    graph.add_node("normalize_requirements", normalize_requirements)
    graph.add_node("feasibility_screen", feasibility_screen)
    graph.add_node("generate_concepts", generate_concepts)
    graph.add_node("await_concept_approval", await_concept_approval)
    graph.add_node("finalize_revision", finalize_revision)

    graph.add_edge(START, "normalize_requirements")
    graph.add_conditional_edges(
        "normalize_requirements",
        route_after_requirements,
        {"feasibility": "feasibility_screen", "concepts": "generate_concepts"},
    )
    graph.add_edge("feasibility_screen", "generate_concepts")
    graph.add_edge("generate_concepts", "await_concept_approval")
    graph.add_edge("await_concept_approval", "finalize_revision")
    graph.add_edge("finalize_revision", END)
    return graph.compile(checkpointer=checkpointer or InMemorySaver())


def pending_interrupt(result: dict[str, Any]) -> dict[str, Any] | None:
    """The interrupt payload LangGraph returned, if the run is waiting for a human."""
    interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
    if not interrupts:
        return None
    first = interrupts[0]
    return getattr(first, "value", first)
