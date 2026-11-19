"""Render the report as a PDF and bundle the design package.

PDF is intentionally plain: headings, paragraphs and tables from the same ReportData
the HTML uses, so the two documents cannot disagree. The package is a zip of the
report plus every artifact a reader needs to audit it, with a manifest that names the
runtime and the revisions.
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from typing import Any

from app.agent.report import ReportData, render_html

try:  # reportlab is optional: the HTML report works without it
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
except Exception:  # pragma: no cover - only when the dependency is absent
    colors = None  # type: ignore[assignment]
    A4 = None  # type: ignore[assignment]
    getSampleStyleSheet = None  # type: ignore[assignment]
    mm = 1  # type: ignore[assignment]
    Paragraph = SimpleDocTemplate = Spacer = Table = TableStyle = None  # type: ignore[assignment]


def available() -> bool:
    return getSampleStyleSheet is not None


def render_pdf(data: ReportData) -> bytes | None:
    if not available():
        return None
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, title=f"{data.project_name} design report",
                                 author="WebVSP Agent", leftMargin=18 * mm, rightMargin=18 * mm,
                                 topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    story: list[Any] = [
        Paragraph(f"{_esc(data.project_name)} · 飞机初步设计报告", styles["Title"]),
        Paragraph(f"project {_esc(data.project_id)} · stage {_esc(data.stage)} · "
                  f"generated {_esc(data.generated_at)}", styles["Normal"]),
        Spacer(1, 6 * mm),
        Paragraph("摘要", styles["Heading2"]),
        Paragraph(_esc(data.summary), styles["Normal"]),
    ]

    if data.sizing:
        s = data.sizing
        story += [Spacer(1, 4 * mm), Paragraph("初步尺寸", styles["Heading2"]),
                  _table([["项目", "数值"],
                          ["机翼面积", f"{s.get('wing_area_m2')} m²"],
                          ["翼展", f"{s.get('span_m')} m"],
                          ["展弦比", str(s.get("aspect_ratio"))],
                          ["失速速度", f"{s.get('stall_speed_mps')} m/s"],
                          ["巡航功率", f"{s.get('cruise_power_w')} W"]])]

    if data.sweep and data.sweep.get("cases"):
        rows = [["alpha", "CL", "CD", "L/D", "收敛"]]
        for case in data.sweep["cases"]:
            rows.append([str(case.get("alpha")), _num(case.get("cl")), _num(case.get("cd")),
                         _num(case.get("ld")), "是" if case.get("converged") else "否"])
        story += [Spacer(1, 4 * mm), Paragraph("气动扫描", styles["Heading2"]), _table(rows)]

    if data.performance:
        p = data.performance
        story += [Spacer(1, 4 * mm), Paragraph("巡航性能", styles["Heading2"]),
                  _table([["项目", "数值"],
                          ["所需 CL", _num(p.get("required_cl"))],
                          ["L/D", _num(p.get("lift_to_drag"))],
                          ["巡航功率", f"{p.get('cruise_power_w')} W"],
                          ["续航", f"{p.get('endurance_h')} h"],
                          ["航程", f"{p.get('range_km')} km"]])]

    if data.constraints.get("items"):
        rows = [["来源", "约束", "实测", "限值", "状态"]]
        for item in data.constraints["items"]:
            rows.append([str(item.get("source")), str(item.get("name")), _num(item.get("measured")),
                         _num(item.get("limit")), str(item.get("status"))])
        story += [Spacer(1, 4 * mm), Paragraph("约束", styles["Heading2"]), _table(rows)]

    document.build(story)
    return buffer.getvalue()


def _esc(text: Any) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _num(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4g}"
    return "—" if value is None else str(value)


def _table(rows: list[list[str]]) -> Any:
    table = Table(rows, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f2f5")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c8ced6")),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return table


def build_package(data: ReportData, artifacts: list[dict[str, Any]], revision: dict | None,
                  runtime: dict[str, Any] | None = None) -> bytes:
    """Zip the report, the artifacts it cites and a manifest."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("report.html", render_html(data))
        pdf = render_pdf(data)
        if pdf:
            archive.writestr("report.pdf", pdf)
        archive.writestr("design_state.json", json.dumps({
            "project_id": data.project_id,
            "project_name": data.project_name,
            "stage": data.stage,
            "requirements": data.requirements,
            "sizing": data.sizing,
            "performance": data.performance,
            "constraints": data.constraints,
            "summary": data.summary,
            "summary_source": data.summary_source,
        }, ensure_ascii=False, indent=2))
        archive.writestr("revisions.json", json.dumps(data.revisions, ensure_ascii=False, indent=2))
        archive.writestr("evidence.json", json.dumps(data.evidence, ensure_ascii=False, indent=2))
        for artifact in artifacts:
            name = artifact.get("name") or f"{artifact.get('id')}.bin"
            data_bytes = artifact.get("bytes") or b""
            archive.writestr(f"artifacts/{name}", data_bytes)
        archive.writestr("manifest.json", json.dumps({
            "format": "webvsp-design-package/1",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "project_id": data.project_id,
            "revision": revision,
            "runtime": runtime or {},
            "artifacts": [{"name": item.get("name"), "type": item.get("type"),
                           "sha256": item.get("sha256")} for item in artifacts],
        }, ensure_ascii=False, indent=2))
    return buffer.getvalue()
