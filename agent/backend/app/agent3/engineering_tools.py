"""Project-scoped model reads, isolated analysis and evidence tools for Agent 3.

The caller binds browser calls to the runtime initiating the turn. Scoped model
reads detect model replacement. Isolated solver jobs use a copy captured before
execution, and historical jobs retain their original evidence classification.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from app.agent3.isolated_jobs import PROVENANCE, MAX_LOG10_RESIDUAL, compatible_sweep
from app.agent3.pitch_metrics import pitch_slope
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry
from app.compute.host import Cancelled, HostError
from app.domain.schemas import TERMINAL_TASK_STATUSES, Artifact, Task, TaskStatus, TaskType


Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Number = Annotated[float, Field(allow_inf_nan=False)]
GeometryField = Literal["dimensions", "sections", "parameters", "constraints"]
RunField = Literal["inputs", "metrics", "artifacts", "cases"]
_ROUTE_ERRORS = {
    "STALE_MODEL": "Call model_inspect again and rediscover the geometry IDs.",
    "STALE_BASE": "Read the current model again and resubmit against the new snapshot.",
    "AVAILABLE_INPUT_REQUIRED": "Make sure the browser model has geometry before submitting analysis.",
    "GEOMETRY_NOT_FOUND": "Call model_inspect again and select an existing geometry ID.",
    "CROSS_SECTION_NOT_FOUND": "Read sections from the selected geometry again.",
    "SESSION_CLOSED": "Reconnect the project's browser and read the model again.",
    "HOST_OFFLINE": "Reconnect the project's browser and read the model again.",
    "INVALID_ARGUMENT": "Check the requested geometry and section IDs.",
    "UNSUPPORTED_OPERATION": "Choose a browser-supported read.",
    "ENGINE_ERROR": "Read the model again or inspect it directly in the browser.",
}
_PAGE_SIZE = 20
_MAX_TEXT_BYTES = 2 * 1024 * 1024


class AnalysisCapture(BaseModel):
    """An identity for the full frozen model/settings and the executing WASM build."""

    snapshot_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    solver_build: str = Field(pattern=r"^[a-f0-9]{64}$")


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class GeometryFilter(Strict):
    geometry_id: Identifier | None = None
    name: Identifier | None = Field(default=None, description="Case-insensitive exact name; returns all matches.")
    type: Identifier | None = None
    selected_only: bool = False


class ModelOpen(Strict):
    path: Identifier = Field(description="Workspace-relative .vsp3 path, e.g. 'rect.vsp3'. Never guess one.")


class ModelInspect(Strict):
    geometry_filter: GeometryFilter | None = None
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=50, ge=1, le=100)


class GeometryInspect(Strict):
    model_ref: Identifier
    geometry_id: Identifier
    include: list[GeometryField] = Field(min_length=1, max_length=4)
    section_id: Identifier | None = None
    parameter_names: list[Identifier] | None = Field(default=None, min_length=1, max_length=32)


class AlphaSweep(Strict):
    alpha_start_deg: Annotated[Number, Field(ge=-180, le=180)]
    alpha_end_deg: Annotated[Number, Field(ge=-180, le=180)]
    alpha_points: int = Field(ge=1, le=41)

    @model_validator(mode="after")
    def validate_grid(self):
        if self.alpha_points == 1 and self.alpha_start_deg == self.alpha_end_deg:
            return self
        if self.alpha_points > 1 and self.alpha_start_deg < self.alpha_end_deg:
            return self
        raise ValueError("Use equal endpoints for one point or increasing endpoints for multiple points.")


class AnalysisSubmit(Strict):
    model_ref: Identifier
    kind: Literal["alpha_sweep"]
    conditions: AlphaSweep


class RunRef(Strict):
    run_id: Identifier


class RunList(Strict):
    limit: int = Field(default=5, ge=1, le=20)
    model_ref: Identifier | None = Field(default=None, description="Match the current model's exact snapshot digest before reusing results.")
    required_metric: Literal["pitch_slope"] | None = Field(default=None, description="Only return completed runs with usable samples for this metric.")

    @model_validator(mode="after")
    def metric_requires_current_model(self):
        if self.required_metric is not None and self.model_ref is None:
            raise ValueError("Pass the current model_ref when looking for reusable metric results.")
        return self


class RunGet(RunRef):
    include: list[RunField] | None = Field(default=None, min_length=1, max_length=4)
    cursor: Identifier | None = None
    wait_seconds: int = Field(default=0, ge=0, le=20, description="Wait briefly for a running job before returning its current state.")


class GeometrySubject(Strict):
    kind: Literal["geometry"]
    model_ref: Identifier
    geometry_id: Identifier
    section_id: Identifier | None = None


class RunSubject(RunRef):
    kind: Literal["analysis_run"]


class ParameterCheck(Strict):
    kind: Literal["parameter_value"]
    parameter_ref: Identifier
    expected: Number
    tolerance: Annotated[Number, Field(ge=0)] = 0
    unit: Identifier | None = Field(default=None, description="Use 'native' only for deliberate native-value comparison; physical units are not inferred.")


class RecordCheck(Strict):
    kind: Literal["results_present", "frozen_inputs", "best_ld"]


class CountCheck(Strict):
    kind: Literal["minimum_recorded_converged_cases"]
    minimum: int = Field(ge=1, le=41)


class EvidenceVerify(Strict):
    subject: Annotated[GeometrySubject | RunSubject, Field(discriminator="kind")]
    checks: list[ParameterCheck | RecordCheck | CountCheck] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def validate_scope(self):
        if any(isinstance(check, ParameterCheck) != isinstance(self.subject, GeometrySubject) for check in self.checks):
            raise ValueError("Choose parameter_value checks for geometry or recorded analysis checks for an analysis_run.")
        return self


class ReportBuild(Strict):
    evidence_refs: list[Identifier] = Field(min_length=1, max_length=12)
    format: Literal["html"]


class ArtifactRange(Strict):
    start: int = Field(default=0, ge=0, le=_MAX_TEXT_BYTES)
    length: int = Field(default=2000, ge=1, le=8000)


class ArtifactGet(Strict):
    artifact_ref: Identifier
    range: ArtifactRange | None = None


class BrowserIdentity(Strict):
    sessionId: Identifier
    modelEpoch: Identifier


class BrowserContext(Strict):
    sessionId: Identifier
    engineRevision: int = Field(ge=0)
    engineVersion: str


class BrowserGeometry(Strict):
    id: Identifier
    name: str
    type: Identifier
    parentId: Identifier | None
    childIds: list[Identifier]
    shown: bool


class BrowserModel(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    fileName: str
    geometries: list[BrowserGeometry]
    selectedGeometryIds: list[Identifier]


class BrowserParameter(Strict):
    id: Identifier
    value: Number | None
    type: int
    name: str
    group: str
    container: Identifier
    lowerLimit: Number | None
    upperLimit: Number | None
    active: bool


class BrowserSection(Strict):
    id: Identifier
    shape: int | None = None
    index: int | None = Field(default=None, ge=0)
    kind: Literal["rootAirfoilStation", "wingSection"] | None = None


class BrowserSurface(Strict):
    id: Identifier
    xsecs: list[Identifier | BrowserSection]


class BrowserDimension(Strict):
    name: Identifier
    value: Number | None
    parameter_ref: Identifier | None = None
    section_id: Identifier | None = None


class BrowserGeometryRead(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    geometry: BrowserGeometry
    parameters: list[BrowserParameter] | None = None
    # Cheap id sample for a follow-up call that names the parameters it wants.
    parameter_id_sample: list[Identifier] | None = None
    sections: list[BrowserSurface] | None = None
    dimensions: list[BrowserDimension] | None = None
    missing: list[str] = Field(default_factory=list)


class ScopeError(Exception):
    def __init__(self, code: str, message: str, next_action: str,
                 *, retryable: bool = False, effect: str = "no_change", **details: Any):
        super().__init__(message)
        self.code, self.next_action = code, next_action
        self.retryable, self.effect, self.details = retryable, effect, details


def _result(summary: str, data: dict[str, Any], effect: str = "no_change") -> ToolResult:
    return ToolResult(call_id="", ok=True, summary=summary,
                      data={"status": "ok", "effect_state": effect, **data})


def _failure(error: ScopeError) -> ToolResult:
    return ToolResult(call_id="", ok=False, error=f"{error.code}: {error}", data={
        "status": "error", "effect_state": error.effect,
        "error": {"code": error.code, "retryable": error.retryable, "next_action": error.next_action},
        **error.details,
    })


def _bind_model(project_id: str, identity: BrowserIdentity) -> str:
    key = json.dumps([project_id, identity.sessionId, identity.modelEpoch], ensure_ascii=False)
    return "model_" + hashlib.sha256(key.encode("utf-8")).hexdigest()


def _descriptor(artifact: Artifact) -> dict[str, Any]:
    return {"artifact_ref": artifact.id, "type": artifact.type, "sha256": artifact.content_hash,
            "size_bytes": artifact.size_bytes}


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


MAX_LOG10_RESIDUAL_NOTE = ("Residuals are a solver-quality signal, not a gate on reporting: "
                           "always publish the numbers with their residual.")


def _sweep_consistency(cases: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Is the sweep physically believable, regardless of the residual screen?

    Smooth monotonic lift, positive drag and a lift sign that follows alpha are evidence
    the case solved something real. Anything else is not a "sampled" result to caveat —
    it is unusable, and saying so is more useful than a residual number.
    """
    problems: list[str] = []
    points = [(case.get("alpha"), case.get("cl"), case.get("cd")) for case in cases]
    points = [(alpha, cl, cd) for alpha, cl, cd in points if alpha is not None and cl is not None]
    if len(points) < 3:
        return False, ["fewer than three usable points, so no trend can be checked"]
    if any(cd is None for _, _, cd in points):
        problems.append("drag is missing on some points")
    elif any(cd <= 0 for _, _, cd in points):
        problems.append("drag coefficient is zero or negative, which is not physical")
    ordered = sorted(points)
    slopes = [b[1] - a[1] for a, b in zip(ordered, ordered[1:])]
    if any(slope <= 0 for slope in slopes):
        problems.append("lift does not rise with angle of attack at every step")
    lift_range = max(cl for _, cl, _ in points) - min(cl for _, cl, _ in points)
    if lift_range <= 1e-6:
        problems.append("lift coefficient never changes, so the sweep carries no signal")
    if not problems:
        zero = min(points, key=lambda item: abs(item[0]))
        if abs(zero[1]) > 0.5:
            problems.append(f"lift at alpha≈0 is {zero[1]:.2f}, which is not a plausible zero-lift offset")
    return (not problems), problems


def _case(source: Any) -> dict[str, Any]:
    item = source if isinstance(source, dict) else {}
    fields = {name: _finite(item.get(name)) for name in ("alpha", "mach", "cl", "cd", "cmy", "ld", "residual")}
    return {**fields, "recorded_converged": item.get("converged") if type(item.get("converged")) is bool else None}


def register_engineering_tools(registry: Registry, runtime: Any, project_id: str,
                               browser_call: Callable[[str, dict[str, Any]], Any]) -> None:
    state = runtime.state

    def call_browser(api: str, args: dict[str, Any], shape: type[BaseModel]) -> Any:
        def reject(code: str) -> None:
            raise ScopeError(code, "The scoped browser read failed.", _ROUTE_ERRORS[code],
                             retryable=code == "HOST_OFFLINE")

        try:
            value = browser_call(api, args)
        except Cancelled:
            raise
        except Exception as error:
            prefix = str(error).partition(":")[0]
            code = getattr(error, "code", None) or prefix
            if isinstance(code, str) and code in _ROUTE_ERRORS:
                reject(code)
            if isinstance(error, HostError):
                reject("HOST_OFFLINE")
            reject("ENGINE_ERROR")
        if isinstance(value, dict) and value.get("ok") is False:
            code = value.get("code")
            reject(code if isinstance(code, str) and code in _ROUTE_ERRORS else "ENGINE_ERROR")
        try:
            return shape.model_validate(value)
        except ValidationError as error:
            raise ScopeError("INVALID_HOST_RESPONSE", "The browser returned an invalid engineering read.",
                             "Check the connected browser's engineering adapter version.") from error

    def current_model(model_ref: str | None = None) -> tuple[BrowserModel, str]:
        model: BrowserModel = call_browser("engineering_model_inspect", {}, BrowserModel)
        ref = _bind_model(project_id, model.identity)
        ids = {geometry.id for geometry in model.geometries}
        if (model.context.sessionId != model.identity.sessionId or len(ids) != len(model.geometries)
                or not set(model.selectedGeometryIds) <= ids):
            raise ScopeError("INVALID_HOST_RESPONSE", "The browser returned inconsistent model identity or geometry IDs.",
                             "Read the current browser model again.")
        if model_ref is not None and model_ref != ref:
            raise ScopeError("STALE_MODEL", "The reference is not for this project's current browser model.",
                             _ROUTE_ERRORS["STALE_MODEL"])
        return model, ref

    def open_model(args: ModelOpen) -> ToolResult:
        if not str(args.path).lower().endswith(".vsp3"):
            raise ScopeError("INVALID_ARGUMENT", "Only .vsp3 files can be opened.",
                             "Pass a .vsp3 path from workspace_list.")
        reply = browser_call("engineering_model_open", {"path": args.path})
        if isinstance(reply, dict) and reply.get("ok") is False:
            code = reply.get("code")
            raise ScopeError(code if isinstance(code, str) else "OPEN_FAILED",
                             str(reply.get("message") or "The model could not be opened.")[:400],
                             "List the workspace and retry with an existing .vsp3 path.")
        model, ref = current_model()
        return _result(f"Opened {args.path}", {"model_ref": ref, "file_name": model.fileName,
                       "geometry_count": len(model.geometries),
                       "next": "Call model_inspect if you need the geometry list or selection."})

    def inspect_model(args: ModelInspect) -> ToolResult:
        snapshot, ref = current_model()
        filt = args.geometry_filter or GeometryFilter()
        selected = set(snapshot.selectedGeometryIds)
        geoms = [item for item in snapshot.geometries if
                 (filt.geometry_id is None or item.id == filt.geometry_id) and
                 (filt.name is None or item.name.casefold() == filt.name.casefold()) and
                 (filt.type is None or item.type.casefold() == filt.type.casefold()) and
                 (not filt.selected_only or item.id in selected)]
        end = args.offset + args.limit
        return _result(f"{len(geoms)} matching geometries", {
            "model_ref": ref, "file_name": snapshot.fileName, "engine_context": snapshot.context.model_dump(),
            "model_ref_scope": "current browser model instance; not a revision or frozen snapshot",
            "geometries": [{"id": item.id, "name": item.name, "type": item.type, "parent_id": item.parentId,
                            "child_ids": item.childIds[:100], "child_count": len(item.childIds),
                            "shown": item.shown, "selected": item.id in selected} for item in geoms[args.offset:end]],
            "selected_geometry_ids": snapshot.selectedGeometryIds[:100], "selected_count": len(selected),
            "geometry_count": len(snapshot.geometries), "matching_count": len(geoms),
            "next_offset": end if end < len(geoms) else None,
        })

    def read_geometry(args: GeometryInspect, parameter_refs: list[str] | None = None) -> BrowserGeometryRead:
        model, _ = current_model(args.model_ref)
        if not any(geom.id == args.geometry_id for geom in model.geometries):
            # The tab's model may have been replaced or cleared since the last read.
            # Report what actually exists now so one call can re-orient.
            raise ScopeError(
                "GEOMETRY_NOT_FOUND",
                f"Geometry {args.geometry_id} is not in the current model ({len(model.geometries)} geometries now).",
                "Call model_inspect again: the browser model changed since it was read.",
                current_geometry_count=len(model.geometries),
                current_geometries=[{"id": item.id, "name": item.name, "type": item.type}
                                    for item in model.geometries[:20]])
        payload = args.model_dump(exclude={"model_ref"}, exclude_none=True)
        payload["identity"] = model.identity.model_dump()
        if parameter_refs is not None:
            payload["parameter_refs"] = parameter_refs
        read: BrowserGeometryRead = call_browser("engineering_geometry_inspect", payload, BrowserGeometryRead)
        if read.identity != model.identity or read.context.sessionId != model.identity.sessionId:
            raise ScopeError("STALE_MODEL", "The model identity changed during geometry readback.",
                             _ROUTE_ERRORS["STALE_MODEL"])
        ids = {p.id for p in read.parameters or []}
        if read.geometry.id != args.geometry_id or len(ids) != len(read.parameters or []):
            raise ScopeError("INVALID_HOST_RESPONSE", "Geometry or parameter IDs did not match the request.",
                             "Read the target's current geometry and section IDs again.")
        # The native guarded parameter list/get checks scope membership, including
        # nested containers; the direct container ID is not necessarily the scope owner.
        return read

    def inspect_geometry(args: GeometryInspect) -> ToolResult:
        read = read_geometry(args)
        missing = list(read.missing[:32])
        data: dict[str, Any] = {
            "model_ref": args.model_ref, "geometry": read.geometry.model_dump(), "section_id": args.section_id,
            "engine_context": read.context.model_dump(), "consistency": "identity-guarded, not a revisioned snapshot",
            "unit": None, "unit_source": "unknown; values are native OpenVSP values, not established physical units",
        }
        for name in ("parameters", "dimensions", "sections"):
            if name not in args.include:
                continue
            items = getattr(read, name)
            if items is None:
                missing.append(name)
                continue
            entry = [item.model_dump(exclude_none=False) for item in items[:64]]
            if name == "parameters":
                entry = [{**item, "parameter_ref": item["id"]} for item in entry]
            if name == "sections":
                entry = [{**item, "section_count": len(item["xsecs"]), "xsecs": item["xsecs"][:64]} for item in entry]
            data[name] = entry
            data[f"{name}_count"] = len(items)
        if "constraints" in args.include:
            data["constraints"] = None
            missing.append("driver constraints unavailable; active flags and numeric limits are not driver constraints")
        data["missing"] = list(dict.fromkeys(missing))
        return _result(f"Read geometry {read.geometry.name}", data)

    def submit(args: AnalysisSubmit) -> ToolResult:
        model, _ = current_model(args.model_ref)
        conditions = args.conditions.model_dump()
        session = getattr(runtime, "_browser_session", None)
        agent_run = getattr(runtime, "_browser_run", None)
        if not session or not agent_run or session != model.identity.sessionId:
            raise ScopeError("AVAILABLE_INPUT_REQUIRED", "No browser is bound to this analysis request.",
                             "Send the request from the WebVSP tab with the model open.", model_ref=args.model_ref,
                             requested_conditions=conditions)
        identity = model.identity.model_dump()
        frozen: AnalysisCapture = call_browser("engineering_analysis_snapshot", {"identity": identity}, AnalysisCapture)
        inputs = {"model_ref": args.model_ref, "model_name": model.fileName, "conditions": conditions, **frozen.model_dump()}
        if existing := compatible_sweep(state, project_id, inputs):
            return _result("Reused a sweep for the same frozen model, conditions and solver build", {
                "run_id": existing.id, "run_status": existing.status.value, "inputs": existing.payload["inputs"],
                "reused": True, "hint": "Read this run with analysis_get_run.",
            })
        capture = browser_call("engineering_analysis_start", {"identity": identity, "conditions": conditions, **frozen.model_dump()})
        if isinstance(capture, dict) and capture.get("ok") is False:
            code = capture.get("code")
            raise ScopeError(code if isinstance(code, str) else "AVAILABLE_INPUT_REQUIRED",
                             str(capture.get("message") or "The browser could not start an isolated analysis.")[:500],
                             "Check the current model and analysis settings in WebVSP.")
        import re

        job_ref = capture.get("job_ref") if isinstance(capture, dict) else None
        valid_ref = isinstance(job_ref, str) and re.fullmatch(r"[0-9a-f-]{36}", job_ref)
        if not valid_ref or capture.get("status") != "running" or any(capture.get(key) != value for key, value in frozen.model_dump().items()):
            if valid_ref:
                browser_call("engineering_analysis_cancel", {"job_ref": job_ref})
            raise ScopeError("INVALID_HOST_RESPONSE", "No matching isolated solver receipt was returned.",
                             "Check the originating browser before resubmitting.", effect="unknown")
        try:
            task = state.runner.submit(project_id=project_id, task_type=TaskType.isolated_vspaero,
                                       payload={"mode": "sweep", "job_ref": capture["job_ref"], "inputs": inputs,
                                                "browser_session_id": session, "agent_run_id": agent_run})
        except Exception:
            browser_call("engineering_analysis_cancel", {"job_ref": capture["job_ref"]})
            raise
        return _result("Snapshot captured and isolated sweep started", {
            "run_id": task.id, "run_status": task.status.value, "inputs": inputs,
            "hint": "Read this run with analysis_get_run when it completes.",
        }, effect="queued")

    def sweep_task(run_id: str) -> Task:
        task = state.database.get_task(run_id)
        if (task is None or task.project_id != project_id or task.task_type not in (TaskType.vspaero, TaskType.isolated_vspaero)
                or task.payload.get("mode") != "sweep"):
            raise ScopeError("RUN_NOT_FOUND", "No analysis sweep with that ID is available in this project.",
                             "Use the ID of an existing VSPAERO sweep in this project.")
        return task

    def read_bytes(artifact: Artifact) -> bytes:
        if artifact.size_bytes > _MAX_TEXT_BYTES:
            raise ScopeError("ARTIFACT_TOO_LARGE", "The artifact exceeds the bounded text preview size.",
                             "Use the project's artifact interface for large files.")
        try:
            data = state.artifacts.read_bytes(artifact.content_hash)
        except OSError as error:
            raise ScopeError("ARTIFACT_UNAVAILABLE", "The project's artifact bytes are unavailable.",
                             "Check the artifact store or choose a different evidence reference.") from error
        if len(data) != artifact.size_bytes or hashlib.sha256(data).hexdigest() != artifact.content_hash:
            raise ScopeError("ARTIFACT_UNAVAILABLE", "The artifact failed its content integrity check.",
                             "Check the artifact store or choose a different evidence reference.")
        return data

    def evidence_payload(artifact: Artifact) -> dict[str, Any]:
        try:
            payload = json.loads(read_bytes(artifact))
        except (ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict) or payload.get("mode") != "sweep" or not isinstance(payload.get("cases"), list):
            raise ScopeError("INVALID_EVIDENCE", "The artifact does not contain a usable sweep record.",
                             "Choose a valid sweep result artifact from this project.")
        return payload

    def exact_result(task: Task) -> tuple[Artifact | None, dict[str, Any] | None]:
        # A stored artifact alone does not show successful completion. While a
        # run is in progress/failed/cancelled it may have written partial data.
        if task.status != TaskStatus.succeeded:
            return None, None
        matches = [a for a in state.database.list_artifacts(project_id)
                   if (a.project_id == project_id and a.type == "aero_result" and a.metadata.get("mode") == "sweep"
                       and a.metadata.get("task_id") == task.id)]
        if len(matches) > 1:
            # When an authoritative success receipt exists, choose exactly its output.
            recorded_ids = {event.payload.get("artifact_id") for event in state.database.list_task_events(task.id)
                            if event.event_type == "succeeded" and isinstance(event.payload.get("artifact_id"), str)}
            matches = [item for item in matches if item.id in recorded_ids]
            if len(matches) != 1:
                raise ScopeError("AMBIGUOUS_EVIDENCE", "Multiple artifacts claim this run without one authoritative result.",
                                 "Inspect this run's receipts before using its results.")
        if not matches:
            return None, None
        artifact = matches[0]
        return artifact, evidence_payload(artifact)

    def legacy_inputs(task: Task) -> dict[str, Any]:
        requested = {k: v for k in ("alpha_start", "alpha_end", "alpha_npts", "mach", "mach_npts", "wake_iter", "residual_threshold")
                     if (v := _finite(task.payload.get(k))) is not None}
        return {"requested_legacy_payload": requested, "frozen_model": None, "actual_conditions": None,
                "provenance": "unverified_legacy_live_runner"}

    def isolated_record(task: Task, record: dict[str, Any] | None) -> bool:
        return (task.task_type == TaskType.isolated_vspaero and record is not None
                and record.get("provenance") == PROVENANCE and record.get("inputs") == task.payload.get("inputs"))

    def run_inputs(task: Task, record: dict[str, Any] | None) -> dict[str, Any]:
        if task.task_type != TaskType.isolated_vspaero:
            return legacy_inputs(task)
        return {**task.payload.get("inputs", {}), "provenance": PROVENANCE,
                "actual_solver_inputs": record.get("sweep_inputs") if isolated_record(task, record) else None}

    def best_case(cases: list[dict[str, Any]]) -> dict[str, Any] | None:
        eligible = [case for case in cases if case["recorded_converged"] is True and case["ld"] is not None]
        return max(eligible, key=lambda case: case["ld"]) if eligible else None

    def list_runs(args: RunList) -> ToolResult:
        """Recent sweeps in this project, so a coefficient question can reuse one."""
        tasks = [task for task in state.database.list_tasks(project_id)
                 if task.task_type in (TaskType.vspaero, TaskType.isolated_vspaero)
                 and task.payload.get("mode") == "sweep"]
        tasks.sort(key=lambda task: task.created_at, reverse=True)
        if args.model_ref is not None and tasks:
            model, _ = current_model(args.model_ref)
            capture = call_browser("engineering_analysis_snapshot", {"identity": model.identity.model_dump()}, AnalysisCapture)
            tasks = [task for task in tasks if task.task_type == TaskType.isolated_vspaero
                     and all((task.payload.get("inputs") or {}).get(key) == value
                             for key, value in capture.model_dump().items())]
        rows = []
        for task in tasks:
            try:
                _, record = exact_result(task) if task.status == TaskStatus.succeeded else (None, None)
            except ScopeError:
                record = None
            pitch = pitch_slope(record, snapshot_bound=isolated_record(task, record)) if record else None
            if args.required_metric == "pitch_slope" and (not pitch or pitch["status"] != "available"):
                continue
            rows.append({"run_id": task.id, "status": task.status.value,
                         "angles": (record or {}).get("inputs", {}).get("conditions") or task.payload.get("alpha_npts"),
                         "provenance": (record or {}).get("provenance"),
                         "has_cases": bool((record or {}).get("cases")),
                         "pitch_slope_available": bool(pitch and pitch["status"] == "available")})
            if len(rows) >= args.limit:
                break
        return _result(f"{len(rows)} matching sweep runs", {"runs": rows,
                       "next_action": "read_matching_run" if rows else "submit_new_sweep"})

    def get_run(args: RunGet) -> ToolResult:
        task = sweep_task(args.run_id)
        deadline = time.monotonic() + args.wait_seconds
        cancel = getattr(runtime, "current_cancel", lambda: None)()
        while task.status in (TaskStatus.queued, TaskStatus.running) and time.monotonic() < deadline:
            delay = min(0.4, max(0, deadline - time.monotonic()))
            if cancel is None:
                time.sleep(delay)
            elif cancel.wait(delay):
                break
            task = sweep_task(args.run_id)
        include = set(args.include or ("inputs", "metrics", "cases"))
        artifact, record = exact_result(task) if include or args.cursor else (None, None)
        cases = [_case(item) for item in record["cases"]] if record is not None else []
        data: dict[str, Any] = {"run_id": task.id, "run_status": task.status.value, "progress": task.progress,
                                "stage": task.current_node, "terminal": task.status in TERMINAL_TASK_STATUSES,
                                "cancellation_requested": task.cancellation_requested,
                                "failure": {"message":str((getattr(task, "error", None) or {}).get("message", "Analysis failed"))[:500]} if task.status == TaskStatus.failed else None,
                                "source": PROVENANCE if isolated_record(task, record) else "legacy_task" if task.task_type == TaskType.vspaero else "isolated_browser_job"}
        if "inputs" in include:
            data["inputs"] = run_inputs(task, record)
        if "metrics" in include:
            reference = (record or {}).get("reference")
            data["metrics"] = ({"recorded_case_count": len(cases),
                                "pitch_slope": pitch_slope(record, snapshot_bound=isolated_record(task, record)),
                                "recorded_converged_count": sum(c["recorded_converged"] is True for c in cases),
                                "unknown_convergence_count": sum(c["recorded_converged"] is None for c in cases),
                                "verified_best_ld": best_case(cases) if isolated_record(task, record) else None,
                                "recorded_reference": {k: _finite(reference.get(k)) for k in ("sref", "bref", "cref", "xcg", "ycg", "zcg", "solver_area")
                                                       if k in reference} if isinstance(reference, dict) else None,
                                "reference_is_verified_effective_config": isolated_record(task, record),
                                "recorded_fields": {"alpha": "Alpha (deg reported by VSPAERO)", "cl": "CLtot", "cd": "CDtot", "cmy": "CMytot about the recorded reference center", "ld": "L/D"},
                                "convergence_basis": f"Final log10(max residual) ≤ {MAX_LOG10_RESIDUAL:g}." if isolated_record(task, record) else "Legacy runner flags (log10 residual threshold or plateau/stable CL heuristic); not a strict threshold guarantee."}
                               if artifact else None)
        # A sweep on its own does not advance a design: name the comparison the caller
        # should make next, so an optimisation round cannot stall after the solve.
        candidate_ref = (task.payload.get("inputs") or {}).get("candidate_ref")
        # After three measured versions the evidence is enough to conclude: say so, so a
        # demo cannot spend its whole budget in another round.
        try:
            measured = {item.metadata.get("label") or item.id[:8] for item in state.database.list_artifacts(project_id)
                        if item.type == "design_candidate_vsp3"}
        except Exception:  # noqa: BLE001 - optional hint
            measured = set()
        if len(measured) >= 3 and task.status == TaskStatus.succeeded:
            data["wrap_up_hint"] = ("Three or more candidates now exist. Save each measured version "
                                    "(workspace_save_candidate) and write NOTES.md before starting another round; "
                                    "the comparison you have is enough to pick the best one.")
        if candidate_ref and task.status == TaskStatus.succeeded:
            try:
                artifacts = {item.id: item for item in state.database.list_artifacts(project_id)
                             if item.project_id == project_id}
            except Exception:  # noqa: BLE001 - the hint is optional
                artifacts = {}
            current = artifacts.get(str(candidate_ref))
            previous = (current.metadata or {}).get("derived_from") if current else None
            if not previous:
                # Rounds that build a fresh candidate leave no lineage, so fall back to the
                # most recent other candidate: it is still the version to compare against.
                others = [item for item in artifacts.values()
                          if item.type == "design_candidate_vsp3" and item.id != str(candidate_ref)]
                others.sort(key=lambda item: item.created_at, reverse=True)
                previous = others[0].id if others else None
            if previous:
                data["next_step"] = {
                    "compare_with": previous,
                    "call": f"design_candidate_compare(candidate_a='{previous}', candidate_b='{candidate_ref}')",
                    "why": "This candidate is a version of the one named here; comparing them gives the round's "
                           "delta (CL, CD, L/D, CM at the same alpha) instead of two separate readbacks.",
                }
            data["save_hint"] = (f"workspace_save_candidate(candidate_ref='{candidate_ref}', "
                                 "path='<project>/v<n>.vsp3') keeps the version you just measured.")
        if "artifacts" in include:
            data["artifacts"] = [_descriptor(artifact)] if artifact else []
        if args.cursor is not None and ("cases" not in include or artifact is None):
            raise ScopeError("INVALID_CURSOR", "That cursor does not belong to the requested run/cases view.",
                             "Read the run with include=['cases'] and use its next_cursor.")
        if include and (record is not None or task.status.value == "succeeded"):
            verified = isolated_record(task, record)
            all_converged = bool(cases) and all(case["recorded_converged"] is True for case in cases)
            # A residual threshold is a proxy, not the goal: a coarse VLM sweep can sit near
            # 1e-1..1e-2 and still be smooth and physical. Grade the data, then say what it
            # supports, instead of refusing to report anything that missed one threshold.
            coherent, problems = _sweep_consistency(cases)
            if verified and all_converged:
                grade = "verified"
                note = "Snapshot-bound and every case met the residual screen; usable for design conclusions."
            elif verified and coherent:
                grade = "consistent"
                note = ("Snapshot-bound; residuals sit above the strict screen but the sweep is monotonic and physical "
                        "(positive drag, lift rising with alpha). Usable for trends, comparisons and first-pass sizing; "
                        "quote the residual alongside every number.")
            elif verified:
                grade = "unusable"
                note = "Snapshot-bound but the sweep is not physically consistent: " + "; ".join(problems)
            else:
                grade = "unverified"
                note = "Legacy record: provenance and effective solver inputs are not verified; report as historical."
            data["quality"] = {
                "grade": grade,
                "snapshot_bound": verified,
                "all_cases_converged": all_converged if cases else None,
                "residual_screen_passed": all_converged if cases else None,
                "physically_consistent": coherent if cases else None,
                "inconsistencies": problems or None,
                "note": note,
            }
        if cases:
            data["cl_by_alpha"] = [{"alpha": case["alpha"], "cl": case["cl"], "cd": case["cd"],
                                    "ld": case["ld"], "residual": case["residual"],
                                    "converged": case["recorded_converged"]} for case in cases[:41]]
            data["cl_by_alpha_truncated"] = len(cases) > 41
            data["cl_near_zero"] = next((row for row in data["cl_by_alpha"]
                                         if row["alpha"] is not None and abs(row["alpha"]) < 0.51), None)
            ranked = [case for case in cases if case["ld"] is not None]
            best = max(ranked, key=lambda case: case["ld"]) if ranked else None
            data["best_ld"] = None if best is None else {
                **best, "converged_screen": best["recorded_converged"] is True,
                "note": "Ranked from the sampled points; see residual and reference before quoting."}
        if "cases" in include:
            index = 0
            if args.cursor is not None:
                key, sep, offset = args.cursor.rpartition(":")
                if (not sep or not artifact or key != artifact.content_hash or not offset.isascii()
                        or not offset.isdecimal() or int(offset) >= len(cases) or int(offset) % _PAGE_SIZE != 0
                        or int(offset) == 0):
                    raise ScopeError("INVALID_CURSOR", "That cursor is not valid for this result snapshot.",
                                     "Read the run's cases again without a cursor.")
                index = int(offset)
            end = index + _PAGE_SIZE
            data.update(cases=cases[index:end], next_cursor=f"{artifact.content_hash}:{end}" if artifact and end < len(cases) else None)
        return _result(f"Analysis {task.id}: {task.status.value}", data)

    def cancel(args: RunRef) -> ToolResult:
        task = sweep_task(args.run_id)
        data = {"run_id": task.id, "run_status": task.status.value,
                "cancellation_requested": task.cancellation_requested, "solver_stopped": True if task.task_type == TaskType.isolated_vspaero and task.status == TaskStatus.cancelled else None}
        if task.status not in (TaskStatus.queued, TaskStatus.running) or task.cancellation_requested:
            return _result("No new cancellation request was made", data)
        try:
            updated = state.runner.cancel(task.id)
        except Exception as error:
            raise ScopeError("OUTCOME_UNKNOWN", "The cancellation request could not be confirmed.",
                             "Query analysis_get_run before retrying cancellation.", effect="unknown", run_id=task.id) from error
        if updated is None or updated.project_id != project_id:
            raise ScopeError("OUTCOME_UNKNOWN", "The job could not be read back after requesting cancellation.",
                             "Query analysis_get_run before retrying cancellation.", effect="unknown", run_id=task.id)
        data.update(run_status=updated.status.value, cancellation_requested=updated.cancellation_requested)
        if not updated.cancellation_requested:
            return _result("No cancellation request was confirmed; read the run's status", data)
        return _result("Task cancellation requested; read the task status for confirmation", data,
                       effect="queued")

    def verify(args: EvidenceVerify) -> ToolResult:
        subject = args.subject
        outcomes: list[dict[str, Any]] = []
        refs: list[str] = []
        if isinstance(subject, GeometrySubject):
            refs = list(dict.fromkeys(check.parameter_ref for check in args.checks if isinstance(check, ParameterCheck)))
            read = read_geometry(GeometryInspect(model_ref=subject.model_ref, geometry_id=subject.geometry_id,
                                                 section_id=subject.section_id, include=["parameters"]), refs)
            parameters = {p.id: p for p in read.parameters or []}
            for check in args.checks:
                assert isinstance(check, ParameterCheck)
                p = parameters.get(check.parameter_ref)
                if p is None or p.value is None or check.unit != "native":
                    verdict, basis = "insufficient", "No matching finite readback, or the comparison was not explicitly in native units. Physical units are unknown."
                else:
                    verdict = "pass" if abs(p.value - check.expected) <= check.tolerance else "fail"
                    basis = "Current identity-scoped browser parameter readback in native values only."
                outcomes.append({"check": check.model_dump(), "verdict": verdict, "basis": basis,
                                 "actual_native_value": p.value if p is not None else None,
                                 "source": {"engine_context": read.context.model_dump(), "geometry_id": read.geometry.id,
                                            "parameter_ref": p.id if p else None, "section_id": subject.section_id}})
        else:
            task = sweep_task(subject.run_id)
            artifact, record = exact_result(task)
            cases = [_case(item) for item in record["cases"]] if record is not None else []
            if artifact:
                refs.append(artifact.id)
            for check in args.checks:
                actual = None
                if check.kind == "results_present" and cases:
                    actual, verdict, basis = len(cases), "pass", "A completed task has an explicit sweep record. This verifies presence only."
                elif isinstance(check, CountCheck) and cases:
                    actual = sum(c["recorded_converged"] is True for c in cases)
                    unknown = sum(c["recorded_converged"] is None for c in cases)
                    verdict = "pass" if actual >= check.minimum else "insufficient" if actual + unknown >= check.minimum else "fail"
                    basis = "Count of legacy runner convergence flags only; this does not verify convergence independently."
                elif check.kind == "frozen_inputs" and isolated_record(task, record):
                    actual, verdict, basis = record["inputs"]["snapshot_sha256"], "pass", "The isolated run matched the captured model digest and requested grid."
                elif check.kind == "best_ld" and isolated_record(task, record):
                    actual = best_case(cases)
                    verdict = "pass" if actual else "insufficient"
                    basis = f"Only cases meeting final log10(max residual) ≤ {MAX_LOG10_RESIDUAL:g} enter the sampled ranking."
                elif check.kind in ("frozen_inputs", "best_ld"):
                    verdict, basis = "insufficient", "The legacy live runner did not bind verified input capture, actual reference settings, or isolated solver history to this run."
                else:
                    verdict, basis = "insufficient", "The requested task has no completed, attributable sweep cases yet."
                outcomes.append({"check": check.model_dump(), "verdict": verdict, "basis": basis,
                                 "actual": actual, "source": {"run_id": task.id, "artifact_ref": artifact.id if artifact else None}})
        return _result(f"Checked {len(outcomes)} evidence items", {"subject": subject.model_dump(),
                       "checks": outcomes, "evidence_refs": refs,
                       "all_checks_pass": all(check["verdict"] == "pass" for check in outcomes)})

    def get_artifact(ref: str) -> Artifact:
        artifact = state.database.get_artifact(ref)
        if artifact is None or artifact.project_id != project_id:
            raise ScopeError("ARTIFACT_NOT_FOUND", "That artifact is not available in this project.",
                             "Use an artifact reference returned for this project.")
        return artifact

    def build_report(args: ReportBuild) -> ToolResult:
        included: list[dict[str, Any]] = []
        missing: list[dict[str, str]] = []
        evidence: list[dict[str, Any]] = []
        for ref in dict.fromkeys(args.evidence_refs):
            try:
                artifact = get_artifact(ref)
                if artifact.type != "aero_result" or artifact.metadata.get("mode") != "sweep":
                    raise ScopeError("UNSUPPORTED_EVIDENCE", "Only stored sweep evidence is supported in this report.", "")
                task_id = artifact.metadata.get("task_id")
                if not isinstance(task_id, str):
                    raise ScopeError("INVALID_EVIDENCE", "This artifact does not identify its producing task.", "")
                task = sweep_task(task_id)
                scoped, record = exact_result(task)
                if scoped is None or scoped.id != ref or record is None or not record["cases"]:
                    raise ScopeError("INVALID_EVIDENCE", "That artifact is not a completed sweep record for its declared task.", "")
            except ScopeError as error:
                missing.append({"evidence_ref": ref, "code": error.code, "reason": str(error)})
                continue
            included.append({**_descriptor(artifact), "run_id": task_id})
            observations = [_case(item) for item in record["cases"]]
            verified_input = isolated_record(task, record)
            evidence.append({"source": _descriptor(artifact), "run_id": task_id,
                             "inputs": run_inputs(task, record), "recorded_case_count": len(observations),
                             "snapshot_verified": verified_input,
                             "convergence_threshold": MAX_LOG10_RESIDUAL if verified_input else None,
                             "best_eligible_case": best_case(observations) if verified_input else None,
                             "recorded_cases": observations[:41], "cases_truncated": len(observations) > 41})
        if not included:
            raise ScopeError("AVAILABLE_EVIDENCE_REQUIRED", "No selected sweep evidence was available for a report.",
                             "Choose an artifact reference from a completed analysis_get_run call.",
                             included=included, missing=missing)
        report = "".join(("<!doctype html><html><head><meta charset='utf-8'><title>WebVSP evidence report</title></head><body>",
                          "<h1>Selected WebVSP sweep evidence</h1><p>Each result identifies its producing run and states whether the snapshot was verified. Reported rankings use the stated residual threshold and sampled angles.</p>",
                          "<pre>", html.escape(json.dumps({"evidence": evidence, "missing": missing}, ensure_ascii=False, indent=2)),
                          "</pre></body></html>"))
        artifact = state.artifacts.create(artifact_id=uuid4().hex, project_id=project_id, artifact_type="report_html",
                                          data=report.encode("utf-8"), metadata={"included": included, "missing": missing,
                                                                                 "verified": False, "scope": "explicit_evidence_refs"})
        state.database.save_artifact(artifact)
        return _result("Created a report from the selected sweep evidence", {
            **_descriptor(artifact), "included": included, "missing": missing, "verified": False,
        }, effect="committed")

    def open_artifact(args: ArtifactGet) -> ToolResult:
        artifact = get_artifact(args.artifact_ref)
        data = _descriptor(artifact)
        if artifact.type not in {"report_html", "aero_result"} or artifact.size_bytes > _MAX_TEXT_BYTES:
            if args.range is not None:
                raise ScopeError("UNSUPPORTED_PREVIEW", "This artifact cannot be read as a bounded text preview.",
                                 "Use the project's artifact interface to open the full file.")
            return _result("Artifact metadata only; no bounded text preview is available", {**data, "preview_available": False})
        try:
            text = read_bytes(artifact).decode("utf-8")
        except UnicodeError as error:
            raise ScopeError("UNSUPPORTED_PREVIEW", "The selected artifact is not UTF-8 text.",
                             "Use the project's artifact interface to open the full file.") from error
        limits = args.range or ArtifactRange()
        start = limits.start
        if start > len(text):
            raise ScopeError("INVALID_RANGE", "The range starts after the end of the artifact.",
                             "Use an offset between zero and the reported total character count.", total_chars=len(text))
        end = min(start + limits.length, len(text))
        return _result("Read project artifact text", {**data, "content": text[start:end], "start": start,
                       "end": end, "total_chars": len(text), "next_start": end if end < len(text) else None,
                       "preview_available": True, "media_type": "text/html" if artifact.type == "report_html" else "application/json"})

    def register(name: str, description: str, family: str, schema: type[BaseModel],
                 handler: Callable, *, effect: str = "read", host: str = "backend",
                 approval: str = "default", cost: str = "cheap",
                 max_per_run: int | None = None) -> None:
        def run(raw: dict[str, Any]) -> ToolResult:
            if not project_id:
                return _failure(ScopeError("PROJECT_REQUIRED", "The tool needs a bound project.", "Open a project in WebVSP."))
            try:
                parsed = schema.model_validate(raw)
            except ValidationError as error:
                detail = [f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
                          for item in error.errors(include_input=False, include_url=False)[:4]]
                return _failure(ScopeError("INVALID_ARGUMENT", "; ".join(detail), "Correct the inputs using the tool schema."))
            try:
                return handler(parsed)
            except ScopeError as error:
                return _failure(error)

        registry.register(ToolSpec(name=name, description=description, family=family, effect=effect,
                                   host=host, approval=approval, cost=cost, max_per_run=max_per_run,
                                   parameters=schema.model_json_schema()), run)

    register("model_open", "Load a .vsp3 from the workspace into the live model. Requires approval and replaces unsaved edits; list the workspace first and never guess a path.",
             "model", ModelOpen, open_model, effect="write", host="page", approval="once")
    register("model_inspect", "Inspect the connected project's current model, hierarchy and selection; use the returned model_ref for geometry.",
             "model", ModelInspect, inspect_model, host="page")
    register("geometry_inspect", "Read a geometry ID and optional section ID in the specified model. Units and driver constraints are not inferred.",
             "model", GeometryInspect, inspect_geometry, host="page")
    register("analysis_submit", "Freeze the current browser model and run an isolated alpha sweep, returning run_id; read analysis_get_run for the result. No live model edits. Reuse compatible evidence first; new candidates/conditions may be analysed within the task budget.",
             "analysis", AnalysisSubmit, submit, effect="execute", host="page", approval="auto",
             cost="expensive")
    register("analysis_get_run", "Read one project-owned sweep by run_id. Returns coefficient samples, reference values and metrics.pitch_slope (dCm/dalpha) directly.",
             "analysis", RunGet, get_run)
    register("analysis_list", "Find reusable sweeps. For the current model pass model_ref. For dCm/dalpha pass required_metric=pitch_slope. If none match, submit a new sweep.",
             "analysis", RunList, list_runs)
    register("analysis_cancel", "Request cancellation of a specified active project sweep task; use analysis_get_run to check task status. Legacy solver stop is not verified.",
             "analysis", RunRef, cancel, effect="execute")
    register("evidence_verify", "Check explicit geometry parameter readback or a specific sweep record; report insufficient evidence when provenance or units are unknown.",
             "verifier", EvidenceVerify, verify)
    register("artifact_build_report", "Build HTML from explicitly selected completed sweep artifact references only; missing and unverified evidence stays marked.",
             "report", ReportBuild, build_report, effect="artifact")
    register("artifact_get", "Read a project-owned artifact with an optional bounded Unicode-character range; some types only provide metadata.",
             "report", ArtifactGet, open_artifact)
