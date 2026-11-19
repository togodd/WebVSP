"""Deterministic checks for each design stage.

A stage is only "done" when its verifier passes: geometry has all checks true, the
sweep has every case converged and a recorded reference, the performance result
covers the required CL. The progress ledger and the task ledger both read these
results, so a stage cannot be marked complete by optimism.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Verification(BaseModel):
    name: str
    status: str  # pass | fail | inconclusive
    detail: str
    evidence_id: str | None = None


def verify_sizing(sizing: dict[str, Any] | None) -> Verification:
    if not sizing:
        return Verification(name="初步尺寸", status="inconclusive", detail="尚未运行")
    violated = [item.get("name") for item in sizing.get("constraints") or []
                if item.get("status") == "violated"]
    detail = (f"面积 {sizing.get('wing_area_m2')} m²，翼展 {sizing.get('span_m')} m，"
              f"失速 {sizing.get('stall_speed_mps')} m/s")
    if violated:
        return Verification(name="初步尺寸", status="fail",
                            detail=detail + "；违反：" + ", ".join(violated))
    return Verification(name="初步尺寸", status="pass", detail=detail)


def verify_geometry(geometry: dict[str, Any] | None) -> Verification:
    if not geometry:
        return Verification(name="几何", status="inconclusive", detail="尚未构建")
    checks = (geometry.get("metadata") or {}).get("checks") or {}
    failed = [key for key, ok in checks.items() if not ok]
    if not checks:
        return Verification(name="几何", status="inconclusive", detail="没有检查记录")
    if failed:
        return Verification(name="几何", status="fail", detail="未通过：" + ", ".join(failed))
    return Verification(name="几何", status="pass", detail=f"{len(checks)} 项检查全部通过",
                        evidence_id=geometry.get("id"))


def verify_sweep(sweep: dict[str, Any] | None) -> Verification:
    if not sweep:
        return Verification(name="VSPAERO 扫描", status="inconclusive", detail="尚未运行")
    cases = sweep.get("cases") or []
    if not cases:
        return Verification(name="VSPAERO 扫描", status="fail", detail="没有工况")
    converged = [case for case in cases if case.get("converged")]
    reference = sweep.get("reference") or {}
    missing_reference = not reference.get("sref")
    detail = f"{len(converged)}/{len(cases)} 个工况收敛"
    if missing_reference:
        detail += "；缺少参考面积记录"
    if len(converged) < len(cases) or missing_reference:
        return Verification(name="VSPAERO 扫描", status="inconclusive", detail=detail)
    return Verification(name="VSPAERO 扫描", status="pass", detail=detail)


def verify_performance(performance: dict[str, Any] | None) -> Verification:
    if not performance:
        return Verification(name="巡航性能", status="inconclusive", detail="尚未计算")
    coverage = next((item for item in performance.get("constraints") or []
                     if item.get("name") == "cruise_cl_coverage"), None)
    detail = (f"L/D {performance.get('lift_to_drag')}，"
              f"续航 {performance.get('endurance_h')} h，"
              f"航程 {performance.get('range_km')} km")
    if coverage and coverage.get("status") != "satisfied":
        return Verification(name="巡航性能", status="inconclusive",
                            detail=detail + "；巡航 CL 未被扫描覆盖")
    return Verification(name="巡航性能", status="pass", detail=detail)


def verify_all(sizing: dict[str, Any] | None, geometry: dict[str, Any] | None,
               sweep: dict[str, Any] | None,
               performance: dict[str, Any] | None) -> list[Verification]:
    return [
        verify_sizing(sizing),
        verify_geometry(geometry),
        verify_sweep(sweep),
        verify_performance(performance),
    ]


def risks_from(verifications: list[Verification]) -> list[str]:
    return [f"{item.name}：{item.detail}" for item in verifications if item.status != "pass"]
