"""Collect results from a snapshot-bound browser solver job."""
from __future__ import annotations

import math
import time
from typing import Any
from uuid import uuid4

from app.agent3.browser_target import call_browser
from app.tasks.runner import TaskCancelled, TaskContext

PROVENANCE = "isolated_browser_snapshot"
# Explicit numerical screen used by the Agent. Solver exit alone is insufficient.
MAX_LOG10_RESIDUAL = -3.0


def sweep_record(result: Any, inputs: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(result, dict) or result.get("snapshotSha256") != inputs["snapshot_sha256"]:
        raise ValueError("Solver result did not match the captured model snapshot")
    solver = result.get("solver")
    if not isinstance(solver, dict) or solver.get("exitCode") != 0 or not result.get("rootId"):
        raise ValueError("The isolated solver did not finish successfully")
    raw = result.get("cases")
    overrides = inputs.get("analysis_settings") or {}
    actual_inputs = result.get("sweepInputs")
    if overrides and (not isinstance(actual_inputs, dict) or any(
            type(actual_inputs.get(key)) not in {int, float} or actual_inputs[key] != value
            for key, value in overrides.items())):
        raise ValueError("Solver inputs did not match the requested candidate overrides")
    grid = inputs["conditions"]
    points = grid["alpha_points"]
    if not isinstance(raw, list) or len(raw) != points:
        raise ValueError("The isolated solver returned an incomplete sweep")
    cases = []
    row_ids: set[str] = set()
    for index, row in enumerate(raw):
        expected = grid["alpha_start_deg"] + ((grid["alpha_end_deg"] - grid["alpha_start_deg"]) * index / max(points - 1, 1))
        numeric = ("alpha_deg", "beta_deg", "mach", "reynolds", "cl", "cd", "ld", "log10_max_residual")
        if not isinstance(row, dict) or any(type(row.get(key)) not in {int, float} or not math.isfinite(row[key]) for key in numeric):
            raise ValueError("The isolated solver returned an invalid case")
        history = row.get("history_id")
        if not isinstance(history, str) or not history or history in row_ids or not math.isclose(row["alpha_deg"], expected, abs_tol=0.001):
            raise ValueError("The isolated solver history did not match the submitted grid")
        row_ids.add(history)
        cmy = row.get("cmy")
        if cmy is not None and (type(cmy) not in {int, float} or not math.isfinite(cmy)):
            raise ValueError("The isolated solver returned an invalid pitching moment")
        cases.append({"alpha": row["alpha_deg"], "cl": row["cl"], "cd": row["cd"], "ld": row["ld"], "cmy": cmy,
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
            "convergence_threshold": MAX_LOG10_RESIDUAL, "cases": cases}


def collect_isolated_sweep(state: Any, context: TaskContext) -> dict[str, Any]:
    task = context.task
    data = task.payload

    def page(api: str) -> dict:
        reply = call_browser(state, data["browser_session_id"], task.project_id, data["agent_run_id"],
                             api, {"job_ref": data["job_ref"]})
        if not isinstance(reply, dict) or reply.get("ok") is False:
            raise ValueError("The originating browser could not provide this isolated job")
        return reply

    context.progress(.1, "isolated_solver")
    deadline = time.monotonic() + 620
    while True:
        if context.cancelled:
            page("engineering_analysis_cancel")
            raise TaskCancelled()
        if time.monotonic() > deadline:
            page("engineering_analysis_cancel")
            raise TimeoutError("The isolated sweep exceeded its time budget")
        status = page("engineering_analysis_status")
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
    return {"artifact_id": artifact.id, "cases": len(record["cases"])}
