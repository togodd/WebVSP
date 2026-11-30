"""Analysis operations for engineering tools."""

from __future__ import annotations

import hashlib


import json

import math

import time


from typing import Any


from app.agent3.isolated_jobs import PROVENANCE, MAX_LOG10_RESIDUAL, compatible_sweep

from app.agent3.pitch_metrics import pitch_slope

from app.agent3.models import ToolResult

from app.agent3.run_audit import solver_audit_origin


from app.domain.schemas import (
    TERMINAL_TASK_STATUSES,
    Artifact,
    Task,
    TaskStatus,
    TaskType,
)


from app.agent3.engineering.contracts import (
    _PAGE_SIZE,
    _MAX_TEXT_BYTES,
    AnalysisCapture,
    GeometryInspect,
    AnalysisSubmit,
    RunRef,
    RunList,
    RunGet,
    ScopeError,
    _result,
    _descriptor,
    _finite,
    _COMPACT_SOLVER_KEYS,
    _sweep_consistency,
    sweep_quality,
    _case,
)


class AnalysisTools:
    def submit(self, args: AnalysisSubmit) -> ToolResult:
        model, _ = self.current_model(args.model_ref)
        conditions = args.conditions.model_dump()
        overrides = {
            key: value
            for key, value in (
                ("GeomSet", args.geom_set),
                ("ThinGeomSet", args.thin_geom_set),
            )
            if value is not None
        }
        for key, value in (args.solver_settings or {}).items():
            if key in {"GeomSet", "ThinGeomSet"}:
                raise ScopeError(
                    "INVALID_ARGUMENT",
                    "Use geom_set/thin_geom_set for geometry sets.",
                    "Pass numeric solver settings such as Sref or WakeNumIter here.",
                )
            if not math.isfinite(value):
                raise ScopeError(
                    "INVALID_ARGUMENT",
                    f"Solver setting {key} must be finite.",
                    "Pass a finite numeric value.",
                )
            overrides[key] = value
        session = getattr(self.runtime, "_browser_session", None)
        agent_run = getattr(self.runtime, "_browser_run", None)
        if not session or not agent_run or session != model.identity.sessionId:
            raise ScopeError(
                "AVAILABLE_INPUT_REQUIRED",
                "No browser is bound to this analysis request.",
                "Send the request from the WebVSP tab with the model open.",
                model_ref=args.model_ref,
                requested_conditions=conditions,
            )
        identity = model.identity.model_dump()
        frozen: AnalysisCapture = self.call_browser(
            "engineering_analysis_snapshot", {"identity": identity}, AnalysisCapture
        )
        requested_refs = {
            key: overrides[key] for key in ("Sref", "bref", "cref") if key in overrides
        }
        reference_check = None
        if requested_refs:
            rows = []
            missing = []
            for geom in [
                item
                for item in model.geometries
                if item.type.casefold() in {"wing", "ms_wing"}
            ][:8]:
                try:
                    read, _ = self.read_geometry(
                        GeometryInspect(
                            model_ref=args.model_ref,
                            geometry_id=geom.id,
                            include=["parameters"],
                            parameter_names=["TotalArea", "TotalSpan", "TotalChord"],
                        )
                    )
                except ScopeError:
                    missing.append(geom.id)
                    continue
                values = {item.name: item.value for item in read.parameters or []}
                rows.append(
                    {
                        "geometry_id": geom.id,
                        "name": geom.name,
                        "TotalArea": values.get("TotalArea"),
                        "TotalSpan": values.get("TotalSpan"),
                        "TotalChord": values.get("TotalChord"),
                    }
                )
            matched = next(
                (
                    row
                    for row in rows
                    if (
                        (
                            requested_refs.get("Sref") is None
                            or row["TotalArea"] == requested_refs["Sref"]
                        )
                        and (
                            requested_refs.get("bref") is None
                            or row["TotalSpan"] == requested_refs["bref"]
                        )
                        and (
                            requested_refs.get("cref") is None
                            or row["TotalChord"] == requested_refs["cref"]
                        )
                    )
                ),
                None,
            )
            fields = {"Sref": "TotalArea", "bref": "TotalSpan", "cref": "TotalChord"}
            missing_fields = [
                key
                for key in requested_refs
                if not any(row[fields[key]] is not None for row in rows)
            ]
            reference_check = {
                "requested": requested_refs,
                "model_totals": rows,
                "matches": None if missing_fields else matched is not None,
                "status": "insufficient"
                if missing_fields
                else "matched"
                if matched is not None
                else "mismatched",
                "missing_fields": missing_fields,
                "missing_geometry": missing,
                "matched_geometry": matched,
                "note": "Live native totals are compared with the explicit solver references; missing fields are insufficient, and a mismatch is reported, not silently normalized.",
            }
        inputs = {
            "model_ref": args.model_ref,
            "model_name": model.fileName,
            "conditions": conditions,
            **frozen.model_dump(),
            **({"solver_overrides": overrides} if overrides else {}),
            **({"reference_check": reference_check} if reference_check else {}),
        }
        design_identity = {
            "kind": "live_model",
            "role": "live_model",
            "model_ref": args.model_ref,
            "model_name": model.fileName,
            "snapshot_sha256": frozen.snapshot_sha256,
        }
        if existing := compatible_sweep(self.state, self.project_id, inputs):
            return _result(
                "Reused a sweep for the same frozen model, conditions and solver build",
                {
                    "run_id": existing.id,
                    "run_status": existing.status.value,
                    "inputs": existing.payload["inputs"],
                    "design_identity": design_identity,
                    "reused": True,
                    "hint": "Read this run with analysis_get_run.",
                },
            )
        capture = self.browser_call(
            "engineering_analysis_start",
            {
                "identity": identity,
                "conditions": conditions,
                **frozen.model_dump(),
                **({"settings": overrides} if overrides else {}),
            },
        )
        if isinstance(capture, dict) and capture.get("ok") is False:
            code = capture.get("code")
            raise ScopeError(
                code if isinstance(code, str) else "AVAILABLE_INPUT_REQUIRED",
                str(
                    capture.get("message")
                    or "The browser could not start an isolated analysis."
                )[:500],
                "Check the current model and analysis settings in WebVSP.",
            )
        import re

        job_ref = capture.get("job_ref") if isinstance(capture, dict) else None
        valid_ref = isinstance(job_ref, str) and re.fullmatch(r"[0-9a-f-]{36}", job_ref)
        if (
            not valid_ref
            or capture.get("status") != "running"
            or any(
                capture.get(key) != value for key, value in frozen.model_dump().items()
            )
        ):
            if valid_ref:
                self.browser_call("engineering_analysis_cancel", {"job_ref": job_ref})
            raise ScopeError(
                "INVALID_HOST_RESPONSE",
                "No matching isolated solver receipt was returned.",
                "Check the originating browser before resubmitting.",
                effect="unknown",
            )
        try:
            task = self.state.runner.submit(
                project_id=self.project_id,
                task_type=TaskType.isolated_vspaero,
                payload={
                    "mode": "sweep",
                    "job_ref": capture["job_ref"],
                    "inputs": inputs,
                    "browser_session_id": session,
                    "agent_run_id": agent_run,
                    **(
                        {"audit_origin": origin}
                        if (origin := solver_audit_origin())
                        else {}
                    ),
                },
            )
        except Exception:
            self.browser_call(
                "engineering_analysis_cancel", {"job_ref": capture["job_ref"]}
            )
            raise
        return _result(
            "Snapshot captured and isolated sweep started",
            {
                "run_id": task.id,
                "run_status": task.status.value,
                "inputs": inputs,
                "design_identity": design_identity,
                **({"reference_check": reference_check} if reference_check else {}),
                "hint": "Read this run with analysis_get_run when it completes.",
            },
            effect="queued",
        )

    def sweep_task(self, run_id: str) -> Task:
        task = self.state.database.get_task(run_id)
        if (
            task is None
            or task.project_id != self.project_id
            or task.task_type not in (TaskType.vspaero, TaskType.isolated_vspaero)
            or task.payload.get("mode") != "sweep"
        ):
            raise ScopeError(
                "RUN_NOT_FOUND",
                "No analysis sweep with that ID is available in this project.",
                "Use the ID of an existing VSPAERO sweep in this project.",
            )
        return task

    def read_bytes(self, artifact: Artifact) -> bytes:
        if artifact.size_bytes > _MAX_TEXT_BYTES:
            raise ScopeError(
                "ARTIFACT_TOO_LARGE",
                "The artifact exceeds the bounded text preview size.",
                "Use the project's artifact interface for large files.",
            )
        try:
            data = self.state.artifacts.read_bytes(artifact.content_hash)
        except OSError as error:
            raise ScopeError(
                "ARTIFACT_UNAVAILABLE",
                "The project's artifact bytes are unavailable.",
                "Check the artifact store or choose a different evidence reference.",
            ) from error
        if (
            len(data) != artifact.size_bytes
            or hashlib.sha256(data).hexdigest() != artifact.content_hash
        ):
            raise ScopeError(
                "ARTIFACT_UNAVAILABLE",
                "The artifact failed its content integrity check.",
                "Check the artifact store or choose a different evidence reference.",
            )
        return data

    def evidence_payload(self, artifact: Artifact) -> dict[str, Any]:
        try:
            payload = json.loads(self.read_bytes(artifact))
        except (ValueError, RecursionError):
            payload = None
        if (
            not isinstance(payload, dict)
            or payload.get("mode") != "sweep"
            or not isinstance(payload.get("cases"), list)
        ):
            raise ScopeError(
                "INVALID_EVIDENCE",
                "The artifact does not contain a usable sweep record.",
                "Choose a valid sweep result artifact from this project.",
            )
        return payload

    def exact_result(self, task: Task) -> tuple[Artifact | None, dict[str, Any] | None]:
        # A stored artifact alone does not show successful completion. While a
        # run is in progress/failed/cancelled it may have written partial data.
        if task.status != TaskStatus.succeeded:
            return None, None
        matches = [
            a
            for a in self.state.database.list_artifacts(self.project_id)
            if (
                a.project_id == self.project_id
                and a.type == "aero_result"
                and a.metadata.get("mode") == "sweep"
                and a.metadata.get("task_id") == task.id
            )
        ]
        if len(matches) > 1:
            # When an authoritative success receipt exists, choose exactly its output.
            recorded_ids = {
                event.payload.get("artifact_id")
                for event in self.state.database.list_task_events(task.id)
                if event.event_type == "succeeded"
                and isinstance(event.payload.get("artifact_id"), str)
            }
            matches = [item for item in matches if item.id in recorded_ids]
            if len(matches) != 1:
                raise ScopeError(
                    "AMBIGUOUS_EVIDENCE",
                    "Multiple artifacts claim this run without one authoritative result.",
                    "Inspect this run's receipts before using its results.",
                )
        if not matches:
            return None, None
        artifact = matches[0]
        return artifact, self.evidence_payload(artifact)

    def legacy_inputs(self, task: Task) -> dict[str, Any]:
        requested = {
            k: v
            for k in (
                "alpha_start",
                "alpha_end",
                "alpha_npts",
                "mach",
                "mach_npts",
                "wake_iter",
                "residual_threshold",
            )
            if (v := _finite(task.payload.get(k))) is not None
        }
        return {
            "requested_legacy_payload": requested,
            "frozen_model": None,
            "actual_conditions": None,
            "provenance": "unverified_legacy_live_runner",
        }

    def isolated_record(self, task: Task, record: dict[str, Any] | None) -> bool:
        return (
            task.task_type == TaskType.isolated_vspaero
            and record is not None
            and record.get("provenance") == PROVENANCE
            and record.get("inputs") == task.payload.get("inputs")
        )

    def effective_config_verified(self, record: dict[str, Any] | None) -> bool:
        """A provenance tag is not an effective configuration.

        Verification needs the actual solver inputs, the geometry inputs that produced
        them, and a complete positive moment/area reference. Any absent piece is
        unverified, never a passing default.
        """
        if not isinstance(record, dict):
            return False
        settings = record.get("sweep_inputs")
        geometry = record.get("geometry_inputs")
        reference = record.get("reference")
        if not (
            isinstance(settings, dict)
            and settings
            and isinstance(geometry, dict)
            and geometry
            and isinstance(reference, dict)
        ):
            return False
        keys = ("sref", "bref", "cref", "xcg", "ycg", "zcg")
        if any(
            type(reference.get(key)) not in {int, float}
            or not math.isfinite(reference[key])
            for key in keys
        ):
            return False
        return all(reference[key] > 0 for key in ("sref", "bref", "cref"))

    def run_inputs(self, task: Task, record: dict[str, Any] | None) -> dict[str, Any]:
        if task.task_type != TaskType.isolated_vspaero:
            return self.legacy_inputs(task)
        sweep = (
            record.get("sweep_inputs") if self.isolated_record(task, record) else None
        )
        compact = (
            {key: sweep[key] for key in _COMPACT_SOLVER_KEYS if key in sweep}
            if isinstance(sweep, dict)
            else None
        )
        return {
            **task.payload.get("inputs", {}),
            "provenance": PROVENANCE,
            "actual_solver_inputs": compact,
            "actual_solver_input_count": len(sweep)
            if isinstance(sweep, dict)
            else None,
            "actual_solver_inputs_omitted": (
                [key for key in sweep if key not in compact][:24]
                if isinstance(sweep, dict) and compact is not None
                else None
            ),
            "actual_geometry_inputs": record.get("geometry_inputs")
            if self.isolated_record(task, record)
            else None,
            "geometry_set_source": "actual_geometry_inputs (VSPAEROComputeGeometry); actual_solver_inputs is the compact sweep-file view and may retain an unused ThinGeomSet default.",
        }

    def best_case(self, cases: list[dict[str, Any]]) -> dict[str, Any] | None:
        eligible = [
            case
            for case in cases
            if case["recorded_converged"] is True and case["ld"] is not None
        ]
        return max(eligible, key=lambda case: case["ld"]) if eligible else None

    def list_runs(self, args: RunList) -> ToolResult:
        """Recent sweeps in this project, so a coefficient question can reuse one."""
        tasks = [
            task
            for task in self.state.database.list_tasks(self.project_id)
            if task.task_type in (TaskType.vspaero, TaskType.isolated_vspaero)
            and task.payload.get("mode") == "sweep"
        ]
        tasks.sort(key=lambda task: task.created_at, reverse=True)
        if args.model_ref is not None and tasks:
            model, _ = self.current_model(args.model_ref)
            capture = self.call_browser(
                "engineering_analysis_snapshot",
                {"identity": model.identity.model_dump()},
                AnalysisCapture,
            )
            tasks = [
                task
                for task in tasks
                if task.task_type == TaskType.isolated_vspaero
                and all(
                    (task.payload.get("inputs") or {}).get(key) == value
                    for key, value in capture.model_dump().items()
                )
            ]
        rows = []
        for task in tasks:
            try:
                _, record = (
                    self.exact_result(task)
                    if task.status == TaskStatus.succeeded
                    else (None, None)
                )
            except ScopeError:
                record = None
            provenance_bound = bool(record) and self.isolated_record(task, record)
            config_verified = provenance_bound and self.effective_config_verified(
                record
            )
            pitch = (
                pitch_slope(record, snapshot_bound=provenance_bound) if record else None
            )
            cases = [_case(item) for item in record["cases"]] if record else []
            quality = (
                sweep_quality(cases, snapshot_bound=config_verified) if cases else None
            )
            if args.required_metric == "pitch_slope" and (
                not pitch
                or pitch["status"] != "available"
                or _sweep_consistency(cases)[0] is False
            ):
                continue
            rows.append(
                {
                    "run_id": task.id,
                    "status": task.status.value,
                    "angles": (record or {}).get("inputs", {}).get("conditions")
                    or task.payload.get("alpha_npts"),
                    "provenance": (record or {}).get("provenance"),
                    "has_cases": bool(cases),
                    "case_count": len(cases),
                    "effective_config_verified": config_verified,
                    "quality": quality["grade"] if quality else None,
                    "pitch_slope_available": bool(
                        pitch and pitch["status"] == "available"
                    ),
                }
            )
            if len(rows) >= args.limit:
                break
        if args.required_metric is None:
            native = [
                artifact for artifact in self.state.database.list_artifacts(self.project_id)
                if artifact.type == "native_analysis_json"
            ]
            native.sort(key=lambda artifact: artifact.created_at, reverse=True)
            if args.model_ref is not None and native:
                model, _ = self.current_model(args.model_ref)
                capture = self.call_browser(
                    "engineering_analysis_snapshot",
                    {"identity": model.identity.model_dump()},
                    AnalysisCapture,
                )
                native = [
                    artifact for artifact in native
                    if (artifact.metadata or {}).get("snapshot_sha256") == capture.snapshot_sha256
                ]
            for artifact in native:
                if len(rows) >= args.limit:
                    break
                metadata = artifact.metadata or {}
                rows.append({
                    "run_id": artifact.id,
                    "kind": "native_analysis",
                    "status": "succeeded",
                    "analysis": metadata.get("analysis"),
                    "snapshot_sha256": metadata.get("snapshot_sha256"),
                    "artifact_ref": artifact.id,
                    "quality": "native_analysis_receipt",
                    "has_cases": False,
                    "case_count": 0,
                    "next_action": "Read the artifact with artifact_get and a dotted query; do not rerun the solver.",
                })
        return _result(
            f"{len(rows)} matching sweep/native runs",
            {
                "runs": rows,
                "next_action": "read_matching_run" if rows else "submit_new_sweep",
            },
        )

    def get_run(self, args: RunGet) -> ToolResult:
        artifact = self.state.database.get_artifact(args.run_id)
        if artifact is not None and artifact.project_id == self.project_id and artifact.type == "native_analysis_json":
            metadata = artifact.metadata or {}
            return _result(
                "Native analysis artifact",
                {
                    "run_id": artifact.id,
                    "kind": "native_analysis",
                    "analysis": metadata.get("analysis"),
                    "snapshot_sha256": metadata.get("snapshot_sha256"),
                    "artifact_ref": artifact.id,
                    "quality": "native_analysis_receipt",
                    "next_action": "Read the artifact with artifact_get and a dotted query; do not rerun the solver.",
                },
            )
        task = self.sweep_task(args.run_id)
        deadline = time.monotonic() + args.wait_seconds
        cancel = getattr(self.runtime, "current_cancel", lambda: None)()
        while (
            task.status in (TaskStatus.queued, TaskStatus.running)
            and time.monotonic() < deadline
        ):
            delay = min(0.4, max(0, deadline - time.monotonic()))
            if cancel is None:
                time.sleep(delay)
            elif cancel.wait(delay):
                break
            task = self.sweep_task(args.run_id)
        include = set(args.include or ("inputs", "metrics", "cases"))
        artifact, record = (
            self.exact_result(task) if include or args.cursor else (None, None)
        )
        cases = [_case(item) for item in record["cases"]] if record is not None else []
        verified = self.isolated_record(
            task, record
        ) and self.effective_config_verified(record)
        quality = sweep_quality(cases, snapshot_bound=verified)
        inputs = (
            self.run_inputs(task, record)
            if record is not None
            else (task.payload.get("inputs") or {})
        )
        candidate_ref = inputs.get("candidate_ref")
        design_binding: dict[str, Any] = {
            "candidate_ref": candidate_ref,
            "live_model": not candidate_ref,
            "role": "live_model" if not candidate_ref else None,
        }
        if not candidate_ref:
            design_binding.update(
                {"kind": "live_model", "model_name": inputs.get("model_name")}
            )
        if candidate_ref:
            candidate = self.state.database.get_artifact(str(candidate_ref))
            if candidate is not None and candidate.project_id == self.project_id:
                derived_from = (candidate.metadata or {}).get("derived_from")
                root = candidate
                seen: set[str] = set()
                while (
                    isinstance((root.metadata or {}).get("derived_from"), str)
                    and root.id not in seen
                ):
                    seen.add(root.id)
                    parent = self.state.database.get_artifact(
                        str(root.metadata["derived_from"])
                    )
                    if parent is None or parent.project_id != self.project_id:
                        break
                    root = parent
                explicit = (candidate.metadata or {}).get("role")
                role = (
                    explicit
                    if explicit in {"baseline", "improvement"}
                    else (
                        "baseline"
                        if candidate.type == "design_base_vsp3"
                        else "improvement"
                    )
                )
                design_binding.update(
                    {
                        "candidate_label": (candidate.metadata or {}).get("label")
                        or (candidate.metadata or {}).get("model_name"),
                        "derived_from": derived_from,
                        "role": role,
                        "kind": "baseline"
                        if candidate.type == "design_base_vsp3"
                        else "candidate",
                        "lineage_root_ref": root.id,
                        "candidate_snapshot_sha256": candidate.content_hash,
                        "snapshot_matches": candidate.content_hash
                        == inputs.get("snapshot_sha256"),
                    }
                )
        data: dict[str, Any] = {
            "run_id": task.id,
            "run_status": task.status.value,
            "progress": task.progress,
            "stage": task.current_node,
            "terminal": task.status in TERMINAL_TASK_STATUSES,
            "cancellation_requested": task.cancellation_requested,
            "failure": {
                "message": str(
                    (getattr(task, "error", None) or {}).get(
                        "message", "Analysis failed"
                    )
                )[:500]
            }
            if task.status == TaskStatus.failed
            else None,
            "source": PROVENANCE
            if self.isolated_record(task, record)
            else "legacy_task"
            if task.task_type == TaskType.vspaero
            else "isolated_browser_job",
            "design_binding": design_binding,
        }
        if "inputs" in include:
            data["inputs"] = inputs
        if "metrics" in include:
            reference = (record or {}).get("reference")
            data["metrics"] = (
                {
                    "recorded_case_count": len(cases),
                    "pitch_slope": (
                        {"status": "insufficient", "reason": "physical_screen_failed"}
                        if quality["grade"] == "unusable"
                        else pitch_slope(
                            record, snapshot_bound=self.isolated_record(task, record)
                        )
                    ),
                    "recorded_converged_count": sum(
                        c["recorded_converged"] is True for c in cases
                    ),
                    "unknown_convergence_count": sum(
                        c["recorded_converged"] is None for c in cases
                    ),
                    "verified_best_ld": self.best_case(cases)
                    if quality["grade"] == "verified"
                    else None,
                    "recorded_reference": {
                        k: _finite(reference.get(k))
                        for k in (
                            "sref",
                            "bref",
                            "cref",
                            "xcg",
                            "ycg",
                            "zcg",
                            "solver_area",
                        )
                        if k in reference
                    }
                    if isinstance(reference, dict)
                    else None,
                    "reference_is_verified_effective_config": verified,
                    "recorded_fields": {
                        "alpha": "Alpha (deg reported by VSPAERO)",
                        "cl": "CLtot",
                        "cd": "CDtot",
                        "cmy": "CMytot about the recorded reference center",
                        "ld": "L/D",
                    },
                    "convergence_basis": f"Final log10(max residual) ≤ {MAX_LOG10_RESIDUAL:g}."
                    if self.isolated_record(task, record)
                    else "Legacy runner flags (log10 residual threshold or plateau/stable CL heuristic); not a strict threshold guarantee.",
                }
                if artifact
                else None
            )
        # A sweep on its own does not advance a design: name the comparison the caller
        # should make next, so an optimisation round cannot stall after the solve.
        candidate_ref = (task.payload.get("inputs") or {}).get("candidate_ref")
        if candidate_ref and task.status == TaskStatus.succeeded:
            try:
                artifacts = {
                    item.id: item
                    for item in self.state.database.list_artifacts(self.project_id)
                    if item.project_id == self.project_id
                }
            except Exception:  # noqa: BLE001 - the hint is optional
                artifacts = {}
            current = artifacts.get(str(candidate_ref))
            previous = (current.metadata or {}).get("derived_from") if current else None
            if not previous:
                # Rounds that build a fresh candidate leave no lineage, so fall back to the
                # most recent other candidate: it is still the version to compare against.
                others = [
                    item
                    for item in artifacts.values()
                    if item.type == "design_candidate_vsp3"
                    and item.id != str(candidate_ref)
                ]
                others.sort(key=lambda item: item.created_at, reverse=True)
                previous = others[0].id if others else None
            if previous:
                data["next_step"] = {
                    "compare_with": previous,
                    "call": f"design_candidate_compare(candidate_a='{previous}', candidate_b='{candidate_ref}')",
                    "why": "Inspect the geometry changes first. For aerodynamic deltas, pass run_a and run_b for comparable sweeps and specify the objective point.",
                }
            data["save_hint"] = (
                f"workspace_save_candidate(candidate_ref='{candidate_ref}', "
                "path='<project>/v<n>.vsp3') keeps the version you just measured."
            )
        if "artifacts" in include:
            data["artifacts"] = [_descriptor(artifact)] if artifact else []
        if args.cursor is not None and ("cases" not in include or artifact is None):
            raise ScopeError(
                "INVALID_CURSOR",
                "That cursor does not belong to the requested run/cases view.",
                "Read the run with include=['cases'] and use its next_cursor.",
            )
        if include and (record is not None or task.status == TaskStatus.succeeded):
            data["quality"] = quality
        if cases:
            data["cl_by_alpha"] = [
                {
                    "alpha": case["alpha"],
                    "cl": case["cl"],
                    "cd": case["cd"],
                    "ld": case["ld"],
                    "residual": case["residual"],
                    "converged": case["recorded_converged"],
                }
                for case in cases[:41]
            ]
            data["cl_by_alpha_truncated"] = len(cases) > 41
            data["cl_near_zero"] = next(
                (
                    row
                    for row in data["cl_by_alpha"]
                    if row["alpha"] is not None and abs(row["alpha"]) < 0.51
                ),
                None,
            )
            ranked = [case for case in cases if case["ld"] is not None]
            best = max(ranked, key=lambda case: case["ld"]) if ranked else None
            data["best_ld"] = (
                None
                if best is None
                else {
                    **best,
                    "converged_screen": best["recorded_converged"] is True,
                    "note": "Ranked from the sampled points; see residual and reference before quoting.",
                }
            )
        if "cases" in include:
            index = 0
            if args.cursor is not None:
                key, sep, offset = args.cursor.rpartition(":")
                if (
                    not sep
                    or not artifact
                    or key != artifact.content_hash
                    or not offset.isascii()
                    or not offset.isdecimal()
                    or int(offset) >= len(cases)
                    or int(offset) % _PAGE_SIZE != 0
                    or int(offset) == 0
                ):
                    raise ScopeError(
                        "INVALID_CURSOR",
                        "That cursor is not valid for this result snapshot.",
                        "Read the run's cases again without a cursor.",
                    )
                index = int(offset)
            end = index + _PAGE_SIZE
            data.update(
                cases=cases[index:end],
                next_cursor=f"{artifact.content_hash}:{end}"
                if artifact and end < len(cases)
                else None,
            )
        return _result(f"Analysis {task.id}: {task.status.value}", data)

    def cancel(self, args: RunRef) -> ToolResult:
        def stop_state(status: TaskStatus, requested: bool) -> str:
            if status == TaskStatus.cancelled:
                # An isolated job has its own confirmed terminal state; the legacy
                # runner only reports flags, so its solver stop stays unknown.
                return (
                    "confirmed"
                    if task.task_type == TaskType.isolated_vspaero
                    else "unknown"
                )
            return "requested" if requested else "not_requested"

        task = self.sweep_task(args.run_id)
        data = {
            "run_id": task.id,
            "run_status": task.status.value,
            "cancellation_requested": task.cancellation_requested,
            "solver_stop": stop_state(task.status, task.cancellation_requested),
            "solver_stopped": True
            if task.task_type == TaskType.isolated_vspaero
            and task.status == TaskStatus.cancelled
            else None,
        }
        if (
            task.status not in (TaskStatus.queued, TaskStatus.running)
            or task.cancellation_requested
        ):
            return _result("No new cancellation request was made", data)
        try:
            updated = self.state.runner.cancel(task.id)
        except Exception as error:
            raise ScopeError(
                "OUTCOME_UNKNOWN",
                "The cancellation request could not be confirmed.",
                "Query analysis_get_run before retrying cancellation.",
                effect="unknown",
                run_id=task.id,
            ) from error
        if updated is None or updated.project_id != self.project_id:
            raise ScopeError(
                "OUTCOME_UNKNOWN",
                "The job could not be read back after requesting cancellation.",
                "Query analysis_get_run before retrying cancellation.",
                effect="unknown",
                run_id=task.id,
            )
        data.update(
            run_status=updated.status.value,
            cancellation_requested=updated.cancellation_requested,
            solver_stop=stop_state(updated.status, updated.cancellation_requested),
        )
        if not updated.cancellation_requested:
            return _result(
                "No cancellation request was confirmed; read the run's status", data
            )
        return _result(
            "Task cancellation requested; read the task status for confirmation",
            data,
            effect="queued",
        )
