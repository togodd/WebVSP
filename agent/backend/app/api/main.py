"""The Phase 0 HTTP API.

The browser talks to this service, not to the engine. Every endpoint is a thin
translation: the workflow, the store and the task runner do the work.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.artifacts.store import ArtifactStore
from app.compute.registry import HostRegistry
from app.compute.websocket_host import WebSocketHost
from app.config import Settings, load_env_file, load_settings
from app.models.client import ChatClient, LLMError, load_llm_config
from app.domain.schemas import (
    Approval,
    Concept,
    DesignRevision,
    DesignStage,
    Project,
    ProjectStatus,
    Requirements,
    Task,
    TaskType,
    utcnow,
)
from app.skills.geometry.build import build_geometry
from app.skills.geometry.plan import plan_geometry
from app.skills.concepts.comparison import compare_concepts
from app.skills.requirements.analyze import analyze as analyze_requirements
from app.skills.performance.performance import compute_performance
from app.skills.design import flow as design_flow
from app.skills.sizing.sizing import SizingResult
from app.tools.analysis import call_analysis_tool
from app.agent3.api import build_router as build_agent3_router
from app.agent3.store import AgentStore
from app.tools.registry import call_tool
from app.tools.registry import ToolContext
from app.store.sqlite_store import Database
from app.tasks.runner import TaskContext, TaskRunner, new_id


class CreateProject(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""


class AnalyzeRequirements(BaseModel):
    text: str = Field(min_length=1)
    apply: bool = False
    use_llm: bool = False


class AnalysisRun(BaseModel):
    mode: str = Field(default="compute", pattern="^(compute|sweep)$")
    alpha_start: float = -2.0
    alpha_end: float = 10.0
    alpha_npts: int = Field(default=7, ge=1, le=41)
    mach: float = Field(default=0.05, gt=0, lt=1)
    mach_npts: int = Field(default=1, ge=1, le=11)
    wake_iter: int = Field(default=10, ge=1, le=50)
    fixed_wake: bool = False
    residual_threshold: float = -2.0


class PythonRun(BaseModel):
    code: str = Field(min_length=1)
    timeout_s: float = Field(default=60.0, gt=0, le=600)


class HostCall(BaseModel):
    api: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)


class Decision(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    concept_id: str | None = None
    note: str = ""


class AppState:
    def __init__(self, settings: Settings):
        load_env_file()
        self.llm = ChatClient(load_llm_config(), recorder=self._record_model_call)
        self.a3store = AgentStore(settings.database_path)
        from app.agent3.skills import ensure_builtin_skills
        ensure_builtin_skills(self.a3store)
        self.a3retry = "default"
        import os

        self.a3provider_fixed = os.environ.get("WEBVSP_AGENT_FIXED_PROVIDER") == "1"
        saved_provider = None if self.a3provider_fixed else self.a3store.provider_settings()
        if saved_provider:
            from dataclasses import replace as dataclass_replace

            self.llm.config = dataclass_replace(  # type: ignore[misc]
                self.llm.config, base_url=saved_provider["base_url"],
                api_key=saved_provider["api_key"], model=saved_provider["model"])
            self.llm = ChatClient(self.llm.config, recorder=self._record_model_call)
            self.a3retry = saved_provider["retry"]
        self.a3checkpointer = _build_checkpointer(settings)
        from app.agent3.runs import RunService
        from app.agent3.tools_impl import build_registry

        def _factory(thread_id: str) -> Any:
            thread = self.a3store.get_thread(thread_id)
            from app.agent3.langchain_engine import LangChainRuntime

            runtime: Any = LangChainRuntime(self, self.a3store)
            runtime.registry = build_registry(runtime, thread.project_id if thread else "")
            # Budgets and duplicate detection live on the run guard; without it a model can
            # repeat one calculation for the whole turn.
            runtime.registry.apply_run_guard(runtime)
            return runtime

        self.a3runs = RunService(_factory, self.a3store)
        self.a3runs.reap_interrupted()
        self._model_project: str | None = None
        self.settings = settings.ensure()
        self.database = Database(settings.database_path)
        self.database.init()
        self.artifacts = ArtifactStore(settings.artifacts_dir)
        self.hosts = HostRegistry()
        self.runner = TaskRunner(self.database, hosts=self.hosts)
        self.runner.register(TaskType.requirement_analysis, self.run_design)
        self.runner.register(TaskType.geometry_build, self.run_geometry_build)
        self.runner.register(TaskType.vspaero, self.run_vspaero)
        from app.agent3.isolated_jobs import collect_isolated_sweep

        self.runner.register(TaskType.isolated_vspaero, lambda context: collect_isolated_sweep(self, context))
        self.runner.register(TaskType.performance, self.run_performance)
        self.runner.recover()

    # ------------------------------------------------------------- workflow

    def run_design(self, context: TaskContext) -> dict[str, Any]:
        """Generate concepts and ask a human to pick one; no graph, no interrupt."""
        task = context.task
        project = self.database.get_project(task.project_id)
        if project is None:
            raise ValueError("project not found")
        requirements_payload = self.database.get_requirements(project.id)
        if requirements_payload is None:
            raise ValueError("project has no requirements")
        requirements = Requirements.model_validate(requirements_payload)
        context.progress(0.2, "generate_concepts")
        prepared = design_flow.generate_concepts(requirements)
        if not prepared["comparison"]["results"]:
            raise ValueError("Concept screening is unavailable: " + "; ".join(prepared["comparison"]["warnings"]))
        sized = {row["concept_id"] for row in prepared["comparison"]["results"]}
        prepared["concepts"] = [item for item in prepared["concepts"] if item["id"] in sized]
        concepts = [Concept.model_validate(item) for item in prepared["concepts"]]
        self.database.save_concepts(project.id, None, concepts)
        artifact = self.artifacts.create(
            artifact_id=new_id(), project_id=project.id,
            revision_id=project.current_revision_id,
            artifact_type="concept_comparison",
            json_payload=prepared["comparison"],
        )
        self.database.save_artifact(artifact)
        approval = Approval(
            id=new_id(), project_id=project.id, stage=DesignStage.concepts,
            kind="concept", summary=prepared["summary"],
            payload={"kind": "concept", "concepts": prepared["concepts"], "sizing_requirements": requirements_payload},
        )
        self.database.save_approval(approval)
        project.stage = DesignStage.concepts
        project.status = ProjectStatus.waiting_for_user
        project.updated_at = utcnow()
        self.database.save_project(project)
        context.checkpoint(approval.id)
        context.progress(0.9, "await_concept_approval")
        return {"approval_id": approval.id, "concepts": len(concepts)}

    def run_geometry_build(self, context: TaskContext) -> dict[str, Any]:
        task = context.task
        project = self.database.get_project(task.project_id)
        if project is None:
            raise ValueError("project not found")
        sizing_payload = self.database.get_sizing(project.id)
        requirements_payload = self.database.get_requirements(project.id)
        if sizing_payload is None or requirements_payload is None:
            raise ValueError("geometry needs sizing and requirements")
        sizing = SizingResult.model_validate(sizing_payload)
        concept_id = sizing.concept_id
        plan = plan_geometry(Requirements.model_validate(requirements_payload), sizing)
        host = self.hosts.host
        if host is None:
            raise ValueError("no WebVSP host connected")
        path = f"/work/{project.id}-{task.id}.vsp3"
        context.progress(0.2, "build_geometry")
        tool_context = ToolContext(
            project_id=project.id,
            revision_id=project.current_revision_id,
            task_id=task.id,
            record=self.database.save_tool_execution,
        )
        result = build_geometry(host, plan, export_to=path, context=tool_context,
                                on_step=lambda name, args: context.log(f"geometry step: {name}"))
        context.progress(0.7, "export_model")
        artifact = self.artifacts.create(
            artifact_id=new_id(),
            project_id=project.id,
            revision_id=project.current_revision_id,
            artifact_type="geometry_vsp3",
            data=result.model_bytes or b"",
            metadata={
                "concept_id": concept_id,
                "geoms": result.geoms,
                "checks": result.checks,
                "warnings": result.warnings,
                "work_path": path,
                "api_calls": result.api_calls,
                "tool_execution_ids": [item.execution_id for item in result.tool_executions],
            },
        )
        self.database.save_artifact(artifact)
        revision = self.database.get_revision(project.current_revision_id) if project.current_revision_id else None
        if revision is not None:
            revision.geometry_artifact_id = artifact.id
            self.database.save_revision(revision)
        self.database.add_event(project.id, "geometry", "geometry", "已生成参数化几何并导出 .vsp3")
        context.progress(0.95, "geometry_done")
        return {"artifact_id": artifact.id, "checks": result.checks, "warnings": result.warnings}

    def run_vspaero(self, context: TaskContext) -> dict[str, Any]:
        """Run VSPAERO through the page's analysis API and keep its results."""
        task = context.task
        project = self.database.get_project(task.project_id)
        if project is None:
            raise ValueError("project not found")
        host = self.hosts.host
        if host is None:
            raise ValueError("no WebVSP host connected")
        tool_context = ToolContext(
            project_id=project.id,
            revision_id=project.current_revision_id,
            task_id=task.id,
            record=self.database.save_tool_execution,
        )
        if self._latest_geometry(project.id) is None:
            raise ValueError("analysis needs a built geometry; run the geometry step first")
        sweep = task.payload.get("mode") == "sweep"
        model_path = f"/work/{project.id}-{task.id}.vsp3"
        context.progress(0.05, "write_model")
        call_tool("export_model", host, {"path": model_path}, tool_context)
        call_tool("set_vsp_file_name", host, {"path": model_path}, tool_context)

        context.progress(0.15, "compute_geometry")
        self._run_compute_geometry(host, tool_context)

        if not sweep:
            components: dict[str, Any] = {}
            component_id = call_analysis_tool("find_results", host, {"name": "Comp_Geom"}, tool_context).outputs
            if component_id:
                components = self._read_result_fields(host, tool_context, str(component_id))
            project.stage = DesignStage.aerodynamics
            project.updated_at = utcnow()
            self.database.save_project(project)
            artifact = self._save_aero_artifact(project, "compute", {
                "analysis": "VSPAEROComputeGeometry",
                "components": components,
            }, task_id=context.task.id)
            self.database.add_event(project.id, "aerodynamics", "analysis", "VSPAERO 几何计算完成")
            return {"artifact_id": artifact.id, "analysis": "VSPAEROComputeGeometry"}

        context.progress(0.35, "sweep_setup")
        reference = self._reference_quantities(project.id)
        component = call_analysis_tool("find_results", host, {"name": "Comp_Geom"}, tool_context).outputs
        if component:
            area = call_analysis_tool("get_double_results", host, {
                "result_id": str(component), "data_name": "Total_Theo_Area",
            }, tool_context).outputs
            if isinstance(area, list) and area:
                reference["solver_area"] = float(area[0])
        cases, warnings = self._run_sweep(host, tool_context, task.payload, reference=reference)
        context.progress(0.9, "sweep_results")
        artifact = self._save_aero_artifact(project, "sweep", {
            "analysis": "VSPAEROSweep",
            "cases": cases,
            "converged": all(case["converged"] for case in cases) if cases else False,
            "reference": reference,
            "warnings": warnings,
        }, task_id=context.task.id)
        project.stage = DesignStage.aerodynamics
        project.updated_at = utcnow()
        self.database.save_project(project)
        self.database.add_event(project.id, "aerodynamics", "analysis",
                                f"VSPAERO 扫描完成：{len(cases)} 个工况")
        self.mark_ledger_task(project.id, "task-aero",
                              "done" if all(case["converged"] for case in cases) else "blocked",
                              artifact.id)
        return {"artifact_id": artifact.id, "cases": len(cases)}

    def _run_compute_geometry(self, host: Any, tool_context: ToolContext) -> None:
        call_analysis_tool("analysis_defaults", host, {"analysis": "VSPAEROComputeGeometry"}, tool_context)
        for name, values in (("GeomSet", [-1]), ("ThinGeomSet", [0])):
            call_analysis_tool("analysis_set_int", host,
                               {"analysis": "VSPAEROComputeGeometry", "name": name, "values": values},
                               tool_context)
        call_analysis_tool("execute_analysis", host, {"analysis": "VSPAEROComputeGeometry"}, tool_context)

    @staticmethod
    def _converged(history: list[float], threshold: float, cl_history: list[float] | None = None) -> bool:
        """Converged when the residual reaches the threshold, or when the solution
        stops moving: the residual plateaus and CL is stable across iterations."""
        if not history:
            return False
        if history[-1] <= threshold:
            return True
        tail = history[-3:]
        if len(tail) == 3 and (max(tail) - min(tail)) < 0.05:
            return True
        cl = (cl_history or [])[-3:]
        if len(cl) == 3:
            spread = max(cl) - min(cl)
            scale = max(abs(sum(cl) / 3.0), 1e-6)
            return spread / scale < 0.01
        return False

    def _reference_quantities(self, project_id: str) -> dict[str, float]:
        """The reference area/span/chord the coefficients are computed against."""
        sizing = self.database.get_sizing(project_id)
        if not sizing:
            return {}
        return {
            "sref": float(sizing.get("wing_area_m2") or 0.0),
            "bref": float(sizing.get("span_m") or 0.0),
            "cref": float(sizing.get("mean_chord_m") or 0.0),
        }

    def _run_sweep(self, host: Any, tool_context: ToolContext, payload: dict[str, Any],
                   reference: dict[str, float] | None = None,
                   wait_seconds: float = 120.0) -> tuple[list[dict[str, Any]], list[str]]:
        analysis = "VSPAEROSweep"
        call_analysis_tool("analysis_defaults", host, {"analysis": analysis}, tool_context)
        ints = [
            ("GeomSet", [-1]), ("ThinGeomSet", [0]),
            ("AlphaNpts", [int(payload.get("alpha_npts", 3))]),
            ("MachNpts", [int(payload.get("mach_npts", 1))]),
            ("WakeNumIter", [int(payload.get("wake_iter", 10))]),
            ("FixedWakeFlag", [1 if payload.get("fixed_wake") else 0]),
            # Manual reference: without this VSPAERO ignores Sref/bref/cref.
            ("RefFlag", [0]),
        ]
        doubles = [
            ("AlphaStart", [float(payload.get("alpha_start", -2))]),
            ("AlphaEnd", [float(payload.get("alpha_end", 6))]),
            ("MachStart", [float(payload.get("mach", 0.05))]),
            ("MachEnd", [float(payload.get("mach", 0.05))]),
        ]
        for name, values in ints:
            call_analysis_tool("analysis_set_int", host, {"analysis": analysis, "name": name, "values": values}, tool_context)
        for name, values in doubles:
            call_analysis_tool("analysis_set_double", host, {"analysis": analysis, "name": name, "values": values}, tool_context)
        # Pin the reference quantities: VSPAERO's defaults are not our geometry.
        for name, value in (reference or {}).items():
            if value and name in ("sref", "bref", "cref"):
                call_analysis_tool("analysis_set_double", host, {
                    "analysis": analysis, "name": {"sref": "Sref", "bref": "bref", "cref": "cref"}[name],
                    "values": [float(value)],
                }, tool_context)
        call_analysis_tool("execute_analysis", host, {"analysis": analysis}, tool_context)

        # The sweep runs the solver in a worker. Each alpha case becomes its own
        # VSPAERO_History result; inside one result the rows are wake iterations,
        # so the case's answer is the last row.
        count = 0
        attempts = max(1, int(wait_seconds / 0.5))
        for _ in range(attempts):
            names = call_analysis_tool("get_results_names", host, {}, tool_context).outputs
            if isinstance(names, list) and "VSPAERO_History" in names:
                count = int(call_analysis_tool("get_num_results", host,
                                               {"name": "VSPAERO_History"}, tool_context).outputs or 0)
                if count:
                    break
            time.sleep(0.5)
        if not count:
            output = call_analysis_tool("get_vspaero_output", host, {}, tool_context).outputs
            raise ValueError(f"VSPAERO sweep produced no history; solver output: {str(output)[-400:]}")

        fields = {
            "alpha": "Alpha",
            "mach": "Mach",
            "cl": "CLtot",
            "cd": "CDtot",
            "cmy": "CMytot",
            "ld": "L/D",
            "residual": "log10( MaxResidual )",
        }
        cases: list[dict[str, Any]] = []
        for index in range(count):
            result_id = call_analysis_tool("find_results", host,
                                           {"name": "VSPAERO_History", "index": index},
                                           tool_context).outputs
            if not result_id:
                continue
            case: dict[str, Any] = {"result_id": str(result_id)}
            for key, name in fields.items():
                try:
                    values = call_analysis_tool("get_double_results", host,
                                                {"result_id": str(result_id), "data_name": name},
                                                tool_context).outputs
                except Exception:
                    values = []
                series = [float(item) for item in (values or []) if isinstance(item, (int, float))]
                case[key] = series[-1] if series else None
                if key == "alpha":
                    case["wake_iterations"] = len(series)
                if key == "residual":
                    case["residual_history"] = series
                if key == "cl":
                    case["cl_history"] = series
            case["converged"] = self._converged(
                case.get("residual_history") or [],
                float(payload.get("residual_threshold", -2.0)),
                case.get("cl_history") or [],
            )
            cases.append(case)

        warnings: list[str] = []
        alphas = [round(case["alpha"], 4) for case in cases if case.get("alpha") is not None]
        if len(cases) > 1 and len(set(alphas)) == 1:
            warnings.append("VSPAERO 对每个工况报告了相同的 Alpha，工况角度需要复核")
        unconverged = [case for case in cases if not case["converged"]]
        if unconverged:
            warnings.append(
                f"{len(unconverged)}/{len(cases)} 个工况未达到收敛标准"
                f"（残差阈值 {payload.get('residual_threshold', -2.0)} 或残差不再改善）"
            )
        return cases, warnings

    def _read_result_fields(self, host: Any, tool_context: ToolContext, result_id: str) -> dict[str, Any]:
        """Every numeric field the engine exposes for one result, uninterpreted."""
        names = call_analysis_tool("get_data_names", host, {"result_id": result_id}, tool_context).outputs
        fields: dict[str, Any] = {}
        if not isinstance(names, list):
            return fields
        for name in names:
            try:
                value = call_analysis_tool("get_double_results", host,
                                           {"result_id": result_id, "data_name": str(name)},
                                           tool_context).outputs
            except Exception:
                continue
            if isinstance(value, list) and value and all(isinstance(item, (int, float)) for item in value):
                fields[str(name)] = value
        return fields

    def _save_aero_artifact(self, project: Project, mode: str, payload: dict[str, Any],
                            task_id: str | None = None) -> Any:
        metadata: dict[str, Any] = {"mode": mode, "analysis": payload.get("analysis")}
        if task_id:
            # Bind the result to the task that produced it; readers must never use
            # "the latest sweep" as a substitute for this job's own result.
            metadata["task_id"] = task_id
        artifact = self.artifacts.create(
            artifact_id=new_id(),
            project_id=project.id,
            revision_id=project.current_revision_id,
            artifact_type="aero_result",
            json_payload={"mode": mode, **payload},
            metadata=metadata,
        )
        self.database.save_artifact(artifact)
        return artifact

    def run_performance(self, context: TaskContext) -> dict[str, Any]:
        """Turn the latest sweep into cruise power, endurance, range and constraints."""
        task = context.task
        project = self.database.get_project(task.project_id)
        if project is None:
            raise ValueError("project not found")
        sizing_payload = self.database.get_sizing(project.id)
        requirements_payload = self.database.get_requirements(project.id)
        if sizing_payload is None or requirements_payload is None:
            raise ValueError("performance needs sizing and requirements")
        geometry = self._latest_geometry(project.id)
        if geometry is None:
            raise ValueError("performance needs a built geometry; run the geometry step first")
        checks = (geometry.get("metadata") or {}).get("checks") or {}
        if not checks or not all(checks.values()):
            raise ValueError("performance needs a geometry whose checks all pass")
        sweep = self._latest_sweep(project.id)
        if sweep is None:
            raise ValueError("performance needs a sweep result")
        if not (sweep.get("cases") or []) or not (sweep.get("reference") or {}).get("sref"):
            raise ValueError("performance needs a sweep with cases and a reference area")
        context.progress(0.3, "performance")
        result = compute_performance(
            Requirements.model_validate(requirements_payload),
            SizingResult.model_validate(sizing_payload),
            sweep.get("cases") or [],
            reference_area_m2=sizing_payload["wing_area_m2"],
            air_density_kg_m3=1.225,
        )
        artifact = self.artifacts.create(
            artifact_id=new_id(),
            project_id=project.id,
            revision_id=project.current_revision_id,
            artifact_type="performance",
            json_payload=result.model_dump(mode="json"),
            metadata={"aero_cases": len(sweep.get("cases") or []), "sweep_artifact_id": sweep.get("artifact_id"),
                      "geometry_artifact_id": geometry["id"]},
        )
        self.database.save_artifact(artifact)
        project.stage = DesignStage.performance
        project.updated_at = utcnow()
        self.database.save_project(project)
        summary = (f"性能估算：续航 {result.endurance_h:.2f} h，航程 {result.range_km:.0f} km"
                   if result.endurance_h is not None and result.range_km is not None else "性能评估：缺少与巡航工况匹配的证据")
        self.database.add_event(project.id, "performance", "performance", summary)
        context.progress(0.9, "performance_done")
        return {"artifact_id": artifact.id, "endurance_h": result.endurance_h}

    def constraint_summary(self, project_id: str) -> dict[str, Any]:
        """Merge sizing, aero and performance constraints into one review table."""
        items: list[dict[str, Any]] = []
        sizing = self.database.get_sizing(project_id)
        if sizing:
            for item in sizing.get("constraints") or []:
                items.append({
                    "source": "sizing",
                    "name": item.get("name"),
                    "expression": item.get("expression"),
                    "status": item.get("status"),
                    "measured": item.get("measured"),
                    "limit": item.get("limit"),
                    "unit": item.get("unit"),
                    "severity": item.get("severity", "hard"),
                    "basis": item.get("basis"),
                })
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type != "aero_result":
                continue
            data = json.loads(self.artifacts.read_bytes(artifact.content_hash))
            if data.get("mode") != "sweep":
                continue
            cases = data.get("cases") or []
            converged = [case for case in cases if case.get("converged")]
            items.append({
                "source": "aero",
                "name": "sweep_converged",
                "expression": "every swept case converged",
                "status": "satisfied" if cases and len(converged) == len(cases) else "violated",
                "measured": len(converged),
                "limit": len(cases),
                "unit": "cases",
                "severity": "hard",
            })
            break
        performance = next(
            (json.loads(self.artifacts.read_bytes(artifact.content_hash).decode("utf-8"))
             for artifact in reversed(self.database.list_artifacts(project_id))
             if artifact.type == "performance"),
            None,
        )
        if performance:
            for item in performance.get("constraints") or []:
                items.append({
                    "source": "performance",
                    "name": item.get("name"),
                    "expression": item.get("expression"),
                    "status": item.get("status"),
                    "measured": item.get("measured"),
                    "limit": item.get("limit"),
                    "unit": item.get("unit"),
                    "severity": item.get("severity", "hard"),
                    "basis": item.get("basis"),
                })
        blocking = [item for item in items if item["severity"] == "hard" and item["status"] not in ("satisfied", "not_applicable")]
        # A green subset cannot authorize freeze if evidence for another stage is absent.
        from app.agent3.verifier import verify_project
        return {
            "items": items,
            "blocking": blocking,
            "ready_to_freeze": bool(items) and not blocking and verify_project(self, project_id).ready,
        }

    def _record_model_call(self, call: dict[str, Any]) -> None:
        self.database.save_model_call(self._model_project, call)

    def set_model_project(self, project_id: str | None) -> None:
        self._model_project = project_id

    def _sweep_cases(self, project_id: str) -> list[dict[str, Any]]:
        sweep = self._latest_sweep(project_id)
        return (sweep or {}).get("cases") or []

    def _current_performance(self, project_id: str) -> dict[str, Any] | None:
        return self._latest_artifact(project_id, "performance")

    def _latest_geometry(self, project_id: str) -> dict[str, Any] | None:
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type == "geometry_vsp3":
                return {"metadata": artifact.metadata, "id": artifact.id}
        return None

    def _latest_artifact(self, project_id: str, artifact_type: str) -> dict[str, Any] | None:
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type != artifact_type:
                continue
            try:
                return json.loads(self.artifacts.read_bytes(artifact.content_hash))
            except Exception:  # noqa: BLE001 - binary artifacts are not queryable
                return None
        return None

    def _latest_sweep(self, project_id: str) -> dict[str, Any] | None:
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type != "aero_result":
                continue
            data = json.loads(self.artifacts.read_bytes(artifact.content_hash))
            if data.get("mode") == "sweep":
                return {**data, "artifact_id": artifact.id}
        return None

    def resume_design(self, project: Project, concept_id: str) -> DesignRevision:
        requirements_payload = self.database.get_requirements(project.id)
        if requirements_payload is None:
            raise ValueError("project has no requirements")
        concepts = [concept.model_dump(mode="json")
                    for concept in self.database.list_concepts(project.id)]
        sizing = design_flow.finalize_sizing(
            Requirements.model_validate(requirements_payload), concept_id, concepts
        ).model_dump(mode="json")
        self.database.save_sizing(project.id, None, sizing)
        revision = DesignRevision(
            id=new_id(),
            project_id=project.id,
            parent_id=project.current_revision_id,
            reason=f"concept {concept_id} approved",
            created_by="user",
            status="approved",
        )
        self.database.save_revision(revision)
        artifact = self.artifacts.create(
            artifact_id=new_id(),
            project_id=project.id,
            revision_id=revision.id,
            artifact_type="requirements",
            json_payload=self.database.get_requirements(project.id),
        )
        self.database.save_artifact(artifact)
        project.current_revision_id = revision.id
        project.stage = DesignStage.sizing
        project.status = ProjectStatus.active
        project.updated_at = utcnow()
        self.database.save_project(project)
        self.database.add_event(project.id, "sizing", "stage", "概念已批准，进入初步尺寸")
        return revision



def _build_checkpointer(settings: Settings):
    """A SQLite checkpointer beside the agent database; falls back to memory."""
    try:
        import sqlite3

        from langgraph.checkpoint.sqlite import SqliteSaver

        path = settings.database_path.parent / "checkpoints.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(path), check_same_thread=False)
        return SqliteSaver(connection)
    except Exception:  # noqa: BLE001 - the agent still works, just without persistence
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        # Resolve the data home after agent/.env, matching the other settings that
        # AppState reads from the same file. An explicit Settings still wins.
        load_env_file()
        settings = load_settings()
    state = AppState(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.agent = state
        yield

    app = FastAPI(title="WebVSP Aircraft Design Agent", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5191", "http://localhost:5191",
                       "http://127.0.0.1:4175", "http://localhost:4175"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.agent = state
    app.include_router(build_agent3_router())

    def agent(request: Request | WebSocket) -> AppState:
        return request.app.state.agent  # type: ignore[union-attr]

    # -------------------------------------------------------------- health

    @app.websocket("/ws/host")
    async def host_socket(websocket: WebSocket) -> None:
        current = agent(websocket)  # type: ignore[arg-type]
        await websocket.accept()
        loop = asyncio.get_running_loop()

        async def send(payload: str) -> None:
            await websocket.send_text(payload)

        host = WebSocketHost(send, loop)
        try:
            while True:
                wire = await websocket.receive_text()
                message = json.loads(wire)
                if message.get("type") == "hello":
                    session_id = message.get("session_id")
                    if not isinstance(session_id, str) or not re.fullmatch(r"[0-9a-f-]{36}", session_id):
                        session_id = None
                    if host.session_id is None:
                        host.session_id = session_id
                        current.hosts.connect(host, session_id)
                    await websocket.send_text(json.dumps({"type": "welcome", "host": "webvsp"}))
                    continue
                host.resolve(message, wire_bytes=len(wire.encode("utf-8")) if host.is_measured_reply(message.get("id")) else None)
        except WebSocketDisconnect:
            pass
        finally:
            host.close()
            current.hosts.disconnect(host)

    @app.post("/api/host/call")
    def host_call(body: HostCall, request: Request) -> dict[str, Any]:
        """Run one API call on the connected page (tools and tests use this)."""
        current = agent(request)
        if body.api.startswith(("agent_workspace_", "engineering_")) or body.api == "agent_operation_get_receipt":
            raise HTTPException(status_code=403, detail="Scoped tools require an Agent run")
        host = current.hosts.host
        if host is None:
            raise HTTPException(status_code=409, detail="no WebVSP host connected")
        try:
            return {"value": host.call(body.api, body.args)}
        except Exception as error:  # noqa: BLE001 - reported to the caller
            raise HTTPException(status_code=502, detail=str(error)) from error

    @app.post("/api/projects/{project_id}/python")
    def run_python(project_id: str, body: PythonRun, request: Request) -> dict[str, Any]:
        """Fallback: run a Python script in the page session and return its result."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        host = current.hosts.host
        if host is None:
            raise HTTPException(status_code=409, detail="no WebVSP host connected")
        tool_context = ToolContext(project_id=project.id, revision_id=project.current_revision_id,
                                   record=current.database.save_tool_execution)
        try:
            execution = call_tool("run_python", host, {"code": body.code}, tool_context)
        except Exception as error:  # noqa: BLE001 - reported to the caller
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {"execution_id": execution.execution_id, "result": execution.outputs}

    @app.get("/api/projects/{project_id}/snapshot")
    def model_snapshot(project_id: str, request: Request) -> dict[str, Any]:
        """What the live page model contains right now (ad-hoc questions)."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        host = current.hosts.host
        if host is None:
            raise HTTPException(status_code=409, detail="no WebVSP host connected")
        tool_context = ToolContext(project_id=project.id, revision_id=project.current_revision_id,
                                   record=current.database.save_tool_execution)
        snapshot = call_tool("model_snapshot", host, {}, tool_context)
        mass = call_tool("run_mass_props", host, {}, tool_context)
        return {
            "model": snapshot.outputs,
            "mass_props_result_id": mass.outputs,
            "sizing": current.database.get_sizing(project_id),
            "performance": next(
                (json.loads(current.artifacts.read_bytes(artifact.content_hash).decode("utf-8"))
                 for artifact in reversed(current.database.list_artifacts(project_id))
                 if artifact.type == "performance"),
                None,
            ),
        }

    @app.get("/api/agent/model")
    def agent_model(request: Request) -> dict[str, Any]:
        return agent(request).llm.config.public()

    @app.post("/api/host/disconnect")
    def host_disconnect(request: Request) -> dict[str, Any]:
        current = agent(request)
        current.hosts.disconnect()
        return {"connected": False}

    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        current: AppState = agent(request)
        return {
            "status": "ok",
            "home": str(current.settings.home),
            "database": str(current.settings.database_path),
            "host": current.hosts.available,
        }

    # ------------------------------------------------------------ projects

    @app.post("/api/projects", response_model=Project)
    def create_project(body: CreateProject, request: Request) -> Project:
        current = agent(request)
        project = Project(id=new_id(), name=body.name, description=body.description)
        current.database.save_project(project)
        current.database.add_event(project.id, "requirements", "project", "项目已创建")
        return project

    @app.get("/api/projects", response_model=list[Project])
    def list_projects(request: Request) -> list[Project]:
        return agent(request).database.list_projects()

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        approval = current.database.pending_approval(project_id)
        return {
            "project": project,
            "requirements": current.database.get_requirements(project_id),
            "concepts": [concept.model_dump(mode="json") for concept in current.database.list_concepts(project_id)],
            "sizing": current.database.get_sizing(project_id),
            "performance": next(
                (json.loads(current.artifacts.read_bytes(artifact.content_hash).decode("utf-8"))
                 for artifact in reversed(current.database.list_artifacts(project_id))
                 if artifact.type == "performance"),
                None,
            ),
            "comparison": next(
                (json.loads(current.artifacts.read_bytes(artifact.content_hash).decode("utf-8"))
                 for artifact in reversed(current.database.list_artifacts(project_id))
                 if artifact.type == "concept_comparison"),
                None,
            ),
            "geometry": next(
                (artifact.model_dump(mode="json")
                 for artifact in reversed(current.database.list_artifacts(project_id))
                 if artifact.type == "geometry_vsp3"),
                None,
            ),
            "assumptions": current.database.list_assumptions(project_id),
            "constraints": current.database.list_constraints(project_id),
            "tasks": [task.model_dump(mode="json") for task in current.database.list_tasks(project_id)],
            "revisions": [revision.model_dump(mode="json") for revision in current.database.list_revisions(project_id)],
            "pending_approval": approval.model_dump(mode="json") if approval else None,
            "events": current.database.list_events(project_id, limit=50),
            "tool_executions": current.database.list_tool_executions(project_id),
            "constraints_summary": current.constraint_summary(project_id),
        }

    # -------------------------------------------------------- requirements

    @app.put("/api/projects/{project_id}/requirements", response_model=Requirements)
    def put_requirements(project_id: str, body: Requirements, request: Request) -> Requirements:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        current.database.save_requirements(project_id, project.current_revision_id, body.model_dump(mode="json"))
        project.updated_at = utcnow()
        current.database.save_project(project)
        return body

    # ------------------------------------------------------------- workflow

    @app.post("/api/projects/{project_id}/requirements/analyze")
    def analyze_text(project_id: str, body: AnalyzeRequirements, request: Request) -> dict[str, Any]:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        try:
            use_llm = body.use_llm and current.llm.config.configured
            current.set_model_project(project.id)
            analysis = analyze_requirements(body.text, current.llm if use_llm else None)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        result = analysis.model_dump(mode="json")
        result["applied"] = False
        if body.apply:
            if not analysis.ready:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": "requirements still need answers",
                        "blocking": [question.id for question in analysis.blocking_questions()],
                    },
                )
            payload = analysis.requirements.model_dump(mode="json")
            payload["_source_text"] = body.text
            current.database.save_requirements(project_id, project.current_revision_id, payload)
            project.updated_at = utcnow()
            current.database.save_project(project)
            current.database.add_event(project_id, "requirements", "requirements", "需求已从文本提取并确认")
            result["applied"] = True
        return result

    @app.post("/api/projects/{project_id}/concepts/compare")
    def compare_concepts_endpoint(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        requirements = current.database.get_requirements(project_id)
        if requirements is None:
            raise HTTPException(status_code=409, detail="requirements are missing")
        comparison = compare_concepts(Requirements.model_validate(requirements))
        return comparison.model_dump(mode="json")

    @app.post("/api/projects/{project_id}/design/start", response_model=Task)
    def start_design(project_id: str, request: Request) -> Task:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        if current.database.get_requirements(project_id) is None:
            raise HTTPException(status_code=409, detail="requirements are missing")
        return current.runner.submit(
            project_id=project_id,
            task_type=TaskType.requirement_analysis,
            revision_id=project.current_revision_id,
        )

    @app.post("/api/projects/{project_id}/geometry/build", response_model=Task)
    def build_geometry_endpoint(project_id: str, request: Request) -> Task:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        if current.database.get_sizing(project_id) is None:
            raise HTTPException(status_code=409, detail="approve a concept first")
        return current.runner.submit(
            project_id=project_id,
            task_type=TaskType.geometry_build,
            revision_id=project.current_revision_id,
            requires_host=True,
        )

    @app.post("/api/projects/{project_id}/performance/run", response_model=Task)
    def run_performance_endpoint(project_id: str, request: Request) -> Task:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        if current._latest_sweep(project_id) is None:
            raise HTTPException(status_code=409, detail="run a sweep first")
        return current.runner.submit(project_id=project_id, task_type=TaskType.performance,
                                     revision_id=project.current_revision_id)

    @app.post("/api/projects/{project_id}/analysis/run", response_model=Task)
    def run_analysis(project_id: str, request: Request, body: AnalysisRun | None = None) -> Task:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        return current.runner.submit(
            project_id=project_id,
            task_type=TaskType.vspaero,
            revision_id=project.current_revision_id,
            payload=(body.model_dump() if body else {"mode": "compute"}),
            requires_host=True,
        )

    @app.post("/api/approvals/{approval_id}/decide")
    def decide(approval_id: str, body: Decision, request: Request) -> dict[str, Any]:
        current = agent(request)
        approval = current.database.get_approval(approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail="approval not found")
        if approval.status != "pending":
            raise HTTPException(status_code=409, detail="approval already decided")
        project = current.database.get_project(approval.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        if body.decision == "approved":
            if not body.concept_id:
                raise HTTPException(status_code=400, detail="concept_id is required when approving")
            if approval.payload.get("sizing_requirements") != current.database.get_requirements(project.id):
                raise HTTPException(status_code=409, detail="Requirements changed or were not recorded; rerun concept screening")
            try:
                design_flow.finalize_sizing(Requirements.model_validate(approval.payload["sizing_requirements"]),
                                           body.concept_id, approval.payload.get("concepts") or [])
            except ValueError as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
        approval.status = body.decision  # type: ignore[assignment]
        approval.decided_at = utcnow()
        approval.decided_by = "user"
        current.database.save_approval(approval)
        if body.decision == "rejected":
            project.status = ProjectStatus.waiting_for_user
            project.updated_at = utcnow()
            current.database.save_project(project)
            return {"approval": approval.model_dump(mode="json"), "revision": None}
        concept_id = body.concept_id
        if not concept_id:
            raise HTTPException(status_code=400, detail="concept_id is required when approving")
        revision = current.resume_design(project, concept_id)
        return {"approval": approval.model_dump(mode="json"), "revision": revision.model_dump(mode="json")}

    # ---------------------------------------------------------------- tasks

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        task = current.database.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        return {
            "task": task.model_dump(mode="json"),
            "events": [event.model_dump(mode="json") for event in current.database.list_task_events(task_id)],
        }

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        task = current.runner.cancel(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        return task.model_dump(mode="json")

    @app.get("/api/projects/{project_id}/sizing")
    def get_sizing(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        sizing = current.database.get_sizing(project_id)
        if sizing is None:
            raise HTTPException(status_code=404, detail="no sizing result yet")
        return sizing

    @app.get("/api/projects/{project_id}/constraints")
    def project_constraints(project_id: str, request: Request) -> dict[str, Any]:
        """Every constraint the design has produced, with its source and the gate."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        return current.constraint_summary(project_id)

    @app.get("/api/projects/{project_id}/tool-executions")
    def list_tool_executions(project_id: str, request: Request) -> list[dict[str, Any]]:
        return agent(request).database.list_tool_executions(project_id)

    @app.get("/api/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        data = current.artifacts.read_bytes(artifact.content_hash)
        try:
            return {"artifact": artifact.model_dump(mode="json"), "data": json.loads(data)}
        except json.JSONDecodeError:
            return {"artifact": artifact.model_dump(mode="json"), "data": None, "size": len(data)}

    @app.get("/api/artifacts/{artifact_id}/raw")
    def artifact_raw(artifact_id: str, request: Request):
        current = agent(request)
        artifact = current.database.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        from fastapi.responses import Response

        media = {"report_pdf": "application/pdf", "design_package": "application/zip",
                 "geometry_vsp3": "application/octet-stream"}.get(artifact.type, "text/html; charset=utf-8")
        extension = {"report_pdf": "pdf", "design_package": "zip", "geometry_vsp3": "vsp3"}.get(artifact.type, "html")
        return Response(content=current.artifacts.read_bytes(artifact.content_hash),
                        media_type=media,
                        headers={"content-disposition": f'inline; filename="{artifact_id}.{extension}"'})

    @app.get("/api/projects/{project_id}/artifacts")
    def list_artifacts(project_id: str, request: Request) -> list[dict[str, Any]]:
        current = agent(request)
        return [artifact.model_dump(mode="json") for artifact in current.database.list_artifacts(project_id)]

    return app

