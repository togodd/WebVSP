"""Build the design report from stored artifacts.

The report never recomputes: every number comes from a recorded artifact, and the
evidence section lists the tool executions that produced it. The model may write the
executive summary, but any number it writes must already appear in the facts it was
given, otherwise the summary is rejected and the deterministic one is used.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class ReportData(BaseModel):
    project_id: str
    project_name: str
    generated_at: str
    stage: str
    requirements: dict[str, Any] | None = None
    comparison: dict[str, Any] | None = None
    sizing: dict[str, Any] | None = None
    geometry: dict[str, Any] | None = None
    sweep: dict[str, Any] | None = None
    performance: dict[str, Any] | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    revisions: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    summary: str = ""
    summary_source: str = "rules"
    warnings: list[str] = Field(default_factory=list)


SUMMARY_PROMPT = """Write a short executive summary (3-5 sentences, the user's language)
for an aircraft preliminary-design report.
Rules:
- Use ONLY the numbers present in the facts JSON. Do not compute or round new numbers.
- State what is established, what is uncertain, and whether the design is ready to freeze.
- No marketing language, no recommendations that require new data.
Return plain text.
"""


def collect(project: dict[str, Any], requirements: dict | None, comparison: dict | None,
            sizing: dict | None, geometry: dict | None, sweep: dict | None,
            performance: dict | None, constraints: dict, revisions: list[dict],
            evidence: list[dict]) -> ReportData:
    return ReportData(
        project_id=project.get("id", ""),
        project_name=project.get("name", ""),
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        stage=project.get("stage", ""),
        requirements=requirements,
        comparison=comparison,
        sizing=sizing,
        geometry=geometry,
        sweep=sweep,
        performance=performance,
        constraints=constraints,
        revisions=revisions,
        evidence=evidence,
        summary=deterministic_summary(sizing, sweep, performance, constraints),
    )


def deterministic_summary(sizing: dict | None, sweep: dict | None,
                          performance: dict | None, constraints: dict) -> str:
    parts: list[str] = []
    if sizing:
        parts.append(f"初步尺寸：机翼面积 {sizing.get('wing_area_m2')} m²，"
                     f"翼展 {sizing.get('span_m')} m，失速速度 {sizing.get('stall_speed_mps')} m/s。")
    if sweep:
        cases = sweep.get("cases") or []
        converged = [case for case in cases if case.get("converged")]
        parts.append(f"气动：{len(cases)} 个工况，{len(converged)} 个收敛。")
    if performance:
        parts.append(f"性能：L/D {performance.get('lift_to_drag')}，"
                     f"续航 {performance.get('endurance_h')} h，航程 {performance.get('range_km')} km。")
    blocking = constraints.get("blocking") or []
    parts.append("约束：全部满足，可冻结。" if not blocking else
                 "约束：" + "、".join(item.get("name", "") for item in blocking) + " 未满足。")
    return " ".join(parts)


def _facts(data: ReportData) -> dict[str, Any]:
    return {
        "sizing": data.sizing,
        "sweep": {"cases": len((data.sweep or {}).get("cases") or [])},
        "performance": data.performance,
        "constraints": {"blocking": [item.get("name") for item in data.constraints.get("blocking") or []]},
    }


def _numbers_in(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def llm_summary(client, data: ReportData) -> str | None:
    """Ask for a summary, but only accept numbers that already exist in the facts."""
    if client is None or not getattr(client.config, "configured", False):
        return None
    try:
        reply = client.chat([
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": json.dumps(_facts(data), ensure_ascii=False)},
        ], temperature=0.2, max_tokens=400)
    except Exception:  # noqa: BLE001 - the deterministic summary remains
        return None
    text = (reply.get("content") or "").strip()
    if not text:
        return None
    allowed = _numbers_in(json.dumps(_facts(data), ensure_ascii=False))
    if _numbers_in(text) - allowed:
        return None
    return text[:1200]


def _table(rows: list[list[Any]], header: list[str]) -> str:
    head = "".join(f"<th>{html.escape(str(cell))}</th>" for cell in header)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _section(title: str, content: str) -> str:
    return f"<section><h2>{html.escape(title)}</h2>{content}</section>"


def render_html(data: ReportData) -> str:
    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>{html.escape(data.project_name)} · 设计报告</title>",
        "<style>body{font:14px/1.6 system-ui,sans-serif;max-width:980px;margin:32px auto;padding:0 16px;color:#1d232b}"
        "h1{font-size:22px}h2{font-size:16px;margin-top:28px;border-bottom:1px solid #d8dee6;padding-bottom:4px}"
        "table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border:1px solid #d8dee6;padding:4px 8px;text-align:left}"
        "th{background:#f4f6f9}.meta{color:#5b6673}.warn{color:#9a6700}</style></head><body>",
        f"<h1>{html.escape(data.project_name)} · 飞机初步设计报告</h1>",
        f"<p class='meta'>project {html.escape(data.project_id)} · stage {html.escape(data.stage)} · "
        f"generated {html.escape(data.generated_at)}</p>",
    ]

    parts.append(_section("摘要", f"<p>{html.escape(data.summary)}</p>"
                                  f"<p class='meta'>来源：{html.escape(data.summary_source)}</p>"))

    if data.requirements:
        req = data.requirements
        aircraft = req.get("aircraft") or {}
        mission = req.get("mission") or {}
        rows = []
        for label, node in (("最大起飞重量", aircraft.get("mtow")),
                            ("巡航速度", mission.get("cruise_speed")),
                            ("续航", mission.get("endurance")),
                            ("有效载荷", mission.get("payload_mass"))):
            if isinstance(node, dict) and node.get("normalized_value") is not None:
                rows.append([label, f"{node['normalized_value']} {node.get('normalized_unit', '')}",
                             node.get("source", "user")])
        rows.append(["布局", str(aircraft.get("layout") or "—"), "user"])
        rows.append(["推进", str((req.get("propulsion") or {}).get("type") or "—"), "user"])
        parts.append(_section("需求", _table(rows, ["项目", "数值", "来源"])))

    if data.comparison:
        rows = []
        for result in data.comparison.get("results") or []:
            rows.append([result.get("concept_id"), result.get("wing_area_m2"),
                         result.get("stall_speed_mps"), result.get("cruise_power_w"),
                         result.get("lift_to_drag")])
        parts.append(_section("概念比较", _table(rows, ["方案", "面积 m²", "失速 m/s", "功率 W", "L/D"])))

    if data.sizing:
        sizing = data.sizing
        rows = [["机翼面积", f"{sizing.get('wing_area_m2')} m²"],
                ["翼展", f"{sizing.get('span_m')} m"],
                ["展弦比", sizing.get("aspect_ratio")],
                ["失速速度", f"{sizing.get('stall_speed_mps')} m/s"],
                ["巡航功率", f"{sizing.get('cruise_power_w')} W"],
                ["电池/燃油质量", f"{(sizing.get('mass') or {}).get('energy_storage_kg')} kg"]]
        parts.append(_section("初步尺寸", _table(rows, ["项目", "数值"])))

    if data.geometry:
        checks = (data.geometry.get("metadata") or {}).get("checks") or {}
        rows = [[key, "通过" if value else "未通过"] for key, value in checks.items()]
        parts.append(_section("几何检查", _table(rows, ["检查项", "结果"])))

    if data.sweep:
        rows = []
        for case in data.sweep.get("cases") or []:
            rows.append([case.get("alpha"), case.get("cl"), case.get("cd"),
                         case.get("ld"), "是" if case.get("converged") else "否"])
        parts.append(_section("气动扫描", _table(rows, ["alpha", "CL", "CD", "L/D", "收敛"])))

    if data.performance:
        perf = data.performance
        rows = [["所需 CL", perf.get("required_cl")], ["匹配攻角", perf.get("matched_alpha_deg")],
                ["L/D", perf.get("lift_to_drag")], ["巡航功率", f"{perf.get('cruise_power_w')} W"],
                ["续航", f"{perf.get('endurance_h')} h"], ["航程", f"{perf.get('range_km')} km"],
                ["失速速度", f"{perf.get('stall_speed_mps')} m/s"]]
        parts.append(_section("巡航性能", _table(rows, ["项目", "数值"])))

    if data.constraints.get("items"):
        rows = [[item.get("source"), item.get("name"), item.get("measured"),
                 item.get("limit"), item.get("status")] for item in data.constraints["items"]]
        parts.append(_section("约束", _table(rows, ["来源", "约束", "实测", "限值", "状态"])))

    if data.evidence:
        rows = [[item.get("tool_name"), ", ".join(item.get("api_calls") or []),
                 item.get("duration_ms")] for item in data.evidence[:40]]
        parts.append(_section("工具证据（前 40 条）", _table(rows, ["工具", "API", "耗时 ms"])))

    parts.append("</body></html>")
    return "".join(parts)
