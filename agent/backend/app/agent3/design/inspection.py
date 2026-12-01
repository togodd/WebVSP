"""Inspection operations for design tools."""

from __future__ import annotations


from app.agent3.engineering_tools import (
    BrowserModel,
    ScopeError,
    _bind_model,
    _result,
)

from app.agent3.isolated_jobs import compatible_sweep

from app.agent3.models import ToolResult

from app.agent3.run_audit import solver_audit_origin


from app.domain.schemas import TaskType


from app.agent3.design.contracts import (
    _BASE_TYPE,
    _CANDIDATE_TYPE,
    reference_check,
    CandidateRef,
    InspectCandidate,
    InspectionReceipt,
    _ANALYSIS_READBACK_KEYS,
    AnalyzeCandidate,
    SolverBuild,
    AnalysisReceipt,
    PreviewReceipt,
    ApplyReceipt,
    _invalid_host,
)


class InspectionTools:
    def inspect(self, args: InspectCandidate) -> ToolResult:
        item = self.project_snapshot(args.candidate_ref)
        reply: InspectionReceipt = self.browser(
            "candidate_inspect",
            {
                **self.payload(item),
                "model_name": self.snapshot_label(item),
                "query": args.model_dump(exclude={"candidate_ref"}, exclude_none=True),
            },
            InspectionReceipt,
        )
        if args.geometry_ids is not None:
            if reply.parts is None or reply.snapshot_sha256 != item.content_hash:
                raise _invalid_host(detail="batch read returned no parts")
            returned = [part.geometry.id for part in reply.parts]
            if not set(returned) <= set(args.geometry_ids):
                raise _invalid_host(
                    detail="batch read returned parts that were not requested"
                )
            missing = [
                identifier
                for identifier in args.geometry_ids
                if identifier not in returned
            ]
            return _result(
                f"Read {len(reply.parts)} of {len(args.geometry_ids)} parts in one call",
                {
                    "candidate_ref": item.id,
                    "snapshot_sha256": reply.snapshot_sha256,
                    "parts": [
                        part.model_dump(exclude_none=True) for part in reply.parts
                    ],
                    **({"missing": missing} if missing else {}),
                },
            )
        end = args.offset + args.limit
        expected_next = end if end < reply.total else None
        if (
            reply.snapshot_sha256 != item.content_hash
            or reply.next_offset != expected_next
            or (reply.analysis_settings is not None) != args.include_analysis_settings
            or (
                reply.analysis_settings is not None
                and {p.name for p in reply.analysis_settings} != _ANALYSIS_READBACK_KEYS
            )
        ):
            raise _invalid_host()
        expected_length = min(args.limit, max(reply.total - args.offset, 0))
        if args.container_id is not None or args.container_name is not None:
            if (not reply.container_id or reply.parameters is None or len(reply.parameters) != expected_length
                    or (args.container_id and reply.container_id != args.container_id)
                    or (args.container_name and reply.container_name != args.container_name)
                    or any(p.container != reply.container_id for p in reply.parameters)):
                raise _invalid_host(detail="Native container inspection scope mismatch")
            return _result("Read isolated native container parameters", {
                **reply.model_dump(exclude_none=True), "candidate_ref": item.id,
                "parameters": [{**p.model_dump(), "parameter_ref": p.id} for p in reply.parameters]})
        if args.geometry_id is None:
            if (
                reply.geometries is None
                or reply.geometry is not None
                or reply.parameters is not None
                or len(reply.geometries) != expected_length
                or reply.total != item.metadata["geometry_count"]
            ):
                raise _invalid_host()
        elif (
            reply.geometry is None
            or reply.geometry.id != args.geometry_id
            or reply.geometries is not None
            or reply.parameters is None
            or len(reply.parameters) != expected_length
            or reply.surfaces is None
            or (reply.section_id is not None) != (args.section is not None)
            or (
                args.parameter_names is not None
                and args.parameter_query is None
                and not {p.name.casefold() for p in reply.parameters}
                <= {name.casefold() for name in args.parameter_names}
            )
        ):
            raise _invalid_host()
        result = reply.model_dump(exclude_none=True)
        if reply.parameters is not None:
            result["parameters"] = [
                {**parm.model_dump(), "parameter_ref": parm.id}
                for parm in reply.parameters
            ]
        return _result(
            "Read native data from the isolated candidate",
            {
                **result,
                "candidate_ref": item.id,
                "next_offset": reply.next_offset,
                "units": "Native OpenVSP values; physical units are not inferred.",
            },
        )

    def analyze(self, args: AnalyzeCandidate) -> ToolResult:
        item = self.project_snapshot(args.candidate_ref)
        if not item.metadata["geometry_count"]:
            raise ScopeError(
                "AVAILABLE_INPUT_REQUIRED",
                "The captured candidate has no geometry.",
                "Build a nonempty candidate.",
            )
        conditions = args.conditions.model_dump()
        overrides = (
            args.analysis_settings.model_dump(exclude_none=True)
            if args.analysis_settings is not None
            else {}
        )
        name = self.snapshot_label(item)
        role = self.candidate_role(item)
        design_identity = {
            "candidate_ref": item.id,
            "candidate_label": self.snapshot_label(item),
            "kind": "baseline" if item.type == _BASE_TYPE else "candidate",
            "role": role,
            "derived_from": item.metadata.get("derived_from"),
            "lineage_root_ref": self.lineage_root(item),
        }
        build: SolverBuild = self.browser("solver_build", {}, SolverBuild)
        reference_source = (
            "requested"
            if any(key in overrides for key in ("Sref", "bref", "cref"))
            else "captured_defaults"
        )
        reference_values = dict(overrides)
        if reference_source == "captured_defaults":
            try:
                inspected: InspectionReceipt = self.browser(
                    "candidate_inspect",
                    {
                        **self.payload(item),
                        "model_name": name,
                        "query": {
                            "offset": 0,
                            "limit": 1,
                            "include_analysis_settings": True,
                        },
                    },
                    InspectionReceipt,
                )
                if (
                    inspected.snapshot_sha256 == item.content_hash
                    and inspected.analysis_settings
                ):
                    defaults = {
                        p.name: p.value
                        for p in inspected.analysis_settings
                        if p.value is not None
                    }
                    reference_values = {
                        key: defaults[key]
                        for key in ("Sref", "bref", "cref")
                        if key in defaults
                    }
            except Exception:  # noqa: BLE001 - the reference note is optional, not a reason to fail analysis
                reference_values = {}
        measured_reference = reference_check(item, reference_values)
        if measured_reference is not None:
            measured_reference["source"] = reference_source
        reference_warning = None
        if (
            measured_reference is not None
            and reference_source == "captured_defaults"
            and measured_reference["status"] != "matched"
        ):
            reference_warning = (
                "Captured candidate solver references do not match its stored geometry totals. "
                "Pass analysis_settings with Sref/bref/cref and RefFlag=0 before trusting coefficients."
            )
        inputs = {
            "candidate_ref": item.id,
            "model_ref": item.metadata["model_ref"],
            "model_name": name,
            "conditions": conditions,
            "snapshot_sha256": item.content_hash,
            "solver_build": build.solver_build,
            **({"analysis_settings": overrides} if overrides else {}),
            **({"reference_check": measured_reference} if measured_reference else {}),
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
        receipt: AnalysisReceipt = self.browser(
            "candidate_analyze",
            {
                **self.payload(item),
                "conditions": conditions,
                "model_name": name,
                "solver_build": build.solver_build,
                **({"analysis_settings": overrides} if overrides else {}),
            },
            AnalysisReceipt,
        )
        if (
            receipt.snapshot_sha256 != item.content_hash
            or receipt.model_name != name
            or receipt.solver_build != build.solver_build
        ):
            self.runtime.browser_call(
                "engineering_analysis_cancel", {"job_ref": receipt.job_ref}
            )
            raise _invalid_host()
        try:
            task = self.state.runner.submit(
                project_id=self.project_id,
                task_type=TaskType.isolated_vspaero,
                payload={
                    "mode": "sweep",
                    "job_ref": receipt.job_ref,
                    "inputs": inputs,
                    "browser_session_id": self.runtime._browser_session,
                    "agent_run_id": self.runtime._browser_run,
                    **(
                        {"audit_origin": origin}
                        if (origin := solver_audit_origin())
                        else {}
                    ),
                },
            )
        except Exception:
            self.runtime.browser_call(
                "engineering_analysis_cancel", {"job_ref": receipt.job_ref}
            )
            raise
        return _result(
            "Started VSPAERO against the exact frozen snapshot",
            {
                "run_id": task.id,
                "task_id": task.id,
                "run_status": task.status.value,
                "inputs": inputs,
                "design_identity": design_identity,
                **(
                    {"reference_check": measured_reference}
                    if measured_reference
                    else {}
                ),
                **(
                    {"reference_warning": reference_warning}
                    if reference_warning
                    else {}
                ),
                "hint": "Read the actual cases, convergence and metrics with analysis_get_run.",
            },
            effect="queued",
        )

    def preview(self, args: CandidateRef) -> ToolResult:
        item = self.project_artifact(args.candidate_ref, _CANDIDATE_TYPE)

        def live_ref() -> str:
            try:
                model = BrowserModel.model_validate(
                    self.runtime.browser_call("engineering_model_inspect", {})
                )
            except Exception as error:
                raise ScopeError(
                    "HOST_OFFLINE",
                    "The live model could not be read before preview.",
                    "Reopen this conversation in the WebVSP tab, then retry.",
                ) from error
            if model.context.sessionId != model.identity.sessionId:
                raise ScopeError(
                    "INVALID_HOST_RESPONSE",
                    "The browser returned inconsistent model identity.",
                    "Read the current browser model again.",
                )
            return _bind_model(self.project_id, model.identity)

        before_ref = live_ref()
        shown: PreviewReceipt = self.browser(
            "candidate_preview",
            {
                **self.payload(item),
                "model_name": item.metadata["label"] or ("Candidate " + item.id[:8]),
            },
            PreviewReceipt,
        )
        if shown.snapshot_sha256 != item.content_hash:
            raise _invalid_host()
        after_ref = live_ref()
        if before_ref != after_ref:
            raise ScopeError(
                "LIVE_MODEL_CHANGED",
                "The candidate preview replaced the live model.",
                "Reopen the original model and retry the read-only preview.",
                effect="unknown",
            )
        return _result(
            "Opened a read-only preview of the native candidate in this browser; the live model is unchanged",
            {
                **shown.model_dump(),
                "candidate_ref": item.id,
                "model_ref": before_ref,
                "live_model_unchanged": True,
            },
        )

    def apply(self, args: CandidateRef) -> ToolResult:
        item = self.project_artifact(args.candidate_ref, _CANDIDATE_TYPE)
        base = self.project_artifact(item.metadata["base_ref"], _BASE_TYPE)
        if base.metadata.get("source") == "blank":
            receipt: ApplyReceipt = self.browser(
                "candidate_apply_new_model",
                {
                    **self.payload(item),
                    "model_name": item.metadata.get("label")
                    or item.metadata["model_name"],
                },
                ApplyReceipt,
                mutates=True,
            )
            if (
                receipt.identity.sessionId != self.runtime._browser_session
                or receipt.context.sessionId != self.runtime._browser_session
                or receipt.geometry_count != item.metadata["geometry_count"]
                or not getattr(receipt, "replaced_live_model", False)
            ):
                raise _invalid_host("unknown")
            return _result(
                "Created the approved design as a new model in the tab, as an unsaved edit; the previous model was replaced",
                {
                    "candidate_ref": item.id,
                    "snapshot_sha256": item.content_hash,
                    "source": "blank",
                    "engine_context": receipt.context.model_dump(),
                    "replaced_live_model": True,
                    "model_ref": _bind_model(self.project_id, receipt.identity),
                    "geometry_count": receipt.geometry_count,
                    "design_identity": self.candidate_summary(item),
                },
                effect="committed",
            )
        if base.metadata["identity"]["sessionId"] != getattr(
            self.runtime, "_browser_session", None
        ):
            raise ScopeError(
                "STALE_MODEL",
                "Candidate base is from a different browser session.",
                "Capture a fresh base for the current model and rebuild the candidate.",
            )
        receipt: ApplyReceipt = self.browser(
            "candidate_apply",
            {
                **self.payload(item),
                "base": self.payload(base),
                "identity": base.metadata["identity"],
                "base_revision": base.metadata["base_revision"],
            },
            ApplyReceipt,
            mutates=True,
        )
        if (
            receipt.identity.sessionId != self.runtime._browser_session
            or receipt.context.sessionId != self.runtime._browser_session
            or receipt.identity.modelEpoch == base.metadata["identity"]["modelEpoch"]
            or receipt.context.engineRevision <= base.metadata["base_revision"]
            or receipt.geometry_count != item.metadata["geometry_count"]
        ):
            raise _invalid_host("unknown")
        return _result(
            "Applied the approved candidate to the live model as an unsaved edit",
            {
                "candidate_ref": item.id,
                "snapshot_sha256": item.content_hash,
                "engine_context": receipt.context.model_dump(),
                "model_ref": _bind_model(self.project_id, receipt.identity),
                "geometry_count": receipt.geometry_count,
                "design_identity": self.candidate_summary(item),
            },
            effect="committed",
        )
