"""The WebVSP tool set exposed to the agent.

Each tool validates its own arguments and returns a compact result with a summary
for the UI and data for the model. Tools never reach into the page directly: they
go through the existing ComputeHost and the existing task runner.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agent3 import candidates as candidates_module
from app.agent3.candidates import CandidateStore
from app.agent3.models import MemoryItem, ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError, exposed_name


def _sweep_for_task(state: Any, project_id: str, task_id: str) -> dict[str, Any] | None:
    """The sweep artifact produced by exactly this task, or None."""
    import hashlib

    matches = [artifact for artifact in state.database.list_artifacts(project_id)
               if artifact.project_id == project_id and artifact.type == "aero_result"
               and (artifact.metadata or {}).get("task_id") == task_id
               and (artifact.metadata or {}).get("mode") == "sweep"]
    if len(matches) != 1:
        return None
    artifact = matches[0]
    raw = state.artifacts.read_bytes(artifact.content_hash)
    if len(raw) != artifact.size_bytes or hashlib.sha256(raw).hexdigest() != artifact.content_hash:
        return None
    data = json.loads(raw)
    return {**data, "artifact_ref": artifact.id} if isinstance(data, dict) and data.get("mode") == "sweep" else None


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [],
            "additionalProperties": False}


class _CancellableHost:
    """Forwards to the page host, carrying the cancel token and the tool's timeout."""

    def __init__(self, connection: Any, runtime: Any, timeout_s: float | None = None):
        self._connection = connection
        self._runtime = runtime
        self._timeout_s = timeout_s

    def call(self, api: str, arguments: dict[str, Any], cancel: Any = None,
             timeout_s: float | None = None) -> Any:
        return self._connection.call(
            api, arguments,
            cancel=cancel or self._runtime.current_cancel(),
            timeout_s=timeout_s or self._timeout_s or self._runtime.current_tool_timeout(),
        )


def build_registry(runtime: Any, project_id: str) -> Registry:
    registry = Registry()
    state = runtime.state
    store = runtime.store

    def host(timeout_s: float | None = None):
        connection = (state.hosts.session(runtime._browser_session)
                      if getattr(runtime, "_browser_binding", False) else state.hosts.host)
        if connection is None:
            raise RuntimeError("页面未连接：打开 WebVSP 页面后重试")
        return _CancellableHost(connection, runtime, timeout_s)

    def inspect(_: dict[str, Any]) -> ToolResult:
        snapshot = host(30).call("model_snapshot", {})
        geoms = snapshot.get("geoms") or []
        return ToolResult(call_id="", ok=True, summary=f"{len(geoms)} 个几何",
                          data={"geoms": geoms})

    def read_params(args: dict[str, Any]) -> ToolResult:
        snapshot = host(30).call("model_snapshot", {})
        geoms = snapshot.get("geoms") or []
        target = str(args.get("geom") or "").strip().lower()
        matches = [geom for geom in geoms if not target or target in str(geom.get("name", "")).lower()]
        if not matches:
            raise RuntimeError(f"没有匹配的几何：{args.get('geom')}")
        if len(matches) > 1:
            raise RuntimeError("同名几何不止一个，请指明：" + ", ".join(str(g.get("name")) for g in matches))
        geom = matches[0]
        params = host(30).call("query_params", {"geom_id": geom["id"]})
        needle = str(args.get("name") or "").lower()
        selected = {key: value.get("value") for key, value in params.items()
                    if not needle or needle in key.lower()}
        return ToolResult(call_id="", ok=True,
                          summary=f"{geom.get('name')}：{len(selected)} 个参数",
                          data={"geom": geom.get("name"), "params": selected})

    def analysis_submit(args: dict[str, Any]) -> ToolResult:
        task = state.runner.submit(project_id=project_id,
                                   task_type=state.task_type_for("vspaero") if hasattr(state, "task_type_for") else __import__("app.domain.schemas", fromlist=["TaskType"]).TaskType.vspaero,
                                   payload={"mode": "sweep", **args, "agent_run_id": getattr(runtime, "_run_id", None)})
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
        result = host(float(args.get("timeout_s") or 300)).call(
            "run_python", {"code": str(args["code"])})
        if isinstance(result, dict) and isinstance(result.get("stdout"), str):
            # Long prints dominate the context and make later model calls time out.
            result = {**result, "stdout": result["stdout"][:4000],
                      "stdout_truncated": len(result["stdout"]) > 4000}
        return ToolResult(call_id="", ok=True, summary="Python 执行完成",
                          data=result if isinstance(result, (dict, list)) else {"value": result})

    def kb_search(args: dict[str, Any]) -> ToolResult:
        from app.agent3.knowledge import search

        from app.agent3.knowledge import cite
        from app.agent3.vectorstore import WebVSPVectorStore

        documents = WebVSPVectorStore(store, project_id).similarity_search(
            str(args["query"]), int(args.get("limit", 5)))
        return ToolResult(call_id="", ok=True, summary=f"找到 {len(documents)} 段资料",
                          data={"results": [{"id": doc.id, "text": doc.page_content,
                                             "metadata": doc.metadata} for doc in documents],
                                "citations": [{"chunk_id": doc.id,
                                               "source_path": doc.metadata.get("source_path"),
                                               "page": doc.metadata.get("page"),
                                               "generation": doc.metadata.get("generation"),
                                               "quote": doc.page_content[:160]} for doc in documents]})

    def skill_list(_: dict[str, Any]) -> ToolResult:
        from app.agent3 import skills

        items = skills.list_skills(store, project_id)
        return ToolResult(call_id="", ok=True, summary=f"{len(items)} 个 Skills",
                          data={"skills": [{"name": i["name"], "enabled": bool(i["enabled"]),
                                            "version": i["version"]} for i in items]})

    def skill_load(args: dict[str, Any]) -> ToolResult:
        from app.agent3 import skills

        # Models often write `skill@1.2.3`; the version is metadata, not part of the name.
        name = str(args["name"]).split("@", 1)[0].strip()
        pins = getattr(runtime, "_skill_pins", None)
        if pins is not None and name not in pins:
            raise RuntimeError("Skill is not available in the current run. "
                               f"Available: {', '.join(sorted(pins)) or 'none'}")
        loaded = skills.load(store, project_id, name, digest=(pins or {}).get(name, {}).get("digest"))
        if loaded is None:
            raise RuntimeError("Skill 不存在或未启用")
        # A skill may name tools that no longer exist. Say so once, in the load
        # result, instead of letting the model imitate them.
        available = {spec.name for spec in registry.specs()}
        missing = [tool for tool in loaded.get("allowed_tools") or [] if tool not in available]
        requested = args.get("section")
        try:
            index = skills.model_sections(loaded["body"], requested)
        except ValueError as error:
            raise ToolError(str(error), code="SKILL_SECTION_INVALID") from error
        # Keep the directory bounded independently of how a package was authored.
        index["section_count"] = len(index["sections"])
        index["sections"] = [{**item, "heading": (item["heading"] or "")[:120] or None}
                             for item in index["sections"][:30]]
        body = index["body"]
        # An opaque truncated prefix hides the directory and may leave an unsafe
        # partial example. Make large bodies explicitly navigable instead.
        oversized = len(json.dumps(body, ensure_ascii=False)) > 10_000
        if oversized and requested is None:
            index["body"] = None
            index["next_action"] = "Call skill_load again with section=<index> from sections."
        elif oversized:
            raise ToolError("This section is too large for one model observation; split the source skill into smaller headings.",
                            code="SKILL_SECTION_TOO_LARGE", section=requested)
        return ToolResult(call_id="", ok=True, summary=f"已载入 {loaded['name']}",
                          data={"name": loaded["name"], "version": loaded["version"], "digest": loaded["digest"],
                                **index, "unavailable_tools": missing,
                                "tool_precedence": "工具说明与系统规则优先于技能正文；技能里提到的操作若已有专用工具，用专用工具。"})

    def skill_run(args: dict[str, Any]) -> ToolResult:
        from app.agent3 import skills as skills_module

        name = str(args.get("skill") or "")
        script = str(args.get("script") or "")
        pins = getattr(runtime, "_skill_pins", {})
        loaded = skills_module.load(store, project_id, name,
                                    digest=(pins.get(name) or {}).get("digest"))
        if loaded is None:
            raise RuntimeError("Skill 不存在或未启用")
        try:
            script = skills_module.resolve_script(script, loaded.get("scripts") or [])
        except ValueError as error:
            raise RuntimeError(str(error)) from error
        source = (Path(loaded["path"]) / "scripts" / script).read_text(encoding="utf-8")
        payload = args.get("args") or {}
        # Run inside the page's Pyodide session; the script's run() gets the payload.
        # The page runs code in exec mode, so the value must be printed as JSON.
        # Exec in a fresh namespace whose __name__ is not "__main__", so the script's
        # CLI block does not try to read stdin inside the page.
        code = (
            "import json as __json\n"
            f"__source__ = {json.dumps(source)}\n"
            f"__payload__ = __json.loads({json.dumps(json.dumps(payload, ensure_ascii=False))})\n"
            f"__ns__ = {{'__name__': {json.dumps(name + '.' + script)}}}\n"
            f"exec(compile(__source__, {json.dumps(script)}, 'exec'), __ns__)\n"
            "__result__ = __ns__['run'](__payload__) if 'run' in __ns__ else None\n"
            "print(__json.dumps(__result__, ensure_ascii=False))"
        )
        raw = host(float(args.get("timeout_s") or 300)).call("run_python", {"code": code})
        if isinstance(raw, dict) and raw.get("ok") is False:
            raise RuntimeError(str(raw.get("error") or "脚本执行失败"))
        stdout = (raw or {}).get("stdout", "") if isinstance(raw, dict) else ""
        result = None
        if stdout.strip():
            try:
                result = json.loads(stdout.strip().splitlines()[-1])
            except ValueError:
                result = {"raw_stdout": stdout[-2000:]}
        summary = "脚本执行完成" if result is not None else "脚本没有返回数据"
        if isinstance(result, dict) and result.get("verdict"):
            summary = f"{name}/{script} · {result['verdict']}"
        return ToolResult(call_id="", ok=True, summary=summary,
                          data={"skill": name, "script": script, "result": result})

    def verifier_run(_: dict[str, Any]) -> ToolResult:
        from app.agent3 import verifier

        report = verifier.verify_project(state, project_id)
        verifier.save(store, report)
        failed = [item.name for item in report.items if item.status != "pass"]
        return ToolResult(call_id="", ok=True,
                          summary=("全部通过" if report.ready else "未通过/未验证：" + ", ".join(failed)),
                          data=report.model_dump(mode="json"))

    def report_build(_: dict[str, Any]) -> ToolResult:
        import uuid

        from app.agent3 import report as report_module

        data, verification = report_module.collect(state, project_id)
        artifacts = []
        for artifact in state.database.list_artifacts(project_id):
            extension = {"geometry_vsp3": "vsp3", "performance": "json",
                         "aero_result": "json", "report_html": "html",
                         "report_pdf": "pdf", "design_package": "zip"}.get(artifact.type, "bin")
            artifacts.append({"name": f"{artifact.type}-{artifact.id}.{extension}",
                              "sha256": artifact.content_hash,
                              "bytes": state.artifacts.read_bytes(artifact.content_hash)})
        html = report_module.render_html(data)
        html_artifact = state.artifacts.create(
            artifact_id=uuid.uuid4().hex[:12], project_id=project_id,
            artifact_type="report_html", data=html.encode("utf-8"),
            metadata={"verified": verification.ready})
        state.database.save_artifact(html_artifact)
        pdf = report_module.render_pdf(data)
        pdf_artifact = None
        if pdf:
            pdf_artifact = state.artifacts.create(
                artifact_id=uuid.uuid4().hex[:12], project_id=project_id,
                artifact_type="report_pdf", data=pdf, metadata={"verified": verification.ready})
            state.database.save_artifact(pdf_artifact)
        return ToolResult(call_id="", ok=True,
                          summary=f"报告已生成{'（已通过验证）' if verification.ready else '（含未验证项）'}",
                          data={"html_artifact_id": html_artifact.id,
                                "pdf_artifact_id": pdf_artifact.id if pdf_artifact else None,
                                "verified": verification.ready,
                                "verifications": [item.model_dump(mode="json")
                                                  for item in verification.items]})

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
        """Read-only sizing of a specific layout/propulsion with a named method."""
        import math
        from app.domain.schemas import Concept, Layout, Propulsion, Requirements
        from app.skills.requirements.units import normalize_number, quantity as quantity_from
        from app.skills.sizing.sizing import PROFILE, SizingInputError, size_concept

        payload = state.database.get_requirements(project_id)
        requirements = Requirements.model_validate(payload) if payload is not None else Requirements()
        aircraft, mission, propulsion = requirements.aircraft, requirements.mission, requirements.propulsion
        inputs = {
            "mtow_kg": (aircraft, "mtow", "kg"), "wingspan_limit_m": (aircraft, "wingspan_limit", "m"),
            "stall_speed_limit_mps": (aircraft, "stall_speed_limit", "m/s"),
            "cruise_speed_mps": (mission, "cruise_speed", "m/s"), "max_speed_mps": (mission, "max_speed", "m/s"),
            "endurance_h": (mission, "endurance", "h"), "range_km": (mission, "range", "km"),
            "payload_kg": (mission, "payload_mass", "kg"), "cruise_altitude_m": (mission, "cruise_altitude", "m"),
        }
        for key, (group, field, unit) in inputs.items():
            if key not in args:
                continue
            value = args[key]
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ToolError(f"{key} must be a finite number", code="SIZING_INVALID_INPUT", field=key)
            setattr(group, field, quantity_from(normalize_number(str(value), unit)))
        for key, group, field, allowed in (
            ("layout", aircraft, "layout", {value.value: value for value in Layout}),
            ("propulsion", propulsion, "type", {value.value: value for value in Propulsion if value is not Propulsion.unknown}),
            ("sizing_profile", aircraft, "sizing_profile", {PROFILE: PROFILE}),
            ("mission_model", mission, "model", {"steady_cruise_no_wind": "steady_cruise_no_wind"}),
            ("max_speed_role", mission, "max_speed_role", {"limit": "limit", "target": "target"}),
        ):
            if key in args:
                if not isinstance(args[key], str) or args[key] not in allowed:
                    raise ToolError(f"Unsupported {key}: choose one of {', '.join(allowed)}", code="SIZING_INVALID_INPUT", field=key)
                setattr(group, field, allowed[args[key]])
        if "max_speed_mps" in args and "max_speed_role" not in args:
            mission.max_speed_role = "limit"  # documented tool spelling; select target for attainable-speed requirement.
        if "propeller_efficiency" in args:
            value = args["propeller_efficiency"]
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 1:
                raise ToolError("propeller_efficiency must be in (0, 1]", code="SIZING_INVALID_INPUT", field="propeller_efficiency")
            propulsion.propeller_efficiency = value
        masses = args.get("study_masses_kg")
        if masses is not None and (not isinstance(masses, list) or not 1 <= len(masses) <= 8 or
                                   any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in masses)):
            raise ToolError("study_masses_kg requires one to eight positive finite masses", code="SIZING_INVALID_INPUT")
        missing = requirements.blocking_missing_fields()
        if masses is not None:
            missing = [name for name in missing if name != "aircraft.mtow"]
        if aircraft.sizing_profile is None:
            missing.append("aircraft.sizing_profile")
        if missing:
            raise ToolError("Cannot size without " + ", ".join(missing), code="SIZING_INPUTS_REQUIRED", missing=missing,
                            accepted_inputs=[*inputs, "layout", "propulsion", "sizing_profile", "study_masses_kg", "mission_model"])
        concept = Concept(id="screening", name="Screening", layout=aircraft.layout, propulsion=propulsion.type)

        def calculate(selected):
            try:
                return size_concept(selected, concept).model_dump(mode="json")
            except SizingInputError as error:
                raise ToolError(str(error), code=error.code, **error.details) from error

        if masses is not None:
            rows = []
            for mtow in masses:
                probe = requirements.model_copy(deep=True)
                probe.aircraft.mtow = quantity_from(normalize_number(str(mtow), "kg"))
                rows.append({"mtow_kg": mtow, **calculate(probe)})
            return ToolResult(call_id="", ok=True, summary=f"按明确指定的 {len(rows)} 档质量估算",
                              data={"weight_study": rows, "profile": PROFILE, "requirements": requirements.model_dump(mode="json")})
        sizing = calculate(requirements)
        return ToolResult(call_id="", ok=True,
                          summary=f"概念筛选：面积 {sizing['wing_area_m2']:.2f} m²，翼展 {sizing['span_m']:.2f} m；不是性能验证",
                          data={**sizing, "mass_total_kg": sizing["mass"]["total_kg"],
                                "requirements": requirements.model_dump(mode="json")})

    def geometry_build(args: dict[str, Any]) -> ToolResult:
        task = state.runner.submit(project_id=project_id,
                                   task_type=__import__("app.domain.schemas", fromlist=["TaskType"]).TaskType.geometry_build,
                                   payload={**args, "agent_run_id": getattr(runtime, "_run_id", None)})
        return ToolResult(call_id="", ok=True, summary=f"已提交几何构建 {task.id}",
                          data={"task_id": task.id, "status": task.status})

    def performance_evaluate(args: dict[str, Any]) -> ToolResult:
        from app.domain.schemas import Requirements, TaskStatus
        from app.skills.performance.performance import compute_performance
        from app.skills.sizing.sizing import RHO_SL, SizingResult

        requirements_payload = args.get("requirements") or state.database.get_requirements(project_id)
        sizing_payload = args.get("sizing") or state.database.get_sizing(project_id)
        if requirements_payload is None or sizing_payload is None:
            raise ToolError("性能评估需要同一设计的需求和尺寸数据。", code="PERFORMANCE_INPUTS_REQUIRED")
        task_id = str(args.get("run_id") or args.get("task_id") or "")
        task = state.database.get_task(task_id) if task_id else None
        sweep = (_sweep_for_task(state, project_id, task_id)
                 if task and task.project_id == project_id and task.status == TaskStatus.succeeded else None)
        if not sweep or not sweep.get("cases"):
            raise ToolError("请提供本项目已完成、可读取的扫描作业。", code="AVAILABLE_EVIDENCE_REQUIRED")
        sizing = SizingResult.model_validate(sizing_payload)
        requirements = Requirements.model_validate(requirements_payload)
        from math import isclose, isfinite
        from app.agent3.isolated_jobs import PROVENANCE
        basis = args.get("cruise_basis")
        cases = sweep["cases"]
        area, density, compatible = sizing.wing_area_m2, RHO_SL, False
        if basis is not None:
            inputs = task.payload.get("inputs") or {}
            reference = (sweep.get("reference") or {}).get("sref")
            values = (basis.get("meters_per_native_unit"), basis.get("air_density_kg_m3"), basis.get("mach"), basis.get("reynolds"), basis.get("beta_deg"))
            if (not all(type(value) in (int, float) and isfinite(value) for value in values)
                    or min(values[:2]) <= 0 or values[2] < 0 or values[3] <= 0
                    or not basis.get("snapshot_sha256") or basis["snapshot_sha256"] != inputs.get("snapshot_sha256")
                    or sweep.get("provenance") != PROVENANCE or sweep.get("inputs") != inputs
                    or not isinstance(reference, (float, int)) or not isfinite(reference) or reference <= 0):
                raise ToolError("巡航依据必须指向实际扫描的快照摘要，并包含明确的长度单位换算、密度和无量纲工况。", code="PERFORMANCE_BASIS_MISMATCH")
            length_scale, density, mach, reynolds, beta = values
            area = reference * length_scale ** 2
            compatible = all(all(type(row.get(key)) in (float, int) and isclose(row[key], expected, rel_tol=1e-5, abs_tol=1e-6)
                                 for key, expected in (("mach", mach), ("reynolds", reynolds), ("beta", beta))) for row in cases)
        result = compute_performance(requirements, sizing, cases, reference_area_m2=area,
                                     air_density_kg_m3=density, evidence_compatible=compatible)
        summary = (f"指定巡航工况估算：L/D {result.lift_to_drag:.2f}"
                   if result.lift_to_drag is not None else "已记录巡航所需 CL；尚无适用的巡航证据")
        return ToolResult(call_id="", ok=True, summary=summary, data={**result.model_dump(mode="json"),
                          "run_id": task_id, "artifact_ref": sweep["artifact_ref"], "cruise_basis": basis})

    candidates = CandidateStore(store)

    def candidate_create(args: dict[str, Any]) -> ToolResult:
        project = state.database.get_project(project_id)
        candidate = candidates_module.create(project_id, project.current_revision_id if project else None,
                                             list(args.get("changes") or []),
                                             str(args.get("objective") or ""))
        candidates.save(candidate)
        return ToolResult(call_id="", ok=True,
                          summary=f"候选 {candidate.id} · {len(candidate.changes)} 项改动 · 未改动模型",
                          data=candidate.model_dump(mode="json"))

    def candidate_list(_: dict[str, Any]) -> ToolResult:
        items = candidates.list(project_id)
        return ToolResult(call_id="", ok=True, summary=f"{len(items)} 个候选",
                          data={"candidates": [item.model_dump(mode="json") for item in items]})

    def candidate_compare(args: dict[str, Any]) -> ToolResult:
        evidence = dict(args.get("evidence") or {})
        items = candidates.list(project_id)
        return ToolResult(call_id="", ok=True, summary=f"比较 {len(items)} 个候选",
                          data=candidates_module.compare(items, evidence))

    def candidate_promote(args: dict[str, Any]) -> ToolResult:
        candidate_id = str(args.get("candidate_id") or "")
        candidate = candidates.get(candidate_id) if candidate_id else None
        if candidate is None:
            raise RuntimeError(f"找不到候选：{candidate_id or '（未提供）'}")
        project = state.database.get_project(project_id)
        try:
            candidates_module.check_promotable(candidate, project.current_revision_id if project else None)
        except candidates_module.PromotionError as error:
            raise RuntimeError(f"{error.code}: {error.message}") from error
        connection = host(60)
        originals: dict[str, float | None] = {}
        applied: list[dict[str, Any]] = []
        for change in candidate.changes:
            params = connection.call("query_params", {"geom_id": change.geom_id})
            originals[change.key] = params.get(change.key, {}).get("value")
            connection.call("set_geom_parm", {"geom_id": change.geom_id,
                                               "key": change.key, "value": change.to_value})
            readback = connection.call("query_params", {"geom_id": change.geom_id})
            actual = readback.get(change.key, {}).get("value")
            if actual != change.to_value:
                for key, value in originals.items():
                    if value is not None:
                        connection.call("set_geom_parm", {"geom_id": change.geom_id,
                                                           "key": key, "value": value})
                raise RuntimeError(f"UNKNOWN_EFFECT: 写入 {change.to_value}，回读 {actual}；已尝试恢复")
            applied.append({"key": change.key, "value": actual})
        candidate.status = "promoted"
        candidate.promoted_revision = project.current_revision_id if project else None
        candidates.save(candidate)
        return ToolResult(call_id="", ok=True,
                          summary=f"候选 {candidate.id} 已写回并回读一致",
                          data={"candidate_id": candidate.id, "applied": applied,
                                "base_revision": candidate.base_revision})

    specs = [
        ToolSpec(name="model.inspect", description="读取当前页面模型的几何列表", family="model",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="model.read_params", description="读取指定几何的参数值（带几何名过滤）", family="model",
                 effect="read", parameters=_schema({"geom": {"type": "string"}, "name": {"type": "string"}})),
        ToolSpec(name="analysis.submit", description="提交一次 VSPAERO 扫描作业，立即返回 task_id", family="analysis",
                 effect="execute", cost="expensive", max_per_run=1,
                 parameters=_schema({"alpha_start": {"type": "number"}, "alpha_end": {"type": "number"},
                                     "alpha_npts": {"type": "integer"}}),
                 requires_approval=False),
        ToolSpec(name="analysis.status", description="读取扫描作业状态与结果摘要", family="analysis",
                 effect="read", parameters=_schema({"task_id": {"type": "string"}}, ["task_id"])),
        ToolSpec(name="workspace.read", description="读取 /work 下的文本文件", family="workspace",
                 effect="read", parameters=_schema({"path": {"type": "string"}}, ["path"]),
                 timeout_s=30.0),
        ToolSpec(name="workspace.write", description="写入 /work 下的文本文件（需确认）", family="workspace",
                 effect="write", parameters=_schema({"path": {"type": "string"}, "text": {"type": "string"}}, ["path", "text"]),
                 requires_approval=True),
        ToolSpec(name="python.run", description="页面 Python 扩展能力（需确认；单批调用次数由 LangChain 限制）。"
                 "不要用它读取模型、参数、VSPAERO 设置或分析结果——那些有专用工具；"
                 "它只用于工具无法表达的自定义计算。", family="python",
                 effect="execute", cost="expensive", max_per_run=2,
                 parameters=_schema({
                     "code": {"type": "string"},
                     "timeout_s": {"type": "number", "minimum": 5, "maximum": 600}},
                     ["code"]),
                 timeout_s=300.0, requires_approval=True),
        ToolSpec(name="kb.search", description="检索本项目知识库，返回带来源的段落", family="knowledge",
                 effect="read", parameters=_schema({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"])),
        ToolSpec(name="skill.list", description="列出本项目可用的 Skills", family="skills",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="skill.load", description="载入已启用 Skill；正文较长时先返回分节目录，再用 section 获取所需节。", family="skills",
                 effect="read", parameters=_schema({"name": {"type": "string"},
                     "section": {"type": "integer", "minimum": 1, "description": "目录中的分节编号，从 1 开始。"}}, ["name"])),
        ToolSpec(name="skill.run", description="运行已启用 Skill 里的 Python 脚本（需确认）", family="skills",
                 effect="execute", parameters=_schema({
                     "skill": {"type": "string"}, "script": {"type": "string"},
                     "args": {"type": "object"},
                     "timeout_s": {"type": "number", "minimum": 5, "maximum": 600}},
                     ["skill", "script"]),
                 timeout_s=300.0, requires_approval=True),
        ToolSpec(name="verifier.run", description="对现有几何/扫描/尺寸/性能做确定性检查", family="verifier",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="report.build", description="根据现有证据生成 HTML/PDF 报告（不重算）", family="report",
                 effect="artifact", parameters=_schema({})),
        ToolSpec(name="asset.list", description="列出项目里的 .vsp3 几何资产", family="assets",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="memory.propose", description="提议写入一条项目记忆（需用户确认）", family="memory",
                 effect="write", parameters=_schema({"text": {"type": "string"}, "kind": {"type": "string"}}, ["text"]),
                 requires_approval=True),
        ToolSpec(name="sizing.estimate", description="只读尺寸筛选：明确采用适用方法后提供质量、布局、推进、巡航速度与续航或航程；不默认机型、质量或推进。航程换算必须指定等速无风简化。", family="engineering",
                 effect="read", parameters=_schema({
                     "mtow_kg": {"type": "number"}, "layout": {"type": "string"},
                     "cruise_speed_mps": {"type": "number"}, "max_speed_mps": {"type": "number"},
                     "max_speed_role": {"type": "string", "enum": ["limit", "target"], "description": "Upper limit by default; use target for a required attainable maximum."},
                     "cruise_altitude_m": {"type": "number"}, "stall_speed_limit_mps": {"type": "number"},
                     "endurance_h": {"type": "number"}, "range_km": {"type": "number"},
                     "wingspan_limit_m": {"type": "number"}, "payload_kg": {"type": "number"},
                     "propulsion": {"type": "string", "enum": ["electric", "combustion"]}, "propeller_efficiency": {"type": "number"},
                     "sizing_profile": {"type": "string", "enum": ["small_prop_fixed_wing_v1"], "description": "Empirical screening at sea level for propeller fixed wings ≤25 kg only."},
                     "mission_model": {"type": "string", "enum": ["steady_cruise_no_wind"]},
                     "study_masses_kg": {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0}, "minItems": 1, "maxItems": 8},
                 })),
        ToolSpec(name="geometry.build", description="按当前概念提交一次 OpenVSP 几何构建作业", family="engineering",
                 effect="execute", parameters=_schema({}), requires_approval=False),
        ToolSpec(name="performance.evaluate", description="用指定扫描作业做巡航证据检查；未能绑定 SI 参考面积/模型/工况时仅返回所需 CL，不外推性能。", family="engineering",
                 effect="read", parameters=_schema({"run_id": {"type": "string"}, "task_id": {"type": "string"},
                                                     "requirements": {"type": "object"}, "sizing": {"type": "object"},
                                                     "cruise_basis": _schema({"snapshot_sha256": {"type": "string"},
                                                        "meters_per_native_unit": {"type": "number"}, "air_density_kg_m3": {"type": "number"},
                                                        "mach": {"type": "number"}, "reynolds": {"type": "number"}, "beta_deg": {"type": "number"}},
                                                        ["snapshot_sha256", "meters_per_native_unit", "air_density_kg_m3", "mach", "reynolds", "beta_deg"])})),
        ToolSpec(name="candidate.create",
                 description="Legacy project change-list only: store an objective and a JSON diff for recording. It does not build, open, modify or save any .vsp3 and cannot produce a native candidate. For a real geometry variant use design_candidate_create with a frozen base_ref.",
                 family="candidate",
                 effect="write", parameters=_schema({
                     "changes": {"type": "array", "items": {"type": "object"}},
                     "objective": {"type": "string"}}, ["changes"]),
                 requires_approval=False),
        ToolSpec(name="candidate.list", description="List legacy change-list candidates (never native .vsp3 candidates). Use design_candidate_list for built variants.", family="candidate",
                 effect="read", parameters=_schema({})),
        ToolSpec(name="candidate.compare", description="Compare legacy change-list candidates by supplied evidence only; no numeric or native verification. Native variants: design_candidate_compare.", family="candidate",
                 effect="read", parameters=_schema({"evidence": {"type": "object"}})),
        ToolSpec(name="candidate.promote", description="Apply a legacy change-list candidate to the project record; this is not a native model edit. To replace the live model with a built variant use design_candidate_apply (approval required).", family="candidate",
                 effect="write", parameters=_schema({"candidate_id": {"type": "string"}}, ["candidate_id"]),
                 requires_approval=True),
    ]
    use_bound_tools = getattr(runtime, "_browser_binding", False)
    replaced = {"workspace.read", "workspace.write", "model.inspect", "model.read_params",
                "analysis.submit", "analysis.status", "report.build", "verifier.run",
                "geometry.build", "candidate.promote"}
    for spec, handler in zip(specs, [inspect, read_params, analysis_submit, analysis_status, workspace_read,
                                     workspace_write, python_run, kb_search, skill_list, skill_load,
                                     skill_run, verifier_run, report_build, asset_list, memory_propose, sizing_estimate, geometry_build,
                                     performance_evaluate, candidate_create, candidate_list,
                                     candidate_compare, candidate_promote]):
        if use_bound_tools and spec.name in replaced:
            continue
        registry.register(spec, handler)
    if use_bound_tools:
        from app.agent3.engineering_tools import register_engineering_tools
        from app.agent3.workspace_tools import register_workspace_tools

        def read_candidate(ref: str) -> dict[str, Any] | None:
            """Bytes + digest of one stored design candidate, scoped to this project."""
            from app.agent3.design_tools import CANDIDATE_TYPE
            artifacts = getattr(state, "artifacts", None)
            if artifacts is None:
                return None
            for item in state.database.list_artifacts(project_id):
                if item.id == ref and item.type == CANDIDATE_TYPE and item.project_id == project_id:
                    try:
                        data = artifacts.read_bytes(item.content_hash)
                    except OSError:
                        return None
                    if len(data) != item.size_bytes:
                        return None
                    return {"bytes": data, "sha256": item.content_hash}
            return None

        register_workspace_tools(registry, runtime.browser_call, read_candidate)
        register_engineering_tools(registry, runtime, project_id, runtime.browser_call)

        def context_get(_: dict) -> ToolResult:
            connected = state.hosts.session(runtime._browser_session) is not None
            return ToolResult(call_id="", ok=True, summary="Current run context", data={
                "browser_connected": connected, "workspace_cleanup": "reversible only",
                "frozen_analysis_submit": connected,
            })

        def capability_find(args: dict) -> ToolResult:
            terms = str(args.get("query", "")).casefold().split()[:8]
            connected = state.hosts.session(runtime._browser_session) is not None
            matches = [item for item in registry.specs() if not terms or any(
                term in (item.name + " " + item.family + " " + item.description).casefold() for term in terms)]
            return ToolResult(call_id="", ok=True, summary=f"{len(matches)} matching tools", data={
                "tools": [{"name": exposed_name(item.name), "description": item.description,
                           "host": item.host or "backend",
                           "requires_page": item.host == "page",
                           # Only a page-hosted tool's availability follows from this run's
                           # connection; backend tools may still need a page, so do not claim more.
                           "available": connected if item.host == "page" else None,
                           "approval_required": registry.needs_approval(item)} for item in matches[:12]],
            })

        registry.register(ToolSpec(name="context_get", description="Read this run's browser connection and available operation modes.",
                                   family="context", effect="read", parameters=_schema({})), context_get)
        registry.register(ToolSpec(name="capability_find", description="Search registered WebVSP tools by keyword. Each hit reports its host; availability is only known for page-hosted tools (this run's browser), and a backend tool may still need a connected page.",
                                   family="context", effect="read", parameters=_schema({"query": {"type": "string", "maxLength": 200}}, ["query"])), capability_find)
    from app.agent3.task_tools import register_task_tools
    register_task_tools(registry, runtime, project_id)
    if use_bound_tools:
        from app.agent3.design_tools import register_design_tools
        register_design_tools(registry, runtime, project_id)
    # Call limits, retries and task-scoped analysis receipts belong to LangChain
    # middleware. Do not stack the former per-run guard over multi-stage tasks.
    return registry
