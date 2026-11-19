"""Turn a failed constraint into candidate repairs.

Deterministic first: every failed constraint maps to known actions with the
parameter they would move. The model may explain the trade-off, but it can only pick
from the same action list and it cannot invent new parameters or numbers that the
diagnosis does not already carry.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Action = Literal[
    "increase_wing_area",
    "reduce_cruise_speed",
    "increase_battery_mass",
    "reduce_payload_mass",
    "increase_wake_iterations",
    "refine_polar",
    "review_assumptions",
]

ACTION_LABELS = {
    "increase_wing_area": "增加机翼面积（降低翼载）",
    "reduce_cruise_speed": "降低巡航速度",
    "increase_battery_mass": "增加电池质量",
    "reduce_payload_mass": "减少有效载荷",
    "increase_wake_iterations": "增加尾迹迭代次数",
    "refine_polar": "细化极曲线攻角范围",
    "review_assumptions": "复核假设（效率、能量、密度）",
}


class Repair(BaseModel):
    id: str
    action: Action
    label: str
    parameter: str | None = None
    change: str | None = None
    expected_effect: str = ""
    side_effects: list[str] = Field(default_factory=list)
    requires_approval: bool = True


class Cause(BaseModel):
    text: str
    evidence: str | None = None


class Diagnosis(BaseModel):
    summary: str
    failed: list[str] = Field(default_factory=list)
    causes: list[Cause] = Field(default_factory=list)
    repairs: list[Repair] = Field(default_factory=list)
    source: Literal["rules", "rules+llm"] = "rules"


def _sizing_constraint_value(sizing: dict | None, name: str) -> float | None:
    for item in (sizing or {}).get("constraints") or []:
        if item.get("name") == name:
            value = item.get("measured")
            return float(value) if isinstance(value, (int, float)) else None
    return None


def diagnose(sizing: dict | None, performance: dict | None, constraints: dict,
             llm=None) -> Diagnosis:
    failed = [item.get("name") for item in constraints.get("items") or []
              if item.get("status") in ("violated", "inconclusive")]
    repairs: list[Repair] = []
    causes: list[Cause] = []

    if not failed:
        return Diagnosis(summary="没有失败或不确定的约束。", failed=[], repairs=[])

    if "stall_speed" in failed:
        causes.append(Cause(text="失速速度超过限制，通常意味着翼载偏高或最大升力系数不足",
                            evidence="sizing/stall_speed"))
        repairs.append(Repair(
            id="repair-wing-area", action="increase_wing_area",
            label=ACTION_LABELS["increase_wing_area"],
            parameter="wing_area_m2", change="+10%",
            expected_effect="降低翼载与失速速度，同时降低诱导阻力",
            side_effects=["结构质量可能上升", "翼展可能触及限制"],
        ))
        repairs.append(Repair(
            id="repair-payload", action="reduce_payload_mass",
            label=ACTION_LABELS["reduce_payload_mass"],
            parameter="mission.payload_mass", change="-10%",
            expected_effect="直接降低翼载",
            side_effects=["任务能力下降"],
        ))

    if "endurance" in failed:
        causes.append(Cause(text="续航低于目标：能量不足或巡航功率偏高",
                            evidence="performance/endurance"))
        repairs.append(Repair(
            id="repair-battery", action="increase_battery_mass",
            label=ACTION_LABELS["increase_battery_mass"],
            parameter="propulsion.battery_mass", change="+15%",
            expected_effect="增加可用能量",
            side_effects=["MTOW 上升", "质量预算可能不足"],
        ))
        repairs.append(Repair(
            id="repair-speed", action="reduce_cruise_speed",
            label=ACTION_LABELS["reduce_cruise_speed"],
            parameter="mission.cruise_speed", change="-5%",
            expected_effect="降低巡航功率，提高续航",
            side_effects=["任务时间增加"],
        ))

    if "mass_budget" in failed:
        causes.append(Cause(text="结构预留之外的质量不足以承载载荷、推进与能源",
                            evidence="sizing/mass_budget"))
        repairs.append(Repair(
            id="repair-payload-mass", action="reduce_payload_mass",
            label=ACTION_LABELS["reduce_payload_mass"],
            parameter="mission.payload_mass", change="-20%",
            expected_effect="释放质量预算",
            side_effects=["有效载荷下降"],
        ))
        repairs.append(Repair(
            id="repair-assumptions", action="review_assumptions",
            label=ACTION_LABELS["review_assumptions"],
            parameter="empty_fraction", change="复核",
            expected_effect="确认结构质量比例是否符合该量级无人机",
            side_effects=["需要工程判断，不是自动修复"],
        ))

    if "sweep_converged" in failed or "cruise_cl_coverage" in failed:
        causes.append(Cause(text="气动数据不足或未收敛，性能结论不可靠",
                            evidence="aero/sweep"))
        repairs.append(Repair(
            id="repair-wake", action="increase_wake_iterations",
            label=ACTION_LABELS["increase_wake_iterations"],
            parameter="wake_iter", change="+10",
            expected_effect="让尾迹残差继续下降",
            side_effects=["运行时间增加"],
        ))
        repairs.append(Repair(
            id="repair-polar", action="refine_polar",
            label=ACTION_LABELS["refine_polar"],
            parameter="alpha_end", change="+4°",
            expected_effect="让巡航 CL 落在扫描范围内部",
            side_effects=["扫描时间增加"],
        ))

    diagnosis = Diagnosis(
        summary=f"{len(failed)} 项约束需要处理：" + ", ".join(failed),
        failed=failed, causes=causes, repairs=repairs,
    )
    if llm is not None:
        diagnosis = _explain(llm, diagnosis)
    return diagnosis


EXPLAIN_PROMPT = """You explain a failed aircraft-design constraint and rank repairs.
Return ONLY JSON:
{"summary": "one short paragraph in the user's language",
 "cause_texts": ["why this failed"],
 "repair_order": ["repair id", ...],
 "repair_notes": {"repair id": "one sentence on the trade-off"}}

Rules:
- Only use the repair ids given. Do not invent repairs, parameters or numbers.
- Do not restate the measured values as new facts; they are in the input.
- If the evidence is insufficient, say so in the summary.
"""


def _explain(llm, diagnosis: Diagnosis) -> Diagnosis:
    payload = {
        "failed": diagnosis.failed,
        "causes": [cause.model_dump(mode="json") for cause in diagnosis.causes],
        "repairs": [repair.model_dump(mode="json") for repair in diagnosis.repairs],
    }
    try:
        answer = llm.json_object([
            {"role": "system", "content": EXPLAIN_PROMPT},
            {"role": "user", "content": str(payload)},
        ], max_tokens=1200)
    except Exception:  # noqa: BLE001 - the deterministic diagnosis stands
        return diagnosis
    if not isinstance(answer, dict):
        return diagnosis
    notes = answer.get("repair_notes") if isinstance(answer.get("repair_notes"), dict) else {}
    order = answer.get("repair_order") if isinstance(answer.get("repair_order"), list) else []
    known = {repair.id: repair for repair in diagnosis.repairs}
    ranked = [known[item] for item in order if item in known]
    ranked += [repair for repair in diagnosis.repairs if repair.id not in order]
    for repair in ranked:
        note = notes.get(repair.id)
        if isinstance(note, str) and note.strip():
            repair.expected_effect = (repair.expected_effect + "；" + note.strip())[:300]
    cause_texts = [text for text in (answer.get("cause_texts") or [])
                   if isinstance(text, str) and text.strip()]
    if cause_texts:
        diagnosis.causes = [Cause(text=text) for text in cause_texts[:4]] + diagnosis.causes
    summary = answer.get("summary")
    if isinstance(summary, str) and summary.strip():
        diagnosis.summary = summary.strip()[:400]
    diagnosis.repairs = ranked
    diagnosis.source = "rules+llm"
    return diagnosis
