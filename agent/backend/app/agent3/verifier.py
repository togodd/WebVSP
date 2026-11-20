"""Deterministic checks over stored artifacts.

A model may say "the sweep converged" and be wrong. These checks answer the same
questions from the numbers: every case converged, a reference area was recorded, the
swept CL range covers the cruise requirement, the mass budget closes, geometry checks
pass. The result is evidence a report can cite and a prompt can show, so "verified"
stops being a word the model can use on its own.
"""
from __future__ import annotations

import json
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


def verify_sweep(sweep: dict[str, Any] | None, required_cl: float | None) -> Verification:
    if not sweep:
        return Verification(name="aero", status="inconclusive", detail="还没有扫描结果")
    cases = sweep.get("cases") or []
    if not cases:
        return Verification(name="aero", status="fail", detail="扫描没有任何工况")
    converged = [case for case in cases if case.get("converged")]
    reference = (sweep.get("reference") or {}).get("sref")
    findings = []
    if len(converged) != len(cases):
        findings.append(f"{len(cases) - len(converged)}/{len(cases)} 个工况未收敛")
    if not reference:
        findings.append("没有记录参考面积")
    cls = [float(case["cl"]) for case in cases if case.get("cl") is not None]
    if required_cl is not None and cls:
        if not (min(cls) <= required_cl <= max(cls)):
            findings.append(f"所需 CL {required_cl:.3f} 不在扫描范围 {min(cls):.2f}–{max(cls):.2f}")
    if not cls:
        findings.append("扫描没有 CL 数据")
    status = "pass" if not findings else ("fail" if not cls or not reference else "inconclusive")
    return Verification(name="aero", status=status,
                        detail="；".join(findings) or f"{len(cases)} 个工况全部收敛且覆盖巡航 CL",
                        evidence=sweep.get("artifact_id"))


def verify_sizing(sizing: dict[str, Any] | None, requirements: dict[str, Any] | None) -> Verification:
    if not sizing:
        return Verification(name="sizing", status="inconclusive", detail="还没有尺寸结果")
    mass = sizing.get("mass") or {}
    error = mass.get("closure_error_fraction")
    findings = []
    if isinstance(error, (int, float)) and abs(error) > 0.02:
        findings.append(f"质量闭合误差 {error * 100:.1f}%")
    violations = [item.get("name") for item in sizing.get("constraints") or []
                  if item.get("status") == "violated"]
    if violations:
        findings.append("违反约束：" + ", ".join(str(name) for name in violations))
    return Verification(name="sizing", status="pass" if not findings else "fail",
                        detail="；".join(findings) or
                        f"质量闭合，面积 {sizing.get('wing_area_m2')} m²")


def verify_performance(performance: dict[str, Any] | None) -> Verification:
    if not performance:
        return Verification(name="performance", status="inconclusive", detail="还没有性能结果")
    coverage = next((item for item in performance.get("constraints") or []
                     if item.get("name") == "cruise_cl_coverage"), None)
    if coverage is None:
        return Verification(name="performance", status="inconclusive",
                            detail="性能结果缺少巡航 CL 覆盖检查")
    if coverage.get("status") != "satisfied":
        return Verification(name="performance", status="inconclusive",
                            detail="巡航 CL 未被扫描覆盖，性能属于外推")
    return Verification(name="performance", status="pass",
                        detail=(f"L/D {performance.get('lift_to_drag')}，"
                                f"续航 {performance.get('endurance_h')} h"))


def verify_project(state: Any, project_id: str) -> VerificationReport:
    """Run every check against the newest artifact of each kind."""
    from app.agent3.knowledge import search  # noqa: F401 - keeps the import graph warm

    artifacts = state.database.list_artifacts(project_id)
    geometry = state._latest_geometry(project_id)
    sweep = state._latest_sweep(project_id)
    sizing = state.database.get_sizing(project_id)
    performance = next((_artifact_json(state, artifact) for artifact in reversed(artifacts)
                        if artifact.type == "performance"), None)
    required_cl = None
    if performance:
        required_cl = performance.get("required_cl")
    items = [
        verify_geometry(geometry),
        verify_sweep(sweep, required_cl),
        verify_sizing(sizing, state.database.get_requirements(project_id)),
        verify_performance(performance),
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
