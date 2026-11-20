"""Reports built from artifacts: HTML, PDF and a design package.

Nothing here recomputes. Every number comes from a stored artifact and every claim is
paired with the verifier's result, so a reader can tell a measured result from an
unverified one. The model may write the summary paragraph only.
"""
from __future__ import annotations

import html
import io
import json
import zipfile
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from app.agent3.verifier import VerificationReport, verify_project


class ReportData(BaseModel):
    project_id: str
    project_name: str
    generated_at: str
    requirements: dict[str, Any] | None = None
    sizing: dict[str, Any] | None = None
    geometry: dict[str, Any] | None = None
    sweep: dict[str, Any] | None = None
    performance: dict[str, Any] | None = None
    verifications: list[dict[str, Any]] = Field(default_factory=list)
    constraints: list[dict[str, Any]] = Field(default_factory=list)
    assets: list[dict[str, Any]] = Field(default_factory=list)
    summary: str = ""


def collect(state: Any, project_id: str) -> tuple[ReportData, VerificationReport]:
    project = state.database.get_project(project_id)
    report = verify_project(state, project_id)
    artifacts = state.database.list_artifacts(project_id)
    performance = next((json.loads(state.artifacts.read_bytes(artifact.content_hash))
                        for artifact in reversed(artifacts) if artifact.type == "performance"),
                       None)
    with state.a3store._connect() as connection:
        assets = [dict(row) for row in connection.execute(
            "SELECT name, revision, units, created_at FROM a3_assets WHERE project_id = ?"
            " ORDER BY created_at DESC", (project_id,))]
    data = ReportData(
        project_id=project_id,
        project_name=project.name if project else project_id,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        requirements=state.database.get_requirements(project_id),
        sizing=state.database.get_sizing(project_id),
        geometry=state._latest_geometry(project_id),
        sweep=state._latest_sweep(project_id),
        performance=performance,
        verifications=[item.model_dump(mode="json") for item in report.items],
        constraints=(state.constraint_summary(project_id) or {}).get("items") or [],
        assets=assets,
        summary=_summary(report, performance),
    )
    return data, report


def _summary(report: VerificationReport, performance: dict[str, Any] | None) -> str:
    parts = [f"验证：{report.summary()}。"]
    if performance:
        parts.append(f"巡航 L/D {performance.get('lift_to_drag')}，"
                     f"续航 {performance.get('endurance_h')} h。")
    if report.ready:
        parts.append("全部检查通过。")
    else:
        failing = [item.name for item in report.items if item.status != "pass"]
        parts.append("未通过或未验证：" + ", ".join(failing) + "。")
    return "".join(parts)


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _table(rows: list[list[Any]], header: list[str]) -> str:
    head = "".join(f"<th>{_esc(cell)}</th>" for cell in header)
    body = "".join("<tr>" + "".join(f"<td>{_esc(cell)}</td>" for cell in row) + "</tr>"
                   for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def render_html(data: ReportData) -> str:
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>{_esc(data.project_name)} · 设计报告</title>",
        "<style>body{font:14px/1.6 system-ui,sans-serif;max-width:960px;margin:32px auto;"
        "padding:0 16px;color:#1d232b}h1{font-size:22px}h2{font-size:16px;margin-top:26px;"
        "border-bottom:1px solid #d8dee6;padding-bottom:4px}table{border-collapse:collapse;"
        "width:100%;margin:8px 0}th,td{border:1px solid #d8dee6;padding:4px 8px;text-align:left}"
        "th{background:#f4f6f9}.meta{color:#5b6673}.pass{color:#2f6f3e}.fail{color:#9c2b2b}"
        ".inconclusive{color:#8a6d1f}</style></head><body>",
        f"<h1>{_esc(data.project_name)} · 飞机初步设计报告</h1>",
        f"<p class='meta'>project {_esc(data.project_id)} · generated {_esc(data.generated_at)}</p>",
        f"<h2>摘要</h2><p>{_esc(data.summary)}</p>",
        "<h2>验证状态</h2>",
        _table([[item["name"], item["status"], item["detail"]] for item in data.verifications],
               ["检查项", "状态", "说明"]),
    ]

    if data.requirements:
        aircraft = data.requirements.get("aircraft") or {}
        mission = data.requirements.get("mission") or {}
        rows = []
        for label, node in (("最大起飞重量", aircraft.get("mtow")),
                            ("巡航速度", mission.get("cruise_speed")),
                            ("续航", mission.get("endurance"))):
            if isinstance(node, dict) and node.get("normalized_value") is not None:
                rows.append([label, f"{node['normalized_value']} {node.get('normalized_unit', '')}"])
        rows.append(["布局", aircraft.get("layout") or "—"])
        parts += ["<h2>需求</h2>", _table(rows, ["项目", "数值"])]

    if data.sizing:
        sizing = data.sizing
        rows = [["机翼面积", f"{sizing.get('wing_area_m2')} m²"],
                ["翼展", f"{sizing.get('span_m')} m"],
                ["展弦比", sizing.get("aspect_ratio")],
                ["失速速度", f"{sizing.get('stall_speed_mps')} m/s"],
                ["总质量", f"{(sizing.get('mass') or {}).get('total_kg')} kg"]]
        parts += ["<h2>初步尺寸</h2>", _table(rows, ["项目", "数值"])]

    if data.geometry:
        checks = (data.geometry.get("metadata") or {}).get("checks") or {}
        parts += ["<h2>几何检查</h2>",
                  _table([[key, "通过" if ok else "未通过"] for key, ok in checks.items()],
                         ["检查项", "结果"])]

    if data.sweep:
        cases = data.sweep.get("cases") or []
        parts += ["<h2>气动扫描</h2>",
                  _table([[case.get("alpha"), case.get("cl"), case.get("cd"),
                           "是" if case.get("converged") else "否"] for case in cases],
                         ["alpha", "CL", "CD", "收敛"])]

    if data.performance:
        performance = data.performance
        parts += ["<h2>巡航性能</h2>",
                  _table([["所需 CL", performance.get("required_cl")],
                          ["L/D", performance.get("lift_to_drag")],
                          ["续航", f"{performance.get('endurance_h')} h"],
                          ["航程", f"{performance.get('range_km')} km"]], ["项目", "数值"])]

    if data.constraints:
        parts += ["<h2>约束</h2>",
                  _table([[item.get("source"), item.get("name"), item.get("measured"),
                           item.get("limit"), item.get("status")] for item in data.constraints],
                         ["来源", "约束", "实测", "限值", "状态"])]

    if data.assets:
        parts += ["<h2>几何资产</h2>",
                  _table([[item["name"], f"r{item['revision']}", item["units"]]
                          for item in data.assets], ["名称", "版本", "单位"])]

    parts.append("</body></html>")
    return "".join(parts)


def render_pdf(data: ReportData) -> bytes | None:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except Exception:  # noqa: BLE001 - PDF is optional, HTML is not
        return None

    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, title=f"{data.project_name} design report",
                                 leftMargin=18 * mm, rightMargin=18 * mm,
                                 topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    story: list[Any] = [
        Paragraph(f"{_esc(data.project_name)} · 飞机初步设计报告", styles["Title"]),
        Paragraph(f"project {_esc(data.project_id)} · {_esc(data.generated_at)}", styles["Normal"]),
        Spacer(1, 6 * mm),
        Paragraph("摘要", styles["Heading2"]),
        Paragraph(_esc(data.summary), styles["Normal"]),
        Spacer(1, 4 * mm),
        Paragraph("验证状态", styles["Heading2"]),
    ]

    def table(rows: list[list[Any]]) -> Any:
        view = Table(rows, hAlign="LEFT")
        view.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f2f5")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c8ced6")),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
        ]))
        return view

    story.append(table([["检查项", "状态", "说明"]] +
                       [[item["name"], item["status"], item["detail"][:80]]
                        for item in data.verifications]))
    if data.performance:
        story += [Spacer(1, 4 * mm), Paragraph("巡航性能", styles["Heading2"]),
                  table([["项目", "数值"],
                         ["所需 CL", str(data.performance.get("required_cl"))],
                         ["L/D", str(data.performance.get("lift_to_drag"))],
                         ["续航", f"{data.performance.get('endurance_h')} h"]])]
    document.build(story)
    return buffer.getvalue()


def build_package(data: ReportData, artifacts: list[dict[str, Any]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("report.html", render_html(data))
        pdf = render_pdf(data)
        if pdf:
            archive.writestr("report.pdf", pdf)
        archive.writestr("design_state.json", json.dumps(data.model_dump(mode="json"),
                                                         ensure_ascii=False, indent=2))
        for artifact in artifacts:
            archive.writestr(f"artifacts/{artifact['name']}", artifact["bytes"])
        archive.writestr("manifest.json", json.dumps({
            "format": "webvsp-design-package/2",
            "generated_at": data.generated_at,
            "project_id": data.project_id,
            "verified": all(item["status"] == "pass" for item in data.verifications),
            "artifacts": [{"name": item["name"], "sha256": item["sha256"]} for item in artifacts],
        }, ensure_ascii=False, indent=2))
    return buffer.getvalue()
