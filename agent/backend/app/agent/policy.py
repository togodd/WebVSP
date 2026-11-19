"""How much confirmation an action needs.

The rule the user set: approvals should be as few as possible. Queries, what-ifs and
single-parameter changes run immediately (and are undoable); changes to a locked
constraint or several parameters at once ask inline; freezing and running a script ask
with a dialog.
"""
from __future__ import annotations

from typing import Literal

from app.agent.planner import PlanAction

Risk = Literal["auto", "inline", "modal"]


def classify(action: PlanAction, doc) -> tuple[Risk, str]:
    if action.intent in ("answer", "whatif", "analysis"):
        return "auto", "只读或试算"
    if action.intent == "design":
        return "auto", "设计流程自动执行，计划实时显示"
    if action.intent == "freeze":
        return "modal", "冻结后参数不可改，只能新建 revision"
    if action.intent == "script":
        return "modal", "脚本可能写入模型或文件"
    if action.intent == "patch":
        structural = {"layout", "propulsion"}
        touched = {change.name for change in action.changes}
        if touched & structural:
            return "inline", "改动结构参数：" + ", ".join(sorted(touched & structural))
        locked = {param.name for param in doc.params if param.locked}
        if touched & locked:
            return "inline", "改动涉及锁定参数：" + ", ".join(sorted(touched & locked))
        if len(action.changes) > 2:
            return "inline", f"一次改动 {len(action.changes)} 个参数"
        return "auto", "单参数改动可撤销"
    return "auto", ""


def requires_confirmation(action: PlanAction, doc) -> bool:
    risk, _ = classify(action, doc)
    return risk != "auto"
