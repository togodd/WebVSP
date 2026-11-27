"""Deterministic checks over stored artifacts.

A model may say "the sweep converged" and be wrong. These checks answer the same
questions from the numbers: every case converged, a reference area was recorded, the
swept CL range covers the cruise requirement, the mass budget closes, geometry checks
pass. The result is evidence a report can cite and a prompt can show, so "verified"
stops being a word the model can use on its own.
"""
from __future__ import annotations

import json
import math
from typing import Any

from pydantic import BaseModel, Field


class Verification(BaseModel):
    name: str
    status: str  # pass | fail | inconclusive
    detail: str
    evidence: str | None = None


class VerificationReport(BaseModel):
    project_id: str
    items: list[Verification] = Field(default_factory=list)
    ready: bool = False

    def summary(self) -> str:
        counts: dict[str, int] = {}
        for item in self.items:
            counts[item.status] = counts.get(item.status, 0) + 1
        return "，".join(f"{key} {value}" for key, value in sorted(counts.items())) or "无"


def _artifact_json(state: Any, artifact: Any) -> dict[str, Any] | None:
    try:
        return json.loads(state.artifacts.read_bytes(artifact.content_hash))
    except Exception:  # noqa: BLE001 - binary artifacts are not data
        return None


def verify_geometry(geometry: dict[str, Any] | None) -> Verification:
    if geometry is None:
        return Verification(name="geometry", status="inconclusive", detail="还没有几何")
    checks = (geometry.get("metadata") or {}).get("checks") or {}
    if not checks:
        return Verification(name="geometry", status="inconclusive",
                            detail="几何没有检查记录", evidence=geometry.get("id"))
    failed = [key for key, ok in checks.items() if not ok]
    if failed:
        return Verification(name="geometry", status="fail",
                            detail="未通过：" + ", ".join(failed), evidence=geometry.get("id"))
    return Verification(name="geometry", status="pass",
                        detail=f"{len(checks)} 项检查全部通过", evidence=geometry.get("id"))


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def verify_sweep(sweep: dict[str, Any] | None, required_cl: float | None) -> Verification:
    evidence = (sweep or {}).get("artifact_id")
    def outcome(status, detail):
        return Verification(name="aero", status=status, detail=detail, evidence=evidence)

    if not sweep or not (cases := sweep.get("cases")):
        return outcome("inconclusive", "还没有完整扫描结果")
    reference = (sweep.get("reference") or {}).get("sref")
    if not _number(reference) or reference <= 0:
        return outcome("fail", "没有记录有效参考面积")
    if any(_number(case.get("cd")) and case["cd"] <= 0 for case in cases):
        return outcome("fail", "有工况的阻力系数非正")
    if any(case.get("converged") is not True or not _number(case.get("cl")) or not _number(case.get("cd")) for case in cases):
        return outcome("inconclusive", "扫描缺少完整的收敛、CL 或 CD 数据")
    if not _number(required_cl):
        return outcome("inconclusive", "缺少已知巡航所需 CL，无法判断覆盖")
    cls = [case["cl"] for case in cases]
    if not (min(cls) <= required_cl <= max(cls)):
        return outcome("inconclusive", f"所需 CL {required_cl:.3f} 不在扫描范围 {min(cls):.2f}–{max(cls):.2f}")
    return outcome("pass", f"{len(cases)} 个工况记录为收敛且覆盖巡航 CL；不等于完成物理验证")


def _constraints(rows: list[dict[str, Any]], required: set[str]) -> tuple[list[str], list[str]]:
    by_name = {row.get("name"): row for row in rows if row.get("severity", "hard") == "hard"}
    failed = [key for key, row in by_name.items() if row.get("status") == "violated"]
    missing = sorted((required - set(by_name)) | {key for key, row in by_name.items()
                     if key is not None and (row.get("status") not in {"satisfied", "violated", "not_applicable"}
                         or key in required and row.get("status") == "not_applicable")})
    return failed, missing


def verify_sizing(sizing: dict[str, Any] | None, requirements: dict[str, Any] | None) -> Verification:
    if not sizing:
        return Verification(name="sizing", status="inconclusive", detail="还没有尺寸结果")
    mass = sizing.get("mass") or {}
    error = mass.get("closure_error_fraction")
    needed = {"mass_budget", "mass_closure"}
    if requirements:
        aircraft, mission = requirements.get("aircraft") or {}, requirements.get("mission") or {}
        if aircraft.get("wingspan_limit"):
            needed.add("wingspan")
        if mission.get("cruise_speed"):
            needed.add("cruise_above_stall")
    failed, missing = _constraints(sizing.get("constraints") or [], needed)
    if _number(error) and error > .02:
        failed.append(f"质量超限 {error * 100:.1f}%")
    if failed:
        return Verification(name="sizing", status="fail", detail="违反约束：" + ", ".join(map(str, failed)))
    if not _number(error) or not _number(mass.get("total_kg")) or mass["total_kg"] <= 0:
        missing.append("实际质量或闭合误差")
    area = sizing.get("wing_area_m2")
    if not _number(area) or area <= 0:
        missing.append("有效翼面积")
    if missing:
        return Verification(name="sizing", status="inconclusive", detail="缺少证据：" + ", ".join(missing))
    return Verification(name="sizing", status="pass", detail=f"已记录质量预算，面积 {area} m²")


def verify_performance(performance: dict[str, Any] | None) -> Verification:
    if not performance:
        return Verification(name="performance", status="inconclusive", detail="还没有性能结果")
    evidence = performance.get("artifact_id")
    failed, missing = _constraints(performance.get("constraints") or [], {"cruise_cl_coverage"})
    if failed:
        return Verification(name="performance", status="fail", detail="违反约束：" + ", ".join(map(str, failed)), evidence=evidence)
    if missing or not _number(performance.get("lift_to_drag")) or not _number(performance.get("endurance_h")):
        return Verification(name="performance", status="inconclusive", detail="缺少有效巡航覆盖、升阻比、续航或其他约束证据", evidence=evidence)
    return Verification(name="performance", status="pass",
                        detail=f"L/D {performance['lift_to_drag']}，续航 {performance['endurance_h']} h", evidence=evidence)


def verify_project(state: Any, project_id: str) -> VerificationReport:
    """Run every check against the newest artifact of each kind."""
    artifacts = state.database.list_artifacts(project_id)
    geometry = state._latest_geometry(project_id)
    sweep = state._latest_sweep(project_id)
    sizing = state.database.get_sizing(project_id)
    performance_artifact = next((artifact for artifact in reversed(artifacts) if artifact.type == "performance"), None)
    performance = _artifact_json(state, performance_artifact) if performance_artifact else None
    if performance:
        performance = {**performance, "artifact_id": performance_artifact.id}
    linked = bool(performance and sweep and geometry and sweep.get("artifact_id")
                  and (performance_artifact.metadata or {}).get("sweep_artifact_id") == sweep["artifact_id"]
                  and (performance_artifact.metadata or {}).get("geometry_artifact_id") == geometry["id"])
    required_cl = performance.get("required_cl") if linked else None
    items = [
        verify_geometry(geometry),
        verify_sweep(sweep, required_cl),
        verify_sizing(sizing, state.database.get_requirements(project_id)),
        (Verification(name="performance", status="inconclusive", detail="性能记录未关联所选的几何及扫描",
                      evidence=performance.get("artifact_id")) if performance and not linked else verify_performance(performance)),
    ]
    return VerificationReport(project_id=project_id, items=items,
                              ready=all(item.status == "pass" for item in items))


def save(store: Any, report: VerificationReport) -> None:
    with store._connect() as connection:
        connection.execute("DELETE FROM a3_verifications WHERE project_id = ?",
                           (report.project_id,))
        for item in report.items:
            connection.execute(
                "INSERT INTO a3_verifications (project_id, name, status, detail, evidence,"
                " checked_at) VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (report.project_id, item.name, item.status, item.detail, item.evidence))


def latest(store: Any, project_id: str) -> VerificationReport | None:
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT name, status, detail, evidence FROM a3_verifications"
            " WHERE project_id = ? ORDER BY rowid", (project_id,)).fetchall()
    if not rows:
        return None
    items = [Verification(name=row["name"], status=row["status"], detail=row["detail"],
                          evidence=row["evidence"]) for row in rows]
    return VerificationReport(project_id=project_id, items=items,
                              ready=all(item.status == "pass" for item in items))
