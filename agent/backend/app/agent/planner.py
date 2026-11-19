"""Turn a sentence into one design action.

There are no modes any more. The planner reads the Design Doc and the sentence and
returns exactly one action: answer a question, propose a patch, run a what-if, run an
analysis, start a design flow, or freeze. The rules cover the common phrasings; the
model handles the rest, and anything it returns that is not a known parameter is
dropped.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agent.design_doc import PARAM_SPECS, Change, normalize_changes, summarize

Intent = Literal["answer", "patch", "whatif", "analysis", "design", "freeze", "script"]


class PlanAction(BaseModel):
    intent: Intent
    changes: list[Change] = Field(default_factory=list)
    overrides: dict[str, float] = Field(default_factory=dict)
    reason: str = ""
    confidence: float = 0.6
    requires_confirmation: bool = False
    source: Literal["rules", "llm"] = "rules"


FREEZE_WORDS = ("冻结", "锁定", "freeze", "定稿")
WHATIF_WORDS = ("如果", "假如", "要是", "假设", "what if", "what-if", "whatif")
DESIGN_WORDS = ("设计", "做一架", "帮我做", "方案", "研制")
ANALYSIS_WORDS = ("vspaero", "扫描", "跑一次", "气动分析", "扫掠")
QUESTION_WORDS = ("多少", "是什么", "为什么", "怎么样", "吗", "?", "？", "如何")
PATCH_WORDS = ("改", "调", "降", "升", "提高", "减少", "增加", "设为", "变", "换成")

LAYOUT_WORDS = {
    "飞翼": "flying_wing", "飞翼布局": "flying_wing", "flying wing": "flying_wing",
    "常规": "conventional", "常规布局": "conventional",
    "鸭式": "canard", "鸭翼": "canard", "canard": "canard",
    "无尾": "tailless", "tailless": "tailless",
}
PROPULSION_WORDS = {"电动": "electric", "电推": "electric", "油动": "combustion", "燃油": "combustion"}

PARAM_ALIASES = {
    "mtow": ("重量", "质量", "起飞重量", "mtow"),
    "cruise_speed": ("速度", "巡航", "speed"),
    "endurance": ("续航", "航时", "时间", "endurance"),
    "wingspan_limit": ("翼展", "span"),
}
UNIT_FACTORS = {"t": 1000.0, "吨": 1000.0, "kg": 1.0, "公斤": 1.0, "g": 0.001,
                "km/h": 1.0, "m/s": 3.6, "h": 1.0, "小时": 1.0, "min": 1 / 60, "分钟": 1 / 60,
                "m": 1.0, "米": 1.0}


def _number(text: str) -> float | None:
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    return float(match.group(1)) if match else None


def _param_in(text: str) -> str | None:
    lowered = text.lower()
    for name, aliases in PARAM_ALIASES.items():
        if any(alias in lowered for alias in aliases):
            return name
    return None


def _unit_in(text: str) -> float:
    lowered = text.lower()
    for unit in ("km/h", "m/s", "kg", "吨", "t", "小时", "min", "h", "米", "m", "g"):
        if unit in lowered:
            return UNIT_FACTORS[unit]
    return 1.0


def route_rules(text: str) -> PlanAction:
    lowered = text.lower()
    if any(word in lowered for word in FREEZE_WORDS):
        return PlanAction(intent="freeze", reason="要求冻结/锁定设计", confidence=0.9)
    if any(word in lowered for word in WHATIF_WORDS):
        param = _param_in(text)
        value = _number(text)
        overrides: dict[str, float] = {}
        if param and value is not None:
            overrides[param] = value * _unit_in(text) if param != "cruise_speed" else value
        return PlanAction(intent="whatif", overrides=overrides,
                          reason="假设性提问，只算不改", confidence=0.85)
    if any(word in lowered for word in ANALYSIS_WORDS):
        return PlanAction(intent="analysis", reason="要求运行分析", confidence=0.85)
    if any(word in lowered for word in DESIGN_WORDS):
        return PlanAction(intent="design", reason="提出整机设计目标", confidence=0.8)
    if any(word in lowered for word in ("布局", "改成", "换成", "变成")):
        for word, value in LAYOUT_WORDS.items():
            if word in lowered:
                return PlanAction(intent="patch", changes=[Change(name="layout", new=value)],
                                  reason="切换布局", confidence=0.85)
    if any(word in lowered for word in ("推进", "动力", "改成", "换成", "变成")):
        for word, value in PROPULSION_WORDS.items():
            if word in lowered:
                return PlanAction(intent="patch", changes=[Change(name="propulsion", new=value)],
                                  reason="切换推进方式", confidence=0.85)

    param = _param_in(text)
    value = _number(text)
    if param and value is not None and any(word in lowered for word in PATCH_WORDS):
        value = value * _unit_in(text)
        return PlanAction(intent="patch", changes=[Change(name=param, new=value)],
                          reason=f"调整 {PARAM_SPECS[param]['label']}", confidence=0.85)
    if any(word in lowered for word in QUESTION_WORDS):
        return PlanAction(intent="answer", reason="查询当前设计", confidence=0.7)
    return PlanAction(intent="answer", reason="未识别出明确动作，按查询处理", confidence=0.4)


PLANNER_PROMPT = """You plan ONE action for an aircraft design agent.
Return ONLY JSON:
{"intent": "answer" | "patch" | "whatif" | "analysis" | "design" | "freeze",
 "changes": [{"name": "<param>", "new": <number>}],
 "overrides": {"<param>": <number>},
 "reason": "short Chinese sentence",
 "confidence": 0.0-1.0}

Parameters (use exactly these names, values in display units):
- mtow (kg)
- cruise_speed (km/h)
- endurance (h)
- wingspan_limit (m)

Rules:
- "whatif" = hypothetical ("如果/假如"), do not change the design.
- "patch" = the user wants the design changed; put the target values in changes.
- "answer" = a question about the current design or results.
- "freeze" = freeze/export the design.
- Never invent parameters, numbers or results. If unsure, use "answer".
"""


def plan_turn(text: str, doc: Any, llm=None) -> PlanAction:
    """LLM first when available, rules as the fallback; both validated the same way."""
    fallback = route_rules(text)
    if llm is not None:
        try:
            payload = llm.json_object([
                {"role": "system", "content": PLANNER_PROMPT},
                {"role": "user", "content": text},
            ], max_tokens=900)
            action = _from_payload(payload, doc)
            if action is not None:
                return action
        except Exception:  # noqa: BLE001 - rules remain the planner of record
            pass
    return fallback


def _from_payload(payload: dict[str, Any], doc: Any) -> PlanAction | None:
    if not isinstance(payload, dict):
        return None
    intent = str(payload.get("intent") or "").strip()
    if intent not in ("answer", "patch", "whatif", "analysis", "design", "freeze", "script"):
        return None
    changes: list[Change] = []
    raw_changes = payload.get("changes")
    if isinstance(raw_changes, list):
        for item in raw_changes:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            new = item.get("new")
            if name not in PARAM_SPECS or not isinstance(new, (int, float)):
                continue
            changes.append(Change(name=name, new=float(new)))
    try:
        changes = normalize_changes(changes) if changes else []
    except ValueError:
        return None
    overrides: dict[str, float] = {}
    raw_overrides = payload.get("overrides")
    if isinstance(raw_overrides, dict):
        for name, value in raw_overrides.items():
            if name in PARAM_SPECS and isinstance(value, (int, float)):
                overrides[name] = float(value)
    if intent == "patch" and not changes:
        return None
    if intent == "whatif" and not overrides and not changes:
        return None
    confidence = payload.get("confidence")
    return PlanAction(
        intent=intent,  # type: ignore[arg-type]
        changes=changes,
        overrides=overrides,
        reason=str(payload.get("reason") or "")[:200],
        confidence=max(0.0, min(1.0, float(confidence))) if isinstance(confidence, (int, float)) else 0.6,
        source="llm",
    )


def describe(action: PlanAction) -> str:
    if action.intent == "patch":
        parts = []
        for change in action.changes:
            spec = PARAM_SPECS.get(change.name, {})
            if spec.get("kind") == "enum":
                parts.append(f"{spec.get('label', change.name)} → {change.new}")
            else:
                parts.append(f"{spec.get('label', change.name)} → {change.new:g}")
        return "；".join(parts)
    return action.reason or action.intent
