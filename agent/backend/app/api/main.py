"""The Phase 0 HTTP API.

The browser talks to this service, not to the engine. Every endpoint is a thin
translation: the workflow, the store and the task runner do the work.
"""
from __future__ import annotations

import asyncio
import json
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
from app.graph.workflow import build_design_graph, pending_interrupt
from app.skills.geometry.build import build_geometry
from app.skills.geometry.plan import plan_geometry
from app.skills.concepts.comparison import compare_concepts
from app.skills.requirements.analyze import analyze as analyze_requirements
from app.skills.performance.performance import compute_performance
from app.skills.sizing.sizing import SizingResult
from app.tools.analysis import call_analysis_tool
from app.agent.executor import run_plan
from app.agent.task_plan import build_plan
from app.agent.design_doc import (
    DesignDoc,
    apply_to_requirements,
    build_doc,
    diff,
    normalize_changes,
    patch_payload,
    recompute,
    revision_for,
    summarize,
)
from app.agent3.api import build_router as build_agent3_router
from app.agent3.store import AgentStore
from app.agent.diagnosis import diagnose as diagnose_constraints
from app.agent.ledger import build_design_ledger, build_progress
from app.agent.planner import plan_turn
from app.agent.policy import classify as classify_action
from app.agent.report import collect as collect_report, llm_summary, render_html
from app.agent.report_package import build_package, render_pdf
from app.agent.memory import build_memory
from app.agent.queries import answer as answer_question
from app.agent.router import RouteDecision, classify_script, route, route_with_llm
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


class AgentTurn(BaseModel):
    text: str = Field(min_length=1)
    confirm: bool = False


class PlanApprove(BaseModel):
    ledger_id: str = Field(min_length=1)


class DiagnoseRequest(BaseModel):
    use_llm: bool = False


class PatchRequest(BaseModel):
    changes: list[dict[str, Any]] = Field(min_length=1)
    reason: str = ""
    confirmed: bool = False


class WhatIfRequest(BaseModel):
    overrides: dict[str, float] = Field(min_length=1)
    reason: str = ""


class PlanRequest(BaseModel):
    text: str = Field(min_length=1)
    intent: str = "auto"


class PlanRunRequest(BaseModel):
    plan: dict[str, Any]
    confirm: bool = False


class ReportRequest(BaseModel):
    use_llm: bool = False
    pdf: bool = True


class ScriptRequest(BaseModel):
    code: str = Field(min_length=1)
    approved: bool = False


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
        self._model_project: str | None = None
        self.settings = settings.ensure()
        self.database = Database(settings.database_path)
        self.database.init()
        self.artifacts = ArtifactStore(settings.artifacts_dir)
        self.hosts = HostRegistry()
        self.runner = TaskRunner(self.database, hosts=self.hosts)
        self.graph = build_design_graph()
        self.runner.register(TaskType.requirement_analysis, self.run_design)
        self.runner.register(TaskType.geometry_build, self.run_geometry_build)
        self.runner.register(TaskType.vspaero, self.run_vspaero)
        self.runner.register(TaskType.performance, self.run_performance)
        self.runner.recover()

    # ------------------------------------------------------------- workflow

    def run_design(self, context: TaskContext) -> dict[str, Any]:
        task = context.task
        project = self.database.get_project(task.project_id)
        if project is None:
            raise ValueError("project not found")
        requirements_payload = self.database.get_requirements(project.id)
        if requirements_payload is None:
            raise ValueError("project has no requirements")
        context.progress(0.1, "normalize_requirements")
        config = {"configurable": {"thread_id": project.id}}
        result = self.graph.invoke(
            {"project_id": project.id, "requirements": requirements_payload}, config
        )
        self.mark_ledger_task(project.id, "task-requirements", "done")
        context.progress(0.6, "generate_concepts")
        concepts = [Concept.model_validate(item) for item in result.get("concepts") or []]
        self.database.save_concepts(project.id, None, concepts)
        payload = pending_interrupt(result)
        if payload is None:
            return {"stage": result.get("stage"), "concepts": len(concepts)}
        approval = Approval(
            id=new_id(),
            project_id=project.id,
            stage=DesignStage.concepts,
            kind="concept",
            summary=payload.get("summary", "请选择一个设计概念"),
            payload=payload,
        )
        self.database.save_approval(approval)
        comparison = result.get("comparison")
        if isinstance(comparison, dict):
            artifact = self.artifacts.create(
                artifact_id=new_id(),
                project_id=project.id,
                revision_id=project.current_revision_id,
                artifact_type="concept_comparison",
                json_payload=comparison,
            )
            self.database.save_artifact(artifact)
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
        self.mark_ledger_task(project.id, "task-geometry", "done", artifact.id)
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
            })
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
        })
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

    def _save_aero_artifact(self, project: Project, mode: str, payload: dict[str, Any]) -> Any:
        artifact = self.artifacts.create(
            artifact_id=new_id(),
            project_id=project.id,
            revision_id=project.current_revision_id,
            artifact_type="aero_result",
            json_payload={"mode": mode, **payload},
            metadata={"mode": mode, "analysis": payload.get("analysis")},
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
        )
        artifact = self.artifacts.create(
            artifact_id=new_id(),
            project_id=project.id,
            revision_id=project.current_revision_id,
            artifact_type="performance",
            json_payload=result.model_dump(mode="json"),
            metadata={"aero_cases": len(sweep.get("cases") or [])},
        )
        self.database.save_artifact(artifact)
        project.stage = DesignStage.performance
        project.updated_at = utcnow()
        self.database.save_project(project)
        self.database.add_event(project.id, "performance", "performance",
                                f"性能估算：续航 {result.endurance_h:.2f} h，航程 {result.range_km:.0f} km")
        self.mark_ledger_task(project.id, "task-performance", "done", artifact.id)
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
                    "severity": "hard",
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
                    "severity": "hard",
                })
        blocking = [item for item in items if item["status"] != "satisfied"]
        return {
            "items": items,
            "blocking": blocking,
            "ready_to_freeze": bool(items) and not blocking,
        }

    def _record_model_call(self, call: dict[str, Any]) -> None:
        self.database.save_model_call(self._model_project, call)

    def set_model_project(self, project_id: str | None) -> None:
        self._model_project = project_id

    def mark_ledger_task(self, project_id: str, task_id: str, status: str,
                         evidence_id: str | None = None) -> None:
        ledger = self.load_ledger(project_id)
        if ledger is None:
            return
        for task in ledger.tasks:
            if task.id == task_id:
                task.status = status
                if evidence_id:
                    task.evidence_ids = sorted({*task.evidence_ids, evidence_id})
        self.database.save_ledger(project_id, ledger.model_dump(mode="json"))

    def save_ledger(self, ledger: Any) -> None:
        self.database.save_ledger(ledger.project_id, ledger.model_dump(mode="json"))

    def load_ledger(self, project_id: str) -> Any:
        payload = self.database.get_ledger(project_id)
        if not payload:
            return None
        from app.agent.ledger import TaskLedger

        return TaskLedger.model_validate(payload)

    def approve_ledger(self, ledger: Any) -> Any:
        from app.agent.ledger import TaskLedger

        updated = TaskLedger.model_validate({
            **ledger.model_dump(mode="json"),
            "status": "approved",
        })
        self.database.save_ledger(updated.project_id, updated.model_dump(mode="json"))
        return updated

    def progress_ledger(self, project_id: str) -> Any:
        return build_progress(
            project_id,
            self.database.get_requirements(project_id),
            self.database.get_sizing(project_id),
            self._latest_geometry(project_id),
            self._latest_sweep(project_id),
            self._latest_artifact(project_id, "performance"),
            self.constraint_summary(project_id),
        )

    def project_memory(self, project_id: str) -> Any:
        return build_memory(
            self.database.get_requirements(project_id),
            [approval.model_dump(mode="json") for approval in self.database.list_approvals(project_id)],
            [concept.model_dump(mode="json") for concept in self.database.list_concepts(project_id)],
            self.database.get_sizing(project_id),
            self.progress_ledger(project_id).risks,
        )

    # ------------------------------------------------------------ design doc

    def _requirements(self, project_id: str) -> Requirements | None:
        payload = self.database.get_requirements(project_id)
        return Requirements.model_validate(payload) if payload else None

    def _sweep_cases(self, project_id: str) -> list[dict[str, Any]]:
        sweep = self._latest_sweep(project_id)
        return (sweep or {}).get("cases") or []

    def _current_performance(self, project_id: str) -> dict[str, Any] | None:
        return self._latest_artifact(project_id, "performance")

    def _design_snapshot(self, requirements: Requirements, sizing: dict[str, Any] | None,
                         performance: dict[str, Any] | None) -> dict[str, Any]:
        from app.agent.design_doc import _snapshot
        from app.skills.sizing.sizing import SizingResult

        parsed = SizingResult.model_validate(sizing) if sizing else None
        return _snapshot(requirements, parsed, performance)

    def design_document(self, project_id: str) -> DesignDoc:
        project = self.database.get_project(project_id)
        requirements = self._requirements(project_id)
        if requirements is None:
            return DesignDoc(project_id=project_id,
                             revision_id=project.current_revision_id if project else None)
        stored = self.database.get_design_doc(project_id) or {}
        return build_doc(requirements, self.database.get_sizing(project_id),
                         self.constraint_summary(project_id), stored.get("patches"),
                         project.current_revision_id if project else None, project_id)

    def _store_patch(self, project_id: str, patch: dict[str, Any], before_requirements: dict[str, Any]) -> None:
        stored = self.database.get_design_doc(project_id) or {"patches": []}
        patches = [item for item in stored.get("patches") or [] if item.get("id") != patch["id"]]
        patch = {**patch, "before_requirements": before_requirements}
        patches.append(patch)
        self.database.save_design_doc(project_id, {"patches": patches[-50:]})

    def apply_design_changes(self, project_id: str, changes: list[Any], reason: str = "",
                             created_by: str = "user") -> dict[str, Any]:
        """Apply a patch, recompute, record a revision. Undo restores the snapshot."""
        project = self.database.get_project(project_id)
        if project is None:
            raise ValueError("project not found")
        requirements = self._requirements(project_id)
        if requirements is None:
            raise ValueError("apply requirements before changing the design")
        normalized = normalize_changes(changes)
        cases = self._sweep_cases(project_id)
        before_sizing = self.database.get_sizing(project_id)
        if before_sizing is None:
            try:
                from app.agent.design_doc import sizing_of

                before_sizing = sizing_of(requirements).model_dump(mode="json")
            except ValueError:
                before_sizing = None
        before_perf = self._current_performance(project_id)
        before = self._design_snapshot(requirements, before_sizing, before_perf)
        updated = apply_to_requirements(requirements, normalized)
        sizing, performance = recompute(updated, cases)
        after = self._design_snapshot(updated, sizing.model_dump(mode="json"), performance)
        rows = diff(before, after)

        self.database.save_requirements(project_id, project.current_revision_id,
                                        updated.model_dump(mode="json"))
        self.database.save_sizing(project_id, project.current_revision_id,
                                  sizing.model_dump(mode="json"))
        if performance:
            artifact = self.artifacts.create(
                artifact_id=new_id(), project_id=project_id,
                revision_id=project.current_revision_id, artifact_type="performance",
                json_payload=performance, metadata={"source": "design-doc"},
            )
            self.database.save_artifact(artifact)
        revision = revision_for(project_id, project.current_revision_id, normalized,
                                reason, created_by=created_by)  # type: ignore[arg-type]
        self.database.save_revision(revision)
        project.current_revision_id = revision.id
        project.updated_at = utcnow()
        self.database.save_project(project)
        patch = patch_payload(normalized, reason)
        patch.update({"applied": True, "revision_id": revision.id})
        self._store_patch(project_id, patch, requirements.model_dump(mode="json"))
        self.database.add_event(project_id, project.stage.value, "design_patch",
                                summarize(rows) or reason or "调整设计参数")
        return {"doc": self.design_document(project_id).model_dump(mode="json"),
                "delta": [row.model_dump(mode="json") for row in rows],
                "summary": summarize(rows), "changes": [c.model_dump(mode="json") for c in normalized],
                "revision": revision.model_dump(mode="json")}

    def undo_design_change(self, project_id: str) -> dict[str, Any]:
        stored = self.database.get_design_doc(project_id) or {}
        patches = stored.get("patches") or []
        applied = [patch for patch in patches if patch.get("applied") and patch.get("before_requirements")]
        if not applied:
            raise ValueError("nothing to undo")
        patch = applied[-1]
        requirements = Requirements.model_validate(patch["before_requirements"])
        sizing, performance = recompute(requirements, self._sweep_cases(project_id))
        project = self.database.get_project(project_id)
        project.current_revision_id = project.current_revision_id
        self.database.save_requirements(project_id, project.current_revision_id,
                                        requirements.model_dump(mode="json"))
        self.database.save_sizing(project_id, project.current_revision_id,
                                  sizing.model_dump(mode="json"))
        if performance:
            artifact = self.artifacts.create(
                artifact_id=new_id(), project_id=project_id,
                revision_id=project.current_revision_id, artifact_type="performance",
                json_payload=performance, metadata={"source": "design-doc-undone"},
            )
            self.database.save_artifact(artifact)
        patch["applied"] = False
        self.database.save_design_doc(project_id, {"patches": patches})
        self.database.add_event(project_id, project.stage.value, "design_undo", "已撤销上一步")
        return {"doc": self.design_document(project_id).model_dump(mode="json"),
                "summary": "已撤销：" + (patch.get("reason") or "上一步"),
                "revision_id": project.current_revision_id}

    def whatif_design(self, project_id: str, overrides: dict[str, float]) -> dict[str, Any]:
        project = self.database.get_project(project_id)
        requirements = self._requirements(project_id)
        if project is None or requirements is None:
            raise ValueError("project not found or missing requirements")
        changes = normalize_changes([{"name": name, "new": value} for name, value in overrides.items()])
        cases = self._sweep_cases(project_id)
        before_sizing = self.database.get_sizing(project_id)
        if before_sizing is None:
            try:
                from app.agent.design_doc import sizing_of

                before_sizing = sizing_of(requirements).model_dump(mode="json")
            except ValueError:
                before_sizing = None
        before = self._design_snapshot(requirements, before_sizing,
                                       self._current_performance(project_id))
        updated = apply_to_requirements(requirements, changes)
        sizing, performance = recompute(updated, cases)
        after = self._design_snapshot(updated, sizing.model_dump(mode="json"), performance)
        rows = diff(before, after)
        return {"delta": [row.model_dump(mode="json") for row in rows],
                "summary": summarize(rows),
                "overrides": overrides,
                "changes": [c.model_dump(mode="json") for c in changes],
                "before": before, "after": after}

    def freeze_design(self, project_id: str) -> dict[str, Any]:
        project = self.database.get_project(project_id)
        if project is None:
            raise ValueError("project not found")
        constraints = self.constraint_summary(project_id)
        if not constraints.get("items") or constraints.get("blocking"):
            return {"frozen": False, "constraints": constraints,
                    "summary": "还有未满足的约束，不能冻结"}
        revision = (self.database.get_revision(project.current_revision_id)
                    if project.current_revision_id else None)
        if revision is None:
            revision = revision_for(project_id, None, [], "冻结设计")
            self.database.save_revision(revision)
        revision.status = "frozen"
        self.database.save_revision(revision)
        self.database.add_event(project_id, project.stage.value, "freeze", "设计已冻结")
        return {"frozen": True, "revision": revision.model_dump(mode="json"),
                "constraints": constraints,
                "summary": f"已冻结 {revision.id}：约束 {len(constraints['items'])} 项全部满足"}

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
                return data
        return None

    def resume_design(self, project: Project, concept_id: str) -> DesignRevision:
        config = {"configurable": {"thread_id": project.id}}
        result = self.graph.invoke(_resume(concept_id), config)
        sizing = result.get("sizing")
        if isinstance(sizing, dict):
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
        self.mark_ledger_task(project.id, "task-concepts", "done", revision.id)
        self.mark_ledger_task(project.id, "task-sizing", "done", revision.id)
        return revision


def _resume(concept_id: str):
    from langgraph.types import Command

    return Command(resume=concept_id)


def create_app(settings: Settings | None = None) -> FastAPI:
    state = AppState(settings or load_settings())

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
        current.hosts.connect(host)
        try:
            while True:
                message = json.loads(await websocket.receive_text())
                if message.get("type") == "hello":
                    await websocket.send_text(json.dumps({"type": "welcome", "host": "webvsp"}))
                    continue
                host.resolve(message)
        except WebSocketDisconnect:
            pass
        finally:
            host.close()
            current.hosts.disconnect()

    @app.post("/api/host/call")
    def host_call(body: HostCall, request: Request) -> dict[str, Any]:
        """Run one API call on the connected page (tools and tests use this)."""
        current = agent(request)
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

    @app.get("/api/projects/{project_id}/agent/model-calls")
    def model_calls(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        calls = current.database.list_model_calls(project_id)
        return {
            "calls": calls,
            "count": len(calls),
            "prompt_tokens": sum(call.get("prompt_tokens") or 0 for call in calls),
            "completion_tokens": sum(call.get("completion_tokens") or 0 for call in calls),
            "cost_usd": round(sum(call.get("cost_usd") or 0 for call in calls), 8),
            "errors": sum(1 for call in calls if not call.get("ok")),
        }

    @app.get("/api/agent/model")
    def agent_model(request: Request) -> dict[str, Any]:
        return agent(request).llm.config.public()

    @app.get("/api/projects/{project_id}/agent/design")
    def agent_design(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        if current.database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")
        return current.design_document(project_id).model_dump(mode="json")

    @app.post("/api/projects/{project_id}/agent/plan")
    def agent_task_plan(project_id: str, body: PlanRequest, request: Request) -> dict[str, Any]:
        """Generate a task-specific plan; no fixed design pipeline."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        doc = current.design_document(project_id)
        intent = body.intent
        if intent == "auto":
            from app.agent.planner import route_rules

            action = route_rules(body.text)
            if any(word in body.text for word in ("优化", "探索", "最优", "扫一遍", "扫一下")):
                intent = "optimize"
            elif any(word in body.text for word in ("参数", "几何", "导入")) and any(
                    word in body.text for word in ("多少", "查看", "看看")):
                intent = "inspect_param"
            else:
                intent = action.intent
        plan = build_plan(body.text, {**doc.model_dump(mode="json"), "project_id": project_id}, intent)
        return plan.model_dump(mode="json")

    @app.post("/api/projects/{project_id}/agent/plan/run")
    def agent_task_plan_run(project_id: str, body: PlanRunRequest, request: Request) -> dict[str, Any]:
        """Execute a generated plan step by step."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        from app.agent.task_plan import Plan

        plan = Plan.model_validate({**body.plan, "project_id": project_id})
        requirements = current._requirements(project_id)
        result = run_plan(plan, current, requirements, current._sweep_cases(project_id),
                          apply_best=body.confirm)
        return result

    @app.post("/api/projects/{project_id}/agent/patch")
    def agent_patch(project_id: str, body: PatchRequest, request: Request) -> dict[str, Any]:
        current = agent(request)
        if current.database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")
        structural = {"layout", "propulsion"}
        touched = {str(change.get("name")) for change in body.changes if isinstance(change, dict)}
        if touched & structural and not body.confirmed:
            raise HTTPException(status_code=409, detail={
                "requires_confirmation": True,
                "message": "改动布局/推进方式会影响整条链路，确认后再应用",
                "changes": body.changes,
            })
        try:
            return current.apply_design_changes(project_id, body.changes, body.reason)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/projects/{project_id}/agent/undo")
    def agent_undo(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        if current.database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")
        try:
            return current.undo_design_change(project_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/projects/{project_id}/agent/whatif")
    def agent_whatif(project_id: str, body: WhatIfRequest, request: Request) -> dict[str, Any]:
        current = agent(request)
        if current.database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")
        try:
            return current.whatif_design(project_id, body.overrides)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/projects/{project_id}/agent/freeze")
    def agent_freeze(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        if current.database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")
        return current.freeze_design(project_id)

    @app.post("/api/projects/{project_id}/agent/turn")
    def agent_turn(project_id: str, body: AgentTurn, request: Request) -> dict[str, Any]:
        """One sentence, one action: answer, patch, what-if, analysis, design or freeze."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        current.set_model_project(project.id)
        doc = current.design_document(project.id)
        action = plan_turn(body.text, doc, current.llm if current.llm.config.configured else None)
        risk, risk_reason = classify_action(action, doc)
        result: dict[str, Any] = {
            "action": {**action.model_dump(mode="json"), "risk": risk, "risk_reason": risk_reason},
        }

        if action.intent == "patch":
            if risk == "modal" and not body.confirm:
                result["pending"] = {"kind": "confirm", "text": risk_reason,
                                     "changes": [change.model_dump(mode="json") for change in action.changes]}
                return result
            try:
                applied = current.apply_design_changes(
                    project.id,
                    [change.model_dump(mode="json") for change in action.changes],
                    action.reason or "对话调整",
                )
            except ValueError as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
            result.update(applied)
            return result

        if action.intent == "whatif":
            overrides = action.overrides or {
                change.name: float(change.new or 0) for change in action.changes
                if change.name != "cruise_speed"
            }
            if not overrides:
                result["action"]["reason"] = "没听出要改哪个参数；可以说“如果续航 4 小时呢”"
                return result
            try:
                result["whatif"] = current.whatif_design(project.id, overrides)
            except ValueError as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
            return result

        if action.intent == "freeze":
            result["freeze"] = current.freeze_design(project.id)
            return result

        if action.intent == "design":
            # A design sentence carries its own requirements: extract and apply them
            # before planning, so the user does not have to fill a form first.
            try:
                analysis = analyze_requirements(
                    body.text, current.llm if current.llm.config.configured else None)
            except Exception:  # noqa: BLE001 - the rules-only path is enough to plan
                analysis = analyze_requirements(body.text)
            if analysis is not None and analysis.ready:
                payload = analysis.requirements.model_dump(mode="json")
                payload["_source_text"] = body.text
                current.database.save_requirements(project.id, project.current_revision_id, payload)
                current.database.add_event(project.id, "requirements", "requirements",
                                           "需求已从文本提取并确认")
                result["requirements"] = payload
            requirements = current.database.get_requirements(project.id)
            ledger = build_design_ledger(
                project.id, body.text,
                Requirements.model_validate(requirements) if requirements else None,
                project.current_revision_id,
            )
            current.save_ledger(ledger)
            result["plan"] = {
                "ledger_id": ledger.id,
                "steps": [task.name for task in ledger.tasks],
                "requires_approval": False,
                "next": "POST /api/projects/{id}/agent/plan/approve",
            }
            return result

        if action.intent == "analysis":
            result["plan"] = {
                "steps": ["VSPAEROComputeGeometry", "VSPAEROSweep", "读取工况结果"],
                "requires_approval": False,
                "next": "POST /api/projects/{id}/analysis/run",
            }
            return result

        if action.intent == "script":
            result["script"] = {
                "requires_approval": True,
                "next": "POST /api/projects/{id}/script",
                "hint": "把脚本放到 code 字段；写操作需要 approved=true",
            }
            return result

        host = current.hosts.host
        context = ToolContext(project_id=project.id, revision_id=project.current_revision_id,
                              record=current.database.save_tool_execution)
        answer = answer_question(
            body.text, host, context,
            latest_artifact=lambda kind: current._latest_artifact(project.id, kind),
            constraint_summary=lambda: current.constraint_summary(project.id),
            design={"sizing": current.database.get_sizing(project.id),
                    "requirements": current.database.get_requirements(project.id),
                    "performance": current._current_performance(project.id)},
        )
        result["answer"] = answer.model_dump(mode="json")
        return result

    @app.post("/api/projects/{project_id}/agent/plan/approve")
    def approve_plan(project_id: str, body: PlanApprove, request: Request) -> dict[str, Any]:
        """Approve a proposed plan and start the design run it describes."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        ledger = current.load_ledger(project_id)
        if ledger is None or ledger.id != body.ledger_id:
            raise HTTPException(status_code=409, detail="no matching proposed plan")
        if current.database.get_requirements(project_id) is None:
            raise HTTPException(status_code=409, detail="apply requirements before starting the plan")
        ledger = current.approve_ledger(ledger)
        task = current.runner.submit(
            project_id=project_id, task_type=TaskType.requirement_analysis,
            revision_id=project.current_revision_id,
        )
        return {"ledger": ledger.model_dump(mode="json"), "task": task.model_dump(mode="json")}

    @app.get("/api/projects/{project_id}/agent/progress")
    def agent_progress(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        return current.progress_ledger(project_id).model_dump(mode="json")

    @app.post("/api/projects/{project_id}/agent/diagnose")
    def agent_diagnose(project_id: str, body: DiagnoseRequest, request: Request) -> dict[str, Any]:
        """Explain failed constraints and list candidate repairs (read-only)."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        llm = current.llm if (body.use_llm and current.llm.config.configured) else None
        current.set_model_project(project_id)
        diagnosis = diagnose_constraints(
            current.database.get_sizing(project_id),
            current._latest_artifact(project_id, "performance"),
            current.constraint_summary(project_id),
            llm,
        )
        return diagnosis.model_dump(mode="json")

    @app.get("/api/projects/{project_id}/agent/memory")
    def agent_memory(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        return current.project_memory(project_id).model_dump(mode="json")

    @app.get("/api/projects/{project_id}/agent/plan")
    def get_plan(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        ledger = current.load_ledger(project_id)
        if ledger is None:
            raise HTTPException(status_code=404, detail="no plan for this project")
        return ledger.model_dump(mode="json")

    @app.post("/api/projects/{project_id}/script")
    def run_script(project_id: str, body: ScriptRequest, request: Request) -> dict[str, Any]:
        """Script Lab: read-only runs immediately; writes need explicit approval."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        effects = classify_script(body.code)
        if effects.kind == "write" and not body.approved:
            raise HTTPException(status_code=409, detail={
                "message": "script modifies the model or files",
                "effects": effects.model_dump(mode="json"),
                "next": "resend with approved=true",
            })
        host = current.hosts.host
        if host is None:
            raise HTTPException(status_code=409, detail="no WebVSP host connected")
        context = ToolContext(project_id=project.id, revision_id=project.current_revision_id,
                              record=current.database.save_tool_execution)
        execution = call_tool("run_python", host, {"code": body.code}, context)
        return {"effects": effects.model_dump(mode="json"), "result": execution.outputs,
                "execution_id": execution.execution_id}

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

    @app.post("/api/projects/{project_id}/agent/report")
    def generate_report(project_id: str, body: ReportRequest, request: Request) -> dict[str, Any]:
        """Build the HTML report from artifacts; the model may write only the summary."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        data = collect_report(
            project.model_dump(mode="json"),
            current.database.get_requirements(project_id),
            current._latest_artifact(project_id, "concept_comparison"),
            current.database.get_sizing(project_id),
            current._latest_geometry(project_id),
            current._latest_sweep(project_id),
            current._latest_artifact(project_id, "performance"),
            current.constraint_summary(project_id),
            [revision.model_dump(mode="json") for revision in current.database.list_revisions(project_id)],
            current.database.list_tool_executions(project_id, limit=200),
        )
        if body.use_llm and current.llm.config.configured:
            current.set_model_project(project_id)
            summary = llm_summary(current.llm, data)
            if summary:
                data.summary = summary
                data.summary_source = "rules+llm"
        html = render_html(data)
        artifact = current.artifacts.create(
            artifact_id=new_id(), project_id=project_id,
            revision_id=project.current_revision_id, artifact_type="report_html",
            data=html.encode("utf-8"), metadata={"summary_source": data.summary_source},
        )
        current.database.save_artifact(artifact)
        pdf_bytes = render_pdf(data) if body.pdf else None
        pdf_artifact = None
        if pdf_bytes:
            pdf_artifact = current.artifacts.create(
                artifact_id=new_id(), project_id=project_id,
                revision_id=project.current_revision_id, artifact_type="report_pdf",
                data=pdf_bytes, metadata={"summary_source": data.summary_source},
            )
            current.database.save_artifact(pdf_artifact)
        current.database.add_event(project_id, project.stage.value, "report", "已生成设计报告")
        return {"artifact_id": artifact.id, "summary_source": data.summary_source,
                "summary": data.summary, "size_bytes": artifact.size_bytes,
                "pdf_artifact_id": pdf_artifact.id if pdf_artifact else None}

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

    @app.post("/api/projects/{project_id}/agent/design-package")
    def design_package(project_id: str, request: Request) -> dict[str, Any]:
        """Zip the report and every artifact a reader needs to audit the design."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        data = collect_report(
            project.model_dump(mode="json"),
            current.database.get_requirements(project_id),
            current._latest_artifact(project_id, "concept_comparison"),
            current.database.get_sizing(project_id),
            current._latest_geometry(project_id),
            current._latest_sweep(project_id),
            current._latest_artifact(project_id, "performance"),
            current.constraint_summary(project_id),
            [revision.model_dump(mode="json") for revision in current.database.list_revisions(project_id)],
            current.database.list_tool_executions(project_id, limit=200),
        )
        bundle = []
        for artifact in current.database.list_artifacts(project_id):
            extension = {"geometry_vsp3": "vsp3", "report_html": "html", "report_pdf": "pdf",
                         "performance": "json", "aero_result": "json",
                         "concept_comparison": "json"}.get(artifact.type, "json")
            bundle.append({
                "id": artifact.id, "type": artifact.type,
                "name": f"{artifact.type}-{artifact.id}.{extension}",
                "sha256": artifact.content_hash,
                "bytes": current.artifacts.read_bytes(artifact.content_hash),
            })
        revision = (current.database.get_revision(project.current_revision_id).model_dump(mode="json")
                    if project.current_revision_id else None)
        payload = build_package(data, bundle, revision, runtime={"openvsp": "WebVSP WASM 3.55.0"})
        artifact = current.artifacts.create(
            artifact_id=new_id(), project_id=project_id, revision_id=project.current_revision_id,
            artifact_type="design_package", data=payload,
            metadata={"files": len(bundle) + 4},
        )
        current.database.save_artifact(artifact)
        current.database.add_event(project_id, project.stage.value, "report", "已导出设计包")
        return {"artifact_id": artifact.id, "size_bytes": artifact.size_bytes,
                "files": len(bundle) + 4}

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


app = create_app()
