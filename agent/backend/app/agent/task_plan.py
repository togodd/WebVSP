"""Plans generated per task, executed step by step.

There is no fixed design pipeline. A turn produces a Plan: an ordered list of steps,
each naming a tool and its arguments. The executor runs them in order, records each
result, and stops at the first failure. Steps that write the model or run the solver
carry `requires_confirmation`, so the policy can gate them.

Today's tools:
- `inspect`      read the live model (geoms, parameters) from the page
- `query_param`  read one parameter from the live model
- `optimize`     sweep one design parameter against an objective, offline
- `apply_best`   write the best value back as a patch
- `analysis`     submit a VSPAERO run through the normal task runner
"""
from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

StepTool = Literal["inspect", "query_param", "optimize", "optimize_geom", "apply_best", "analysis"]
StepStatus = Literal["pending", "running", "done", "failed", "skipped", "blocked"]


class Step(BaseModel):
    id: str
    tool: StepTool
    args: dict[str, Any] = Field(default_factory=dict)
    description: str = ""
    requires_confirmation: bool = False
    status: StepStatus = "pending"
    result: dict[str, Any] | None = None
    error: str | None = None


class Plan(BaseModel):
    id: str
    project_id: str
    goal: str
    steps: list[Step] = Field(default_factory=list)
    reason: str = ""
    source: Literal["rules", "llm"] = "rules"


OBJECTIVES = {"ld": "lift_to_drag", "endurance": "endurance_h", "range": "range_km"}


def build_plan(text: str, design: dict[str, Any], intent: str) -> Plan:
    """Generate a plan for the task at hand; no stage order is assumed."""
    lowered = text.lower()
    steps: list[Step] = []

    if any(word in text for word in ("优化", "探索", "扫一遍", "最优")) and any(
            word in text for word in ("几何", "模型", "后掠", "展弦", "翼展")):
        target = _named_param(text) or "翼展"
        values = _values_for(target)
        steps = [
            Step(id="s1", tool="optimize_geom", description=f"对模型参数「{target}」扫描 {len(values)} 个值，最大化 L/D",
                 args={"param": target, "values": values, "objective": "ld"}),
        ]
        return Plan(id=uuid.uuid4().hex[:10], project_id=design.get("project_id", ""),
                    goal=text, steps=steps, reason="几何级参数扫描")

    if intent == "optimize" or any(word in text for word in ("优化", "探索", "扫一遍", "最优")):
        param = _param_in(text) or "cruise_speed"
        objective = "endurance"
        if any(word in text for word in ("升阻", "l/d", "气动效率")):
            objective = "ld"
        elif "航程" in text:
            objective = "range"
        low, high, count = _range_for(param, design)
        steps = [
            Step(id="s1", tool="optimize", description=f"在 {low:g}–{high:g} 内扫 {param}，目标 {objective}",
                 args={"param": param, "objective": objective, "low": low, "high": high, "steps": count}),
            Step(id="s2", tool="apply_best", description="采用最优点（写入设计文档）",
                 requires_confirmation=True, args={}),
        ]
        return Plan(id=uuid.uuid4().hex[:10], project_id=design.get("project_id", ""),
                    goal=text, steps=steps, reason="参数探索")

    if intent == "inspect_param" or any(word in text for word in ("参数", "几何", "导入")):
        target = _named_param(text)
        steps.append(Step(id="s1", tool="inspect", description="读取当前模型几何",
                          args={"target": target}))
        if target:
            steps.append(Step(id="s2", tool="query_param", description=f"读取参数 {target}",
                              args={"name": target}))
        return Plan(id=uuid.uuid4().hex[:10], project_id=design.get("project_id", ""),
                    goal=text, steps=steps, reason="查看导入模型")

    if intent == "analysis" or any(word in text for word in ("vspaero", "气动分析", "扫描")):
        alpha = _alpha_range(text)
        steps = [Step(id="s1", tool="analysis", description="运行 VSPAERO 扫描",
                      args={"mode": "sweep", "alpha_start": alpha[0], "alpha_end": alpha[1],
                            "alpha_npts": alpha[2], "mach": 0.05, "wake_iter": 12})]
        return Plan(id=uuid.uuid4().hex[:10], project_id=design.get("project_id", ""),
                    goal=text, steps=steps, reason="运行气动分析")

    steps = [Step(id="s1", tool="inspect", description="读取当前模型", args={})]
    return Plan(id=uuid.uuid4().hex[:10], project_id=design.get("project_id", ""),
                goal=text, steps=steps, reason="先看模型再决定")


PARAM_WORDS = {"cruise_speed": ("速度", "巡航"), "mtow": ("重量", "质量"),
               "endurance": ("续航", "航时"), "wingspan_limit": ("翼展", "展长")}


def _param_in(text: str) -> str | None:
    for name, words in PARAM_WORDS.items():
        if any(word in text for word in words):
            return name
    return None


def _named_param(text: str) -> str | None:
    for word in ("翼展", "面积", "展弦比", "长度", "直径", "后掠", "上反", "扭转"):
        if word in text:
            return word
    return None


def _range_for(param: str, design: dict[str, Any]) -> tuple[float, float, int]:
    current = None
    for item in design.get("params") or []:
        if item.get("name") == param:
            current = item.get("value")
    if current is None:
        current = 50.0 if param == "cruise_speed" else 1.0
    if param == "cruise_speed":
        return max(5.0, current * 0.6), current * 1.4, 9
    if param == "mtow":
        return current * 0.7, current * 1.3, 7
    if param == "endurance":
        return max(0.2, current * 0.8), current * 2.5, 7
    return current * 0.8, current * 1.2, 7


def _values_for(target: str) -> list[float]:
    if target in ("后掠",):
        return [0.0, 5.0, 10.0]
    if target in ("翼展",):
        return [3.0, 3.5, 4.0]
    if target in ("展弦比",):
        return [6.0, 8.0, 10.0]
    return [0.0, 2.0, 4.0]


def _alpha_range(text: str) -> tuple[float, float, int]:
    if "大" in text or "宽" in text:
        return -4.0, 16.0, 11
    return -2.0, 10.0, 7
