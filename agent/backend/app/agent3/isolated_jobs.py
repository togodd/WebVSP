"""Collect results from a snapshot-bound browser solver job."""
from __future__ import annotations

from contextlib import nullcontext

import hashlib
import json
import math
import time
from typing import Any
from uuid import uuid4

from app.agent3.browser_target import call_browser
from app.agent3.models import new_id
from app.agent3.run_audit import RunAudit, safe_id
from app.domain.schemas import TaskStatus, TaskType
from app.tasks.runner import TaskCancelled, TaskContext

PROVENANCE = "isolated_browser_snapshot"
# Explicit numerical screen used by the Agent. Solver exit alone is insufficient.
MAX_LOG10_RESIDUAL = -3.0


def _requested_overrides(inputs: dict[str, Any]) -> dict[str, Any]:
    """Interpret both stored input formats with the collector's precedence."""
    settings = inputs.get("analysis_settings")
    overrides = inputs.get("solver_overrides")
    if any(value is not None and not isinstance(value, dict) for value in (settings, overrides)):
        raise ValueError("Invalid stored solver overrides")
    return {**(settings or {}), **(overrides or {})}


def compatible_sweep(state: Any, project_id: str, inputs: dict[str, Any]):
    """Find a usable existing job, not merely a successful submit receipt."""
    def key(value):
        # Identical bytes can belong to distinct candidates (or a live model).
        # Reuse returns the original receipt, so its design binding must also match.
        return (value.get("snapshot_sha256"), value.get("solver_build"),
                value.get("conditions"), _requested_overrides(value), value.get("candidate_ref"))

    requested = key(inputs)
    if not requested[0] or not requested[1]:
        return None  # Historical records without a build identity cannot be reused here.
    for task in sorted(state.database.list_tasks(project_id), key=lambda item: item.created_at, reverse=True):
        if (task.project_id != project_id or task.task_type != TaskType.isolated_vspaero or task.payload.get("mode") != "sweep"
                or getattr(task, "cancellation_requested", False)):
            continue
        other = task.payload.get("inputs")
        if not isinstance(other, dict):
            continue
        try:
            if key(other) != requested:
                continue
        except ValueError:
            continue  # Malformed stored settings are not equivalent to defaults.
        if task.status in (TaskStatus.queued, TaskStatus.running):
            return task
        if task.status != TaskStatus.succeeded:
            continue
        # A completed job without its exact evidence cannot satisfy a new request.
        matches = [item for item in state.database.list_artifacts(project_id)
                   if item.project_id == project_id and item.type == "aero_result"
                   and item.metadata.get("mode") == "sweep" and item.metadata.get("task_id") == task.id]
        if len(matches) != 1:
            continue
        artifact = matches[0]
        try:
            raw = state.artifacts.read_bytes(artifact.content_hash)
            if len(raw) != artifact.size_bytes or hashlib.sha256(raw).hexdigest() != artifact.content_hash:
                continue
            record = json.loads(raw)
        except (OSError, ValueError, RecursionError):
            continue
        if (isinstance(record, dict) and record.get("provenance") == PROVENANCE and record.get("mode") == "sweep"
                and record.get("inputs") == other and isinstance(record.get("cases"), list) and record["cases"]):
            return task
    return None


def sweep_record(result: Any, inputs: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(result, dict) or result.get("snapshotSha256") != inputs["snapshot_sha256"]:
        raise ValueError("Solver result did not match the captured model snapshot")
    if inputs.get("solver_build") is not None and inputs["solver_build"] != result.get("solverBuild"):
        raise ValueError("Solver result did not match the identified WASM build")
    solver = result.get("solver")
    if not isinstance(solver, dict) or solver.get("exitCode") != 0 or not result.get("rootId"):
        raise ValueError("The isolated solver did not finish successfully")
    raw = result.get("cases")
    overrides = _requested_overrides(inputs)
    actual_inputs = result.get("sweepInputs")
    actual_geometry = result.get("geometryInputs")
    geometry_keys = {"GeomSet", "ThinGeomSet"}
    # ThinGeomSet/GeomSet live in the VSPAEROComputeGeometry input set; flow,
    # reference and iteration settings live in the sweep input set.
    mismatches = {}
    for key, value in overrides.items():
        actual = actual_geometry.get(key) if key in geometry_keys and isinstance(actual_geometry, dict) else (
            actual_inputs.get(key) if isinstance(actual_inputs, dict) else None)
        if type(actual) not in {int, float} or actual != value:
            mismatches[key] = {"requested": value, "actual": actual,
                               "source": "geometry" if key in geometry_keys else "sweep"}
    if mismatches:
        raise ValueError("Solver inputs did not match the requested overrides: " +
                         json.dumps(mismatches, sort_keys=True, ensure_ascii=False))
    grid = inputs["conditions"]
    points = grid["alpha_points"]
    if not isinstance(raw, list) or len(raw) != points:
        raise ValueError("The isolated solver returned an incomplete sweep")
    cases = []
    row_ids: set[str] = set()
    for index, row in enumerate(raw):
        expected = grid["alpha_start_deg"] + ((grid["alpha_end_deg"] - grid["alpha_start_deg"]) * index / max(points - 1, 1))
        numeric = ("alpha_deg", "beta_deg", "mach", "reynolds", "cl", "cd", "log10_max_residual")
        if not isinstance(row, dict) or any(type(row.get(key)) not in {int, float} or not math.isfinite(row[key]) for key in numeric):
            raise ValueError("The isolated solver returned an invalid case")
        # L/D is CL/CD. At a single zero-lift, inviscid point the native
        # polar can contain 0/0; keep the row but leave L/D unknown rather
        # than rejecting an otherwise valid coefficient set.
        ld = row.get("ld")
        if ld is not None and (type(ld) not in {int, float} or not math.isfinite(ld)):
            raise ValueError("The isolated solver returned an invalid L/D")
        history = row.get("history_id")
        if not isinstance(history, str) or not history or history in row_ids or not math.isclose(row["alpha_deg"], expected, abs_tol=0.001):
            raise ValueError("The isolated solver history did not match the submitted grid")
        row_ids.add(history)
        cmy = row.get("cmy")
        if cmy is not None and (type(cmy) not in {int, float} or not math.isfinite(cmy)):
            raise ValueError("The isolated solver returned an invalid pitching moment")
        forces = {key: row[key] for key in ("cfx", "cfy", "cfz", "cmx", "cmz") if key in row}
        if any(type(value) not in {int, float} or not math.isfinite(value) for value in forces.values()):
            raise ValueError("The isolated solver returned invalid force/moment components")
        cases.append({"alpha": row["alpha_deg"], "cl": row["cl"], "cd": row["cd"], "ld": ld, "cmy": cmy,
                      **forces,
                      "mach": row["mach"], "beta": row["beta_deg"], "reynolds": row["reynolds"],
                      "residual": row["log10_max_residual"], "history_id": history,
                      "converged": row["log10_max_residual"] <= MAX_LOG10_RESIDUAL})
    if any(case["cmy"] is not None for case in cases):
        reference = result.get("reference")
        reference_keys = ("sref", "bref", "cref", "xcg", "ycg", "zcg")
        if (not isinstance(reference, dict)
                or any(type(reference.get(key)) not in {int, float} or not math.isfinite(reference[key])
                       for key in reference_keys)
                or any(reference[key] <= 0 for key in ("sref", "bref", "cref"))):
            raise ValueError("The isolated solver returned invalid moment reference quantities")
    return {"mode": "sweep", "provenance": PROVENANCE, "inputs": inputs,
            "solver": solver, "geometry_inputs": result.get("geometryInputs"),
            "sweep_inputs": result.get("sweepInputs"), "reference": result.get("reference"),
            "convergence_threshold": MAX_LOG10_RESIDUAL, "cases": cases,
            "spanwise_loads": result.get("spanwise_loads", [])}


def collect_isolated_sweep(state: Any, context: TaskContext) -> dict[str, Any]:
    from app.agent3.observability import span, annotate

    data = context.task.payload
    origin = (data.get("audit_origin") or {}).get("trace_origin") or {}
    with span("vspaero.isolated_sweep", parent=origin.get("headers"), meta={
        "task_id": context.task.id, "project_id": context.task.project_id,
        "webvsp_run_id": data.get("agent_run_id"), "span_role": "isolated_solver",
        "snapshot_sha256": (data.get("inputs") or {}).get("snapshot_sha256"),
    }) as active:
        started = time.monotonic()
        result = _collect_audited(state, context)
        if active:
            annotate(active, meta={"solver_duration_ms": round((time.monotonic()-started)*1000,1),
                                   **{k:v for k,v in result.items() if k in {"cases", "grade", "converged_count", "alpha_points"}}},
                     outputs=result)
        return result


def _collect_audited(state: Any, context: TaskContext) -> dict[str, Any]:
    task = context.task
    data = task.payload
    audit = None
    meta: dict[str, str] = {}
    if isinstance(data.get("audit_origin"), dict):
        origin = data["audit_origin"]
        if (call_id := safe_id(origin.get("call_id"))) and (attempt_id := safe_id(origin.get("attempt_id"))):
            try:
                run = state.a3store.get_run(data["agent_run_id"])
                thread = state.a3store.get_thread(run.thread_id) if run else None
                if thread and thread.project_id == task.project_id:
                    audit = RunAudit(state.a3store, run.thread_id, run.id)
                    meta = {"call_id": call_id, "attempt_id": attempt_id, "task_id": task.id,
                            "collection_id": new_id("collect_")}
            except Exception:
                pass  # The audit must never change the outcome of a solver task.

    def emit(kind: str, **details: Any):
        if audit is not None:
            audit.emit(kind, **meta, **details)

    emit("solver_collection_started")
    started = time.monotonic()
    counts = {"status_checks": 0, "cancel_requests": 0}
    try:
        # The task worker has its own contextvars. Join both audit streams to the
        # submitting tool, including each background browser status RPC.
        with audit.bound_tool(meta['call_id'], safe_id((data.get('audit_origin') or {}).get('tool')), meta['attempt_id']) if audit else nullcontext():
            result = _collect(state, context, counts)
    except TaskCancelled:
        emit("solver_collection_finished", outcome="cancelled", duration_ms=round((time.monotonic() - started) * 1000, 1), **counts)
        raise
    except Exception as error:
        emit("solver_collection_finished", outcome="failed", error_type=safe_id(type(error).__name__),
             duration_ms=round((time.monotonic() - started) * 1000, 1), **counts)
        raise
    emit("solver_collection_finished", outcome="artifact_stored", artifact_id=result["artifact_id"], cases=result["cases"],
         duration_ms=round((time.monotonic() - started) * 1000, 1), **counts)
    return result


def _collect(state: Any, context: TaskContext, counts: dict[str, int]) -> dict[str, Any]:
    task = context.task
    data = task.payload

    def page(api: str) -> dict:
        counts["status_checks" if api == "engineering_analysis_status" else "cancel_requests"] += 1
        from app.agent3.run_audit import audited_browser_call
        reply = audited_browser_call(lambda: call_browser(state, data["browser_session_id"], task.project_id, data["agent_run_id"],
                             api, {"job_ref": data["job_ref"]}), api, routed=True)
        if not isinstance(reply, dict) or reply.get("ok") is False:
            raise ValueError("The originating browser could not provide this isolated job")
        return reply

    context.progress(.1, "isolated_solver")
    deadline = time.monotonic() + 620
    while True:
        if context.cancelled:
            try:
                page("engineering_analysis_cancel")
            finally:
                raise TaskCancelled()
        if time.monotonic() > deadline:
            page("engineering_analysis_cancel")
            raise TimeoutError("The isolated sweep exceeded its time budget")
        try:
            status = page("engineering_analysis_status")
        except Exception:
            context.raise_if_cancelled()
            raise
        if status.get("status") == "succeeded":
            break
        if status.get("status") == "cancelled":
            raise TaskCancelled()
        if status.get("status") != "running":
            raise ValueError(str(status.get("error") or "The isolated sweep failed")[:500])
        time.sleep(.5)
    context.raise_if_cancelled()
    record = sweep_record(status.get("result"), data["inputs"])
    artifact = state.artifacts.create(artifact_id=uuid4().hex, project_id=task.project_id,
                                      artifact_type="aero_result", json_payload=record,
                                      metadata={"mode": "sweep", "task_id": task.id, "provenance": PROVENANCE})
    state.database.save_artifact(artifact)
    context.progress(1, "result_saved")
    from app.agent3.engineering.contracts import sweep_quality, _case
    quality = sweep_quality([_case(c) for c in record["cases"]], snapshot_bound=True)
    return {"artifact_id": artifact.id, "cases": len(record["cases"]), "grade": quality["grade"],
            "converged_count": sum(c["converged"] for c in record["cases"]),
            "alpha_points": [c["alpha"] for c in record["cases"]]}
