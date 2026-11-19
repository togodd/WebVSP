"""Task and progress ledgers: what the agent intends to do and what it now knows.

The ledger is the design plan made explicit: every step has a status and the
evidence that closes it. The progress ledger is the other half: confirmed facts,
verified results and the risks that are still open. Both are stored per project so a
reload does not lose the thread.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.schemas import Requirements

TaskStatus = Literal["pending", "running", "done", "failed", "blocked", "skipped"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class LedgerTask(BaseModel):
    id: str
    name: str
    status: TaskStatus = "pending"
    depends_on: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    note: str = ""


class TaskLedger(BaseModel):
    id: str
    project_id: str
    goal: str
    revision_id: str | None = None
    status: Literal["proposed", "approved", "running", "done", "failed"] = "proposed"
    tasks: list[LedgerTask] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_now)
    approved_at: datetime | None = None


DESIGN_STEPS = [
    ("requirements", "确认并归一化需求"),
    ("concepts", "生成并比较概念方案"),
    ("sizing", "初步尺寸与质量预算"),
    ("geometry", "构建 OpenVSP 几何"),
    ("aero", "VSPAERO 扫描"),
    ("performance", "重量、性能与约束"),
]


def build_design_ledger(project_id: str, text: str, requirements: Requirements | None,
                        revision_id: str | None = None) -> TaskLedger:
    tasks: list[LedgerTask] = []
    previous: str | None = None
    for key, name in DESIGN_STEPS:
        task_id = f"task-{key}"
        tasks.append(LedgerTask(
            id=task_id, name=name,
            depends_on=[previous] if previous else [],
            status="pending",
        ))
        previous = task_id
    if requirements is not None:
        missing = requirements.missing_fields()
        if missing:
            tasks[0].status = "blocked"
            tasks[0].note = "缺少：" + ", ".join(missing)
    return TaskLedger(
        id=uuid.uuid4().hex[:12],
        project_id=project_id,
        goal=text,
        revision_id=revision_id,
        tasks=tasks,
    )


class Verification(BaseModel):
    name: str
    status: Literal["pass", "fail", "inconclusive"]
    detail: str
    evidence_id: str | None = None


class ProgressLedger(BaseModel):
    project_id: str
    facts: list[str] = Field(default_factory=list)
    verified: list[Verification] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    ready_to_freeze: bool = False


def build_progress(project_id: str, requirements: dict[str, Any] | None,
                   sizing: dict[str, Any] | None, geometry: dict[str, Any] | None,
                   sweep: dict[str, Any] | None, performance: dict[str, Any] | None,
                   constraints: dict[str, Any]) -> ProgressLedger:
    facts: list[str] = []
    verified: list[Verification] = []
    risks: list[str] = []
    next_steps: list[str] = []

    if requirements:
        for path, label in (
            (("aircraft", "mtow"), "最大起飞重量"),
            (("mission", "cruise_speed"), "巡航速度"),
            (("mission", "endurance"), "续航"),
            (("aircraft", "layout"), "布局"),
            (("propulsion", "type"), "推进方式"),
        ):
            node: Any = requirements
            for key in path:
                node = (node or {}).get(key) if isinstance(node, dict) else None
            if isinstance(node, dict) and node.get("normalized_value") is not None:
                unit = node.get("normalized_unit", "")
                facts.append(f"{label}：{node['normalized_value']} {unit}")
            elif isinstance(node, str):
                facts.append(f"{label}：{node}")

    if sizing:
        verified.append(Verification(
            name="初步尺寸", status="pass",
            detail=(f"面积 {sizing.get('wing_area_m2')} m²，翼展 {sizing.get('span_m')} m，"
                    f"失速 {sizing.get('stall_speed_mps')} m/s"),
        ))
        for item in sizing.get("constraints") or []:
            if item.get("status") == "violated":
                risks.append(f"尺寸约束不满足：{item.get('name')}")

    if geometry:
        checks = (geometry.get("metadata") or {}).get("checks") or {}
        failed = [key for key, ok in checks.items() if not ok]
        verified.append(Verification(
            name="几何", status="pass" if checks and not failed else "fail",
            detail="全部检查通过" if checks and not failed else f"未通过：{', '.join(failed)}",
        ))

    if sweep:
        cases = sweep.get("cases") or []
        converged = [case for case in cases if case.get("converged")]
        verified.append(Verification(
            name="VSPAERO 扫描", status="pass" if cases and len(converged) == len(cases) else "inconclusive",
            detail=f"{len(converged)}/{len(cases)} 个工况收敛",
        ))
        if cases and len(converged) < len(cases):
            risks.append(f"{len(cases) - len(converged)} 个工况未收敛")
        if not sweep.get("reference"):
            risks.append("扫描没有记录参考面积")

    if performance:
        verified.append(Verification(
            name="巡航性能", status="pass",
            detail=(f"L/D {performance.get('lift_to_drag')}，"
                    f"续航 {performance.get('endurance_h')} h，"
                    f"航程 {performance.get('range_km')} km"),
        ))
        for warning in performance.get("warnings") or []:
            risks.append(warning)

    blocking = constraints.get("blocking") or []
    for item in blocking:
        risks.append(f"约束阻塞：{item.get('name')}")

    if not sizing:
        next_steps.append("确认需求并运行初步尺寸")
    if not geometry:
        next_steps.append("构建 OpenVSP 几何")
    if not sweep:
        next_steps.append("运行 VSPAERO 扫描")
    if not performance:
        next_steps.append("计算巡航性能")
    if blocking:
        next_steps.append("处理阻塞约束")
    if not next_steps:
        next_steps.append("设计可以冻结，生成报告")

    return ProgressLedger(
        project_id=project_id,
        facts=facts,
        verified=verified,
        risks=risks,
        next_steps=next_steps,
        ready_to_freeze=bool(constraints.get("ready_to_freeze")),
    )


def ledger_payload(ledger: TaskLedger) -> str:
    return json.dumps(ledger.model_dump(mode="json"), ensure_ascii=False)
