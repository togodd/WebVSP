"""The requirements skill: text in, a reviewable analysis out.

`analyze()` is the whole skill: extraction (see extract.py), the questions the
workflow still needs answered, and the feasibility concerns worth showing before
anyone starts sizing. It is deterministic today; an LLM extractor can be dropped
in front of it without changing the result shape.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.domain.schemas import Layout, Propulsion, Requirements
from app.skills.requirements.extract import Extraction, extract


class Question(BaseModel):
    id: str
    field: str
    priority: Literal["P0", "P1", "P2"]
    text: str
    options: list[str] = Field(default_factory=list)


class Concern(BaseModel):
    severity: Literal["low", "medium", "high"]
    reason: str
    field: str | None = None
    requires_user_decision: bool = False


class RequirementAnalysis(BaseModel):
    requirements: Requirements
    inferred: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    concerns: list[Concern] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    source: Literal["rules", "rules+llm"] = "rules"
    ready: bool = False

    def blocking_questions(self) -> list[Question]:
        return [question for question in self.questions if question.priority == "P0"]


def questions_for(requirements: Requirements) -> list[Question]:
    """What to ask, in priority order. P0 blocks sizing; P2 can be assumed."""
    missing = set(requirements.missing_fields())
    questions: list[Question] = []
    if "propulsion.type" in missing:
        questions.append(Question(
            id="q-propulsion", field="propulsion.type", priority="P0",
            text="推进方式是电动还是油动？",
            options=["电动", "油动", "先由 Agent 推荐"],
        ))
    if "aircraft.layout" in missing:
        questions.append(Question(
            id="q-layout", field="aircraft.layout", priority="P0",
            text="采用哪种布局？",
            options=["常规固定翼", "飞翼", "鸭式", "无尾"],
        ))
    if "aircraft.mtow" in missing:
        questions.append(Question(
            id="q-mtow", field="aircraft.mtow", priority="P0",
            text="最大起飞重量是多少？",
        ))
    if "mission.cruise_speed" in missing:
        questions.append(Question(
            id="q-cruise-speed", field="mission.cruise_speed", priority="P0",
            text="巡航速度是多少？是巡航速度还是最大速度？",
        ))
    if "mission.endurance" in missing:
        questions.append(Question(
            id="q-endurance", field="mission.endurance", priority="P0",
            text="续航或航程目标是多少？",
        ))
    if requirements.mission.cruise_altitude is None:
        questions.append(Question(
            id="q-altitude", field="mission.cruise_altitude", priority="P2",
            text="巡航高度是多少？未给出时按海平面标准大气估算。",
        ))
    if requirements.aircraft.takeoff_mode is None:
        questions.append(Question(
            id="q-takeoff", field="aircraft.takeoff_mode", priority="P1",
            text="起飞方式是滑跑、弹射还是手抛？",
            options=["滑跑", "弹射", "手抛"],
        ))
    if requirements.mission.payload_mass is None:
        questions.append(Question(
            id="q-payload", field="mission.payload_mass", priority="P1",
            text="有效载荷是多少？未给出时按 0 处理。",
        ))
    return questions


def concerns_for(requirements: Requirements) -> list[Concern]:
    """Engineering risks visible from the requirements alone."""
    concerns: list[Concern] = []
    speed = requirements.mission.cruise_speed
    mtow = requirements.aircraft.mtow
    endurance = requirements.mission.endurance
    span = requirements.aircraft.wingspan_limit
    layout = requirements.aircraft.layout
    propulsion = requirements.propulsion.type

    if speed and speed.normalized_value < 10.0:
        concerns.append(Concern(
            severity="high", field="mission.cruise_speed",
            reason="巡航速度很低，低速翼载与翼面积可能超出常见固定翼无人机的合理范围",
            requires_user_decision=True,
        ))
    if endurance and endurance.normalized_value >= 4.0 and propulsion is Propulsion.electric:
        concerns.append(Concern(
            severity="high", field="mission.endurance",
            reason="电动长航时对电池质量占比要求很高，可能与最大起飞重量冲突",
            requires_user_decision=True,
        ))
    if span and mtow and span.normalized_value < 2.0 and mtow.normalized_value > 15.0:
        concerns.append(Concern(
            severity="medium", field="aircraft.wingspan_limit",
            reason="重而翼展受限，翼载可能偏高，失速速度需要重点检查",
        ))
    if layout is Layout.flying_wing:
        concerns.append(Concern(
            severity="medium", field="aircraft.layout",
            reason="飞翼需要额外确认配平、稳定性和控制面效率",
            requires_user_decision=True,
        ))
    if layout is Layout.tailless:
        concerns.append(Concern(
            severity="medium", field="aircraft.layout",
            reason="无尾布局的纵向稳定性裕度通常较小",
        ))
    if propulsion is Propulsion.unknown:
        concerns.append(Concern(
            severity="medium", field="propulsion.type",
            reason="推进方式未定，续航、功率和重量都无法闭合",
            requires_user_decision=True,
        ))
    return concerns


def analyze(text: str, llm=None) -> RequirementAnalysis:
    """Rules first; the model only adds semantics it cannot extract."""
    extraction: Extraction = extract(text)
    requirements = extraction.requirements
    analysis = RequirementAnalysis(
        requirements=requirements,
        inferred=extraction.inferred,
        notes=extraction.notes,
        questions=questions_for(requirements),
        concerns=concerns_for(requirements),
        ready=False,
    )
    if llm is not None:
        from app.skills.requirements.llm_extract import enrich, merge

        semantics = enrich(text, llm)
        if semantics is not None:
            analysis = merge(analysis, semantics)
            analysis.source = "rules+llm"
            analysis.questions = questions_for(requirements)
            analysis.concerns = concerns_for(requirements)
    blocking = [question for question in analysis.questions if question.priority == "P0"]
    analysis.ready = not blocking
    return analysis
