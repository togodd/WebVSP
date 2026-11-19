"""Answer a question about the current model without starting a design run.

Each query is a small plan over the same read-only tools; the answer always carries
the tool trace so it can be checked. Stored results are passed in as callables so
this module does not reach into the database itself.
"""
from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, Field

from app.compute.host import HostError
from app.tools.analysis import call_analysis_tool
from app.tools.registry import ToolContext, call_tool

LatestArtifact = Callable[[str], dict[str, Any] | None]
ConstraintSummary = Callable[[], dict[str, Any]]


class QueryTrace(BaseModel):
    tool: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: Any = None
    api_calls: list[str] = Field(default_factory=list)
    duration_ms: float | None = None
    error: str | None = None


class QueryAnswer(BaseModel):
    answer: str
    data: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    trace: list[QueryTrace] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _run(host: Any, name: str, arguments: dict[str, Any],
         context: ToolContext, trace: list[QueryTrace]) -> Any:
    try:
        execution = call_tool(name, host, arguments, context)
    except (HostError, Exception) as error:  # noqa: BLE001 - reported in the trace
        trace.append(QueryTrace(tool=name, inputs=arguments, error=str(error)))
        return None
    trace.append(QueryTrace(
        tool=name, inputs=arguments, outputs=execution.outputs,
        api_calls=execution.api_calls, duration_ms=execution.duration_ms,
    ))
    return execution.outputs


def _run_analysis(host: Any, name: str, arguments: dict[str, Any],
                  context: ToolContext, trace: list[QueryTrace]) -> Any:
    try:
        execution = call_analysis_tool(name, host, arguments, context)
    except (HostError, Exception) as error:  # noqa: BLE001
        trace.append(QueryTrace(tool=name, inputs=arguments, error=str(error)))
        return None
    trace.append(QueryTrace(
        tool=name, inputs=arguments, outputs=execution.outputs,
        api_calls=execution.api_calls, duration_ms=execution.duration_ms,
    ))
    return execution.outputs


def _mass_answer(host: Any, context: ToolContext, trace: list[QueryTrace]) -> QueryAnswer | None:
    result_id = _run(host, "run_mass_props", {}, context, trace)
    if not result_id:
        return None
    # The result manager names the entry Mass_Properties; the id returned by
    # ComputeMassProps can already be stale by the time we read it.
    latest = _run_analysis(host, "find_results", {"name": "Mass_Properties"}, context, trace)
    result_id = latest or result_id
    found: dict[str, Any] = {}
    for name in ("Total_Mass", "Comp_Mass"):
        try:
            execution = call_analysis_tool(
                "get_double_results", host,
                {"result_id": str(result_id), "data_name": name}, context)
        except Exception:  # noqa: BLE001 - an absent optional field is not an error
            continue
        trace.append(QueryTrace(
            tool="get_double_results", inputs={"result_id": str(result_id), "data_name": name},
            outputs=execution.outputs, api_calls=execution.api_calls,
            duration_ms=execution.duration_ms,
        ))
        if isinstance(execution.outputs, list) and execution.outputs:
            found[name] = execution.outputs
    if not found:
        return QueryAnswer(
            answer="质量结果已生成，但引擎没有返回可读的 Mass 字段。",
            data={"result_id": str(result_id)},
            trace=trace,
            warnings=["需要确认 ComputeMassProps 的结果字段名"],
        )
    name, values = next(iter(found.items()))
    total = values[0] if isinstance(values[0], (int, float)) else values
    warnings = []
    if isinstance(total, (int, float)) and total < 0.5:
        warnings.append("质量很小：表面几何默认没有质量属性，需要先设置材料/厚度")
    return QueryAnswer(
        answer=f"当前模型质量：{total} kg（ComputeMassProps / {name}）",
        data={"result_id": str(result_id), "field": name, "value": values},
        trace=trace,
        warnings=warnings,
    )


def _design_answer(text: str, design: dict[str, Any] | None,
                   trace: list[QueryTrace]) -> QueryAnswer | None:
    """A simple metric question is answered from the design document first."""
    if not design:
        return None
    sizing = design.get("sizing") or {}
    performance = design.get("performance") or {}
    if not sizing and design.get("requirements"):
        try:
            from app.agent.design_doc import sizing_of
            from app.domain.schemas import Requirements

            sizing = sizing_of(Requirements.model_validate(design["requirements"])).model_dump(mode="json")
        except Exception:  # noqa: BLE001 - incomplete requirements simply cannot be sized
            sizing = {}
    lowered = text.lower()

    def source(kind: str) -> list[QueryTrace]:
        return [QueryTrace(tool="design_doc", api_calls=[kind], duration_ms=0, error=None)]

    wants = {
        "mass": any(word in text for word in ("重量", "质量", "多重", "kg", "mass")),
        "span": any(word in text for word in ("翼展", "span")),
        "area": any(word in text for word in ("面积", "area")),
        "aspect": any(word in text for word in ("展弦比", "aspect")),
        "stall": any(word in text for word in ("失速", "stall")),
        "ld": any(word in text for word in ("升阻", "l/d", "ld", "气动效率")),
        "power": any(word in text for word in ("功率", "power")),
        "endurance": any(word in text for word in ("续航", "航时", "endurance")),
        "range": any(word in text for word in ("航程", "range")),
    }
    if not any(wants.values()):
        return None

    parts: list[str] = []
    data: dict[str, Any] = {}
    if wants["mass"] and sizing.get("mass"):
        mass = sizing["mass"]
        total = mass.get("total_kg")
        parts.append(f"设计总质量 {total} kg（结构 {mass.get('structure_kg')}、能源 {mass.get('energy_storage_kg')}）")
        data["mass"] = mass
    if wants["span"] and sizing.get("span_m") is not None:
        parts.append(f"翼展 {sizing['span_m']} m")
        data["span_m"] = sizing["span_m"]
    if wants["area"] and sizing.get("wing_area_m2") is not None:
        parts.append(f"机翼面积 {sizing['wing_area_m2']} m²")
        data["wing_area_m2"] = sizing["wing_area_m2"]
    if wants["aspect"] and sizing.get("aspect_ratio") is not None:
        parts.append(f"展弦比 {sizing['aspect_ratio']}")
        data["aspect_ratio"] = sizing["aspect_ratio"]
    if wants["stall"]:
        stall = performance.get("stall_speed_mps", sizing.get("stall_speed_mps"))
        if stall is not None:
            parts.append(f"失速速度 {stall} m/s")
            data["stall_speed_mps"] = stall
    if wants["ld"]:
        ld = performance.get("lift_to_drag", sizing.get("lift_to_drag"))
        if ld is not None:
            parts.append(f"L/D {ld}")
            data["lift_to_drag"] = ld
    if wants["power"]:
        power = performance.get("cruise_power_w", sizing.get("cruise_power_w"))
        if power is not None:
            parts.append(f"巡航功率 {power} W")
            data["cruise_power_w"] = power
    if wants["endurance"]:
        endurance = performance.get("endurance_h", sizing.get("endurance_h"))
        if endurance is not None:
            parts.append(f"续航 {endurance} h")
            data["endurance_h"] = endurance
    if wants["range"]:
        distance = performance.get("range_km", sizing.get("range_km"))
        if distance is not None:
            parts.append(f"航程 {distance} km")
            data["range_km"] = distance

    if not parts:
        return None
    note = "（来自当前设计；页面模型的质量属性需要先构建几何并设置材料）" if wants["mass"] else "（来自当前设计）"
    return QueryAnswer(
        answer="；".join(parts) + note,
        data=data,
        trace=source("sizing" if sizing else "performance"),
        warnings=["这是设计值；页面模型的质量属性需要先构建几何并设置材料"],
    )


def answer(
    text: str,
    host: Any,
    context: ToolContext,
    latest_artifact: LatestArtifact,
    constraint_summary: ConstraintSummary,
    design: dict[str, Any] | None = None,
) -> QueryAnswer:
    trace: list[QueryTrace] = []
    lowered = text.lower()

    design_answer = _design_answer(text, design, trace)
    if design_answer is not None:
        return design_answer

    if any(word in text for word in ("重量", "质量", "多重", "kg", "mass")):
        mass = _mass_answer(host, context, trace)
        if mass is not None:
            return mass

    if any(word in text for word in ("气动", "升阻", "阻力", "极曲线", "vspaero")) or "cl" in lowered:
        sweep = latest_artifact("aero_result")
        if sweep and sweep.get("mode") == "sweep":
            cases = [case for case in (sweep.get("cases") or []) if case.get("ld") is not None]
            best = max(cases, key=lambda case: case["ld"]) if cases else None
            return QueryAnswer(
                answer=(f"最近一次扫描：{len(sweep.get('cases') or [])} 个工况，"
                        f"最大 L/D {best['ld']:.2f} @ alpha {best['alpha']}°"
                        if best else "最近一次扫描没有可用工况。"),
                data={"cases": sweep.get("cases"), "reference": sweep.get("reference")},
                trace=trace,
            )

    if any(word in text for word in ("续航", "航程", "性能")):
        performance = latest_artifact("performance")
        if performance:
            return QueryAnswer(
                answer=(f"巡航性能：L/D {performance.get('lift_to_drag')}，"
                        f"续航 {performance.get('endurance_h')} h，"
                        f"航程 {performance.get('range_km')} km"),
                data=performance,
                trace=trace,
            )

    if any(word in text for word in ("约束", "超限", "满足")):
        summary = constraint_summary()
        blocking = summary.get("blocking") or []
        return QueryAnswer(
            answer=("全部约束满足，可冻结。" if not blocking
                    else f"{len(blocking)} 项约束阻塞：" + ", ".join(item["name"] for item in blocking)),
            data=summary,
            trace=trace,
        )

    if host is None:
        return QueryAnswer(
            answer="这个问题需要页面里的 OpenVSP 会话；当前没有连接页面，所以只能读设计文档里的值。",
            data={}, trace=trace,
            warnings=["连接页面后才能查询几何、质量属性等实时数据"],
        )
    snapshot = _run(host, "model_snapshot", {}, context, trace)
    if snapshot:
        geoms = snapshot.get("geoms") or []
        names = ", ".join(geom.get("name", "?") for geom in geoms[:8])
        return QueryAnswer(
            answer=f"当前模型有 {len(geoms)} 个几何：{names or '（空）'}",
            data=snapshot,
            trace=trace,
        )
    return QueryAnswer(answer="没有可读取的当前模型信息。", trace=trace,
                       warnings=["WebVSP host 未连接"])
