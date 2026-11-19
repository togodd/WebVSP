"""The WebVSP tool set exposed to the agent.

Each tool validates its own arguments and returns a compact result with a summary
for the UI and data for the model. Tools never reach into the page directly: they
go through the existing ComputeHost and the existing task runner.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agent3.models import MemoryItem, ToolResult, ToolSpec
from app.agent3.tools import Registry


def _sweep_for_task(state: Any, project_id: str, task_id: str) -> dict[str, Any] | None:
    """The sweep artifact produced by exactly this task, or None."""
    store = getattr(state, "a3store", None)
    for artifact in reversed(state.database.list_artifacts(project_id)):
        if artifact.type != "aero_result":
            continue
        if (artifact.metadata or {}).get("task_id") != task_id:
            continue
        data = json.loads(state.artifacts.read_bytes(artifact.content_hash))
        if data.get("mode") == "sweep":
            return data
    return None


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [],
            "additionalProperties": False}


def build_registry(runtime: Any, project_id: str) -> Registry:
    registry = Registry()
    state = runtime.state
    store = runtime.store

    def host():
        connection = state.hosts.host
        if connection is None:
            raise RuntimeError("页面未连接：打开 WebVSP 页面后重试")
        return connection

    def inspect(_: dict[str, Any]) -> ToolResult:
        snapshot = host().call("model_snapshot", {})
        geoms = snapshot.get("geoms") or []
        return ToolResult(call_id="", ok=True, summary=f"{len(geoms)} 个几何",
                          data={"geoms": geoms})

    def read_params(args: dict[str, Any]) -> ToolResult:
        snapshot = host().call("model_snapshot", {})
        geoms = snapshot.get("geoms") or []
        target = str(args.get("geom") or "").strip().lower()
        matches = [geom for geom in geoms if not target or target in str(geom.get("name", "")).lower()]
        if not matches:
            raise RuntimeError(f"没有匹配的几何：{args.get('geom')}")
        if len(matches) > 1:
            raise RuntimeError("同名几何不止一个，请指明：" + ", ".join(str(g.get("name")) for g in matches))
        geom = matches[0]
        params = host().call("query_params", {"geom_id": geom["id"]})
        needle = str(args.get("name") or "").lower()
        selected = {key: value.get("value") for key, value in params.items()
                    if not needle or needle in key.lower()}
        return ToolResult(call_id="", ok=True,
                          summary=f"{geom.get('name')}：{len(selected)} 个参数",
                          data={"geom": geom.get("name"), "params": selected})

    def analysis_submit(args: dict[str, Any]) -> ToolResult:
        task = state.runner.submit(project_id=project_id,
                                   task_type=state.task_type_for("vspaero") if hasattr(state, "task_type_for") else __import__("app.domain.schemas", fromlist=["TaskType"]).TaskType.vspaero,
                                   payload={"mode": "sweep", **args})
        return ToolResult(call_id="", ok=True, summary=f"已提交扫描 {task.id}",
                          data={"task_id": task.id, "status": task.status})

    def analysis_status(args: dict[str, Any]) -> ToolResult:
        task_id = str(args["task_id"])
        task = state.database.get_task(task_id)
        if task is None:
            raise RuntimeError("找不到该任务")
        # Only the artifact this task produced counts. A newer sweep from another
        # run is not evidence about this job.
        sweep = _sweep_for_task(state, project_id, task_id)
        if sweep is None:
            return ToolResult(call_id="", ok=True,
                              summary=f"{task.status} · 该作业还没有结果",
                              data={"status": task.status, "task_id": task_id, "cases": 0,
                                    "ready": task.status.value in ("succeeded", "failed", "paused")})
        cases = sweep.get("cases") or []
        best = max((c for c in cases if c.get("ld") is not None), key=lambda c: c["ld"], default=None)
        return ToolResult(call_id="", ok=True, summary=f"{task.status} · {len(cases)} 个工况",
                          data={"status": task.status, "task_id": task_id, "cases": len(cases),
                                "converged": sum(1 for c in cases if c.get("converged")),
                                "best_ld": best.get("ld") if best else None,
                                "best_alpha": best.get("alpha") if best else None})

    def workspace_read(args: dict[str, Any]) -> ToolResult:
        path = str(args["path"])
        if not path.startswith("/work/"):
            raise RuntimeError("只能读取 /work 下的文件")
        encoded = host().call("read_work_file", {"path": path})
        import base64
        data = base64.b64decode(encoded or "")
        text = data.decode("utf-8", "replace")
        return ToolResult(call_id="", ok=True, summary=f"{path} · {len(data)} 字节",
                          data={"path": path, "text": text[:4000], "truncated": len(text) > 4000})

    def workspace_write(args: dict[str, Any]) -> ToolResult:
        import base64
        path = str(args["path"])
        if not path.startswith("/work/"):
            raise RuntimeError("只能写入 /work 下的文件")
        payload = base64.b64encode(str(args["text"]).encode("utf-8")).decode("ascii")
        host().call("write_work_file", {"path": path, "data": payload})
        return ToolResult(call_id="", ok=True, summary=f"已写入 {path}",
                          data={"path": path, "bytes": len(str(args["text"]))})

    def python_run(args: dict[str, Any]) -> ToolResult:
        result = host().call("run_python", {"code": str(args["code"])})
        return ToolResult(call_id="", ok=True, summary="Python 执行完成",
                          data=result if isinstance(result, (dict, list)) else {"value": result})

    def kb_search(args: dict[str, Any]) -> ToolResult:
        from app.agent3.knowledge import search

        chunks = search(store, project_id, str(args["query"]), int(args.get("limit", 5)))
        return ToolResult(call_id="", ok=True, summary=f"找到 {len(chunks)} 段资料",
                          data={"results": [chunk.model_dump(mode="json") for chunk in chunks]})

    def skill_list(_: dict[str, Any]) -> ToolResult:
        from app.agent3 import skills

        items = skills.list_skills(store, project_id)
        return ToolResult(call_id="", ok=True, summary=f"{len(items)} 个 Skills",
                          data={"skills": [{"name": i["name"], "enabled": bool(i["enabled"]),
                                            "version": i["version"]} for i in items]})

    def skill_load(args: dict[str, Any]) -> ToolResult:
        from app.agent3 import skills

        loaded = skills.load(store, project_id, str(args["name"]))
        if loaded is None:
            raise RuntimeError("Skill 不存在或未启用")
        return ToolResult(call_id="", ok=True, summary=f"已载入 {loaded['name']}",
                          data={"name": loaded["name"], "body": loaded["body"]})

    def asset_list(_: dict[str, Any]) -> ToolResult:
        with store._connect() as connection:
            rows = connection.execute(
                "SELECT id, name, revision, units, created_at FROM a3_assets WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,)).fetchall()
        return ToolResult(call_id="", ok=True, summary=f"{len(rows)} 个几何资产",
                          data={"assets": [dict(row) for row in rows]})

    def memory_propose(args: dict[str, Any]) -> ToolResult:
        item = MemoryItem(project_id=project_id, kind=args.get("kind", "preference"),
                          text=str(args["text"])[:500], status="proposed")
        store.save_memory(item)
        return ToolResult(call_id="", ok=True, summary="已记录为待确认记忆",
                          data={"memory_id": item.id, "status": item.status})

    def sizing_estimate(args: dict[str, Any]) -> ToolResult:
        """Concept sizing from the stored requirements; writes nothing."""
        from app.domain.schemas import Requirements
        from app.skills.concepts.comparison import compare_concepts

        payload = state.database.get_requirements(project_id)
        if payload is None:
            raise RuntimeError("项目还没有确认需求；先解析并保存需求")
        requirements = Requirements.model_validate(payload)
        comparison = compare_concepts(requirements)
        best = comparison.results[0] if comparison.results else None
        if best is None:
            raise RuntimeError("需求不足，无法给出尺寸估算")
        return ToolResult(call_id="", ok=True,
                          summary=f"{best.layout.value}：面积 {best.wing_area_m2:.2f} m²，翼展 {best.span_m:.2f} m",
                          data={"layout": best.layout.value, "wing_area_m2": best.wing_area_m2,
                                "span_m": best.span_m, "aspect_ratio": best.aspect_ratio,
                                "stall_speed_mps": best.stall_speed_mps,
                                "cruise_power_w": best.cruise_power_w,
                                "mass_total_kg": best.mass.total_kg,
                                "constraints": [c.model_dump(mode="json") for c in best.constraints],
                                "warnings": best.warnings})

    def geometry_build(args: dict[str, Any]) -> ToolResult:
        task = state.runner.submit(project_id=project_id,
                                   task_type=__import__("app.domain.schemas", fromlist=["TaskType"]).TaskType.geometry_build,
                                   payload=dict(args))
        return ToolResult(call_id="", ok=True, summary=f"已提交几何构建 {task.id}",
                          data={"task_id": task.id, "status": task.status})

    def performance_evaluate(args: dict[str, Any]) -> ToolResult:
        from app.domain.schemas import Requirements
        from app.skills.performance.performance import compute_performance
        from app.skills.sizing.sizing import SizingResult

        requirements_payload = state.database.get_requirements(project_id)
        sizing_payload = state.database.get_sizing(project_id)
        if requirements_payload is None or sizing_payload is None:
            raise RuntimeError("性能评估需要已确认的需求和一次尺寸估算")
        task_id = str(args.get("task_id") or "")
        cases = _sweep_for_task(state, project_id, task_id).get("cases") if task_id and _sweep_for_task(state, project_id, task_id) else []
        if not cases:
            raise RuntimeError("没有可用的扫描结果；先提交一次分析作业并等待完成")
        result = compute_performance(Requirements.model_validate(requirements_payload),
                                     SizingResult.model_validate(sizing_payload), cases)
        return ToolResult(call_id="", ok=True,
                          summary=f"L/D {result.lift_to_drag:.1f} · 续航 {result.endurance_h:.2f} h",
                          data={"lift_to_drag": result.lift_to_drag,
                                "endurance_h": result.endurance_h,
                                "range_km": result.range_km,
                                "cruise_power_w": result.cruise_power_w,
                                "stall_speed_mps": result.stall_speed_mps,
                                "task_id": task_id,
                                "warnings": result.warnings})

    def candidate_promote(args: dict[str, Any]) -> ToolResult:
        geom_id = str(args["geom_id"])
        key = str(args["key"])
        value = float(args["value"])
        connection = host()
        connection.call("set_geom_parm", {"geom_id": geom_id, "key": key, "value": value})
        readback = connection.call("query_params", {"geom_id": geom_id})
        actual = readback.get(key, {}).get("value")
        if actual != value:
            raise RuntimeError(f"回读不一致：写入 {value}，读回 {actual}")
        return ToolResult(call_id="", ok=True, summary=f"已写回 {key} = {value}（回读一致）",
                          data={"key": key, "value": value, "read_back": actual})

    specs = [
        ToolSpec(name="model.inspect", description="读取当前页面模型的几何列表", family="model",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="model.read_params", description="读取指定几何的参数值（带几何名过滤）", family="model",
                 effect="read", parameters=_schema({"geom": {"type": "string"}, "name": {"type": "string"}})),
        ToolSpec(name="analysis.submit", description="提交一次 VSPAERO 扫描作业，立即返回 task_id", family="analysis",
                 effect="execute", parameters=_schema({"alpha_start": {"type": "number"}, "alpha_end": {"type": "number"},
                                                       "alpha_npts": {"type": "integer"}}),
                 requires_approval=False),
        ToolSpec(name="analysis.status", description="读取扫描作业状态与结果摘要", family="analysis",
                 effect="read", parameters=_schema({"task_id": {"type": "string"}}, ["task_id"])),
        ToolSpec(name="workspace.read", description="读取 /work 下的文本文件", family="workspace",
                 effect="read", parameters=_schema({"path": {"type": "string"}}, ["path"])),
        ToolSpec(name="workspace.write", description="写入 /work 下的文本文件（需确认）", family="workspace",
                 effect="write", parameters=_schema({"path": {"type": "string"}, "text": {"type": "string"}}, ["path", "text"]),
                 requires_approval=True),
        ToolSpec(name="python.run", description="在页面 Pyodide 中运行 Python（需确认）", family="python",
                 effect="execute", parameters=_schema({"code": {"type": "string"}}, ["code"]),
                 requires_approval=True),
        ToolSpec(name="kb.search", description="检索本项目知识库，返回带来源的段落", family="knowledge",
                 effect="read", parameters=_schema({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"])),
        ToolSpec(name="skill.list", description="列出本项目可用的 Skills", family="skills",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="skill.load", description="载入一个已启用的 Skill 正文", family="skills",
                 effect="read", parameters=_schema({"name": {"type": "string"}}, ["name"])),
        ToolSpec(name="asset.list", description="列出项目里的 .vsp3 几何资产", family="assets",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="memory.propose", description="提议写入一条项目记忆（需用户确认）", family="memory",
                 effect="write", parameters=_schema({"text": {"type": "string"}, "kind": {"type": "string"}}, ["text"]),
                 requires_approval=True),
        ToolSpec(name="sizing.estimate", description="按已确认需求给出概念尺寸估算（只读）", family="engineering",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="geometry.build", description="按当前概念提交一次 OpenVSP 几何构建作业", family="engineering",
                 effect="execute", parameters=_schema({}), requires_approval=False),
        ToolSpec(name="performance.evaluate", description="用指定扫描作业的结果计算巡航性能（不写模型）", family="engineering",
                 effect="read", parameters=_schema({"task_id": {"type": "string"}}, ["task_id"])),
        ToolSpec(name="candidate.promote", description="把候选参数写回当前模型并回读验证（需确认）", family="candidate",
                 effect="write", parameters=_schema({"geom_id": {"type": "string"}, "key": {"type": "string"},
                                                     "value": {"type": "number"}}, ["geom_id", "key", "value"]),
                 requires_approval=True),
    ]
    for spec, handler in zip(specs, [inspect, read_params, analysis_submit, analysis_status, workspace_read,
                                     workspace_write, python_run, kb_search, skill_list, skill_load,
                                     asset_list, memory_propose, sizing_estimate, geometry_build,
                                     performance_evaluate, candidate_promote]):
        registry.register(spec, handler)
    return registry
