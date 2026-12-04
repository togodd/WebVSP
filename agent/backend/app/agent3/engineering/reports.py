"""Reports operations for engineering tools."""

from __future__ import annotations


import html

import json

import re


from typing import Any

from uuid import uuid4


from app.agent3.isolated_jobs import MAX_LOG10_RESIDUAL


from app.agent3.models import ToolResult


from app.domain.schemas import Artifact


from app.agent3.engineering.contracts import (
    _MAX_TEXT_BYTES,
    GeometryInspect,
    GeometrySubject,
    ParameterCheck,
    CountCheck,
    EvidenceVerify,
    ReportBuild,
    ArtifactRange,
    ArtifactGet,
    ScopeError,
    _result,
    _descriptor,
    sweep_quality,
    _case,
)

_JSON_PATH = re.compile(r"[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*|\[\d+\])*$")


def _json_path(document: Any, query: str) -> Any:
    """A deliberately small dotted path; no eval, filters or wildcards."""
    # Accept both the documented `items[0]` and the common `items.0` spelling.
    query = re.sub(r"\.(\d+)(?=\.|$)", r"[\1]", query)
    if not _JSON_PATH.fullmatch(query):
        raise ScopeError(
            "INVALID_QUERY",
            "Use a dotted JSON path with optional array indices.",
            "Example: data.stability[0].fields.CL_Total",
        )
    value = document
    for token in re.findall(r"([A-Za-z_][\w-]*)|\[(\d+)\]", query):
        name, index = token
        if name:
            if not isinstance(value, dict) or name not in value:
                raise ScopeError("INVALID_QUERY", f"JSON path not found: {name}", "Inspect the artifact's top-level keys first.")
            value = value[name]
        else:
            position = int(index)
            if not isinstance(value, list) or position >= len(value):
                raise ScopeError("INVALID_QUERY", f"JSON array index not found: [{position}]", "Request an index inside the returned array.")
            value = value[position]
    return value


class ReportsTools:
    def verify(self, args: EvidenceVerify) -> ToolResult:
        subject = args.subject
        outcomes: list[dict[str, Any]] = []
        refs: list[str] = []
        if isinstance(subject, GeometrySubject):
            refs = list(
                dict.fromkeys(
                    check.parameter_ref
                    for check in args.checks
                    if isinstance(check, ParameterCheck)
                )
            )
            read, section_id = self.read_geometry(
                GeometryInspect(
                    model_ref=subject.model_ref,
                    geometry_id=subject.geometry_id,
                    section_id=subject.section_id,
                    include=["parameters"],
                ),
                refs,
            )
            parameters = {p.id: p for p in read.parameters or []}
            for check in args.checks:
                assert isinstance(check, ParameterCheck)
                p = parameters.get(check.parameter_ref)
                if p is None or p.value is None or check.unit != "native":
                    verdict, basis = (
                        "insufficient",
                        "No matching finite readback, or the comparison was not explicitly in native units. Physical units are unknown.",
                    )
                else:
                    verdict = (
                        "pass"
                        if abs(p.value - check.expected) <= check.tolerance
                        else "fail"
                    )
                    basis = "Current identity-scoped browser parameter readback in native values only."
                outcomes.append(
                    {
                        "check": check.model_dump(),
                        "verdict": verdict,
                        "basis": basis,
                        "actual_native_value": p.value if p is not None else None,
                        "source": {
                            "engine_context": read.context.model_dump(),
                            "geometry_id": read.geometry.id,
                            "parameter_ref": p.id if p else None,
                            "section_id": section_id,
                        },
                    }
                )
        else:
            task = self.sweep_task(subject.run_id)
            artifact, record = self.exact_result(task)
            cases = (
                [_case(item) for item in record["cases"]] if record is not None else []
            )
            bound = self.isolated_record(
                task, record
            ) and self.effective_config_verified(record)
            if artifact:
                refs.append(artifact.id)
            for check in args.checks:
                actual = None
                if check.kind == "results_present" and cases:
                    actual, verdict, basis = (
                        len(cases),
                        "pass",
                        "A completed task has an explicit sweep record. This verifies presence only.",
                    )
                elif isinstance(check, CountCheck) and cases:
                    actual = sum(c["recorded_converged"] is True for c in cases)
                    unknown = sum(c["recorded_converged"] is None for c in cases)
                    verdict = (
                        "pass"
                        if actual >= check.minimum
                        else "insufficient"
                        if actual + unknown >= check.minimum
                        else "fail"
                    )
                    basis = "Count of legacy runner convergence flags only; this does not verify convergence independently."
                elif check.kind == "frozen_inputs" and bound:
                    actual, verdict, basis = (
                        record["inputs"]["snapshot_sha256"],
                        "pass",
                        "The isolated run matched the captured model digest, effective solver settings and reference.",
                    )
                elif check.kind == "best_ld" and bound:
                    quality = sweep_quality(cases, snapshot_bound=True)
                    actual = (
                        self.best_case(cases)
                        if quality["grade"] == "verified"
                        else None
                    )
                    verdict = (
                        "pass"
                        if actual
                        else "fail"
                        if quality["grade"] == "unusable"
                        else "insufficient"
                    )
                    basis = quality["note"]
                elif check.kind in ("frozen_inputs", "best_ld"):
                    verdict, basis = (
                        "insufficient",
                        (
                            "The run lacks an identified snapshot, effective solver settings, or a complete reference; "
                            "provenance alone is not verification."
                        ),
                    )
                else:
                    verdict, basis = (
                        "insufficient",
                        "The requested task has no completed, attributable sweep cases yet.",
                    )
                outcomes.append(
                    {
                        "check": check.model_dump(),
                        "verdict": verdict,
                        "basis": basis,
                        "actual": actual,
                        "source": {
                            "run_id": task.id,
                            "artifact_ref": artifact.id if artifact else None,
                        },
                    }
                )
        return _result(
            f"Checked {len(outcomes)} evidence items",
            {
                "subject": subject.model_dump(),
                "checks": outcomes,
                "evidence_refs": refs,
                "all_checks_pass": all(
                    check["verdict"] == "pass" for check in outcomes
                ),
            },
        )

    def get_artifact(self, ref: str) -> Artifact:
        artifact = self.state.database.get_artifact(ref)
        if artifact is None or artifact.project_id != self.project_id:
            raise ScopeError(
                "ARTIFACT_NOT_FOUND",
                "That artifact is not available in this project.",
                "Use an artifact reference returned for this project.",
            )
        return artifact

    def build_report(self, args: ReportBuild) -> ToolResult:
        included: list[dict[str, Any]] = []
        missing: list[dict[str, str]] = []
        evidence: list[dict[str, Any]] = []
        for ref in dict.fromkeys(args.evidence_refs):
            try:
                artifact = self.get_artifact(ref)
                if (
                    artifact.type != "aero_result"
                    or artifact.metadata.get("mode") != "sweep"
                ):
                    raise ScopeError(
                        "UNSUPPORTED_EVIDENCE",
                        "Only stored sweep evidence is supported in this report.",
                        "",
                    )
                task_id = artifact.metadata.get("task_id")
                if not isinstance(task_id, str):
                    raise ScopeError(
                        "INVALID_EVIDENCE",
                        "This artifact does not identify its producing task.",
                        "",
                    )
                task = self.sweep_task(task_id)
                scoped, record = self.exact_result(task)
                if (
                    scoped is None
                    or scoped.id != ref
                    or record is None
                    or not record["cases"]
                ):
                    raise ScopeError(
                        "INVALID_EVIDENCE",
                        "That artifact is not a completed sweep record for its declared task.",
                        "",
                    )
            except ScopeError as error:
                missing.append(
                    {"evidence_ref": ref, "code": error.code, "reason": str(error)}
                )
                continue
            included.append({**_descriptor(artifact), "run_id": task_id})
            observations = [_case(item) for item in record["cases"]]
            provenance_bound = self.isolated_record(task, record)
            verified_input = provenance_bound and self.effective_config_verified(record)
            quality = sweep_quality(observations, snapshot_bound=verified_input)
            evidence.append(
                {
                    "source": _descriptor(artifact),
                    "run_id": task_id,
                    "inputs": self.run_inputs(task, record),
                    "recorded_case_count": len(observations),
                    "snapshot_verified": provenance_bound,
                    "effective_config_verified": verified_input,
                    "quality": quality,
                    "convergence_threshold": MAX_LOG10_RESIDUAL
                    if verified_input
                    else None,
                    "best_eligible_case": self.best_case(observations)
                    if quality["grade"] == "verified"
                    else None,
                    "recorded_cases": observations[:41],
                    "cases_truncated": len(observations) > 41,
                }
            )
        if not included:
            raise ScopeError(
                "AVAILABLE_EVIDENCE_REQUIRED",
                "No selected sweep evidence was available for a report.",
                "Choose an artifact reference from a completed vsp_inspect(action='run') call.",
                included=included,
                missing=missing,
            )
        report = "".join(
            (
                "<!doctype html><html><head><meta charset='utf-8'><title>WebVSP evidence report</title></head><body>",
                "<h1>Selected WebVSP sweep evidence</h1><p>Each result identifies its producing run and states whether the snapshot was verified. Reported rankings use the stated residual threshold and sampled angles.</p>",
                "<pre>",
                html.escape(
                    json.dumps(
                        {"evidence": evidence, "missing": missing},
                        ensure_ascii=False,
                        indent=2,
                    )
                ),
                "</pre></body></html>",
            )
        )
        verified = bool(evidence) and all(
            item["quality"]["grade"] == "verified" for item in evidence
        )
        artifact = self.state.artifacts.create(
            artifact_id=uuid4().hex,
            project_id=self.project_id,
            artifact_type="report_html",
            data=report.encode("utf-8"),
            metadata={
                "included": included,
                "missing": missing,
                "verified": verified,
                "scope": "explicit_evidence_refs",
            },
        )
        self.state.database.save_artifact(artifact)
        return _result(
            "Created a report from the selected sweep evidence",
            {
                **_descriptor(artifact),
                "included": included,
                "missing": missing,
                "verified": verified,
                "quality_grades": [item["quality"]["grade"] for item in evidence],
            },
            effect="committed",
        )

    def open_artifact(self, args: ArtifactGet) -> ToolResult:
        artifact = self.get_artifact(args.artifact_ref)
        data = _descriptor(artifact)
        text_types = {"report_html", "aero_result", "native_analysis_json", "native_python_json", "native_study_json", "mission_analysis_json", "pack_guidance_json", "engineering_physics_json"}
        if artifact.type not in text_types or artifact.size_bytes > _MAX_TEXT_BYTES:
            ignored_preview_request: dict[str, Any] = {}
            if args.query is not None:
                ignored_preview_request["query"] = args.query
            if args.range is not None:
                ignored_preview_request["range"] = args.range.model_dump()
            return _result(
                "Artifact metadata only; no bounded text preview is available",
                {
                    **data,
                    "preview_available": False,
                    **({"ignored_preview_request": ignored_preview_request} if ignored_preview_request else {}),
                    "warnings": [
                        "Binary, oversized or non-text artifacts expose metadata without content. "
                        "Use the project artifact interface to open the full file."
                    ],
                    "next_action": "Use the project's download or artifact-open interface for the full file.",
                },
            )
        try:
            text = self.read_bytes(artifact).decode("utf-8")
        except UnicodeError as error:
            raise ScopeError(
                "UNSUPPORTED_PREVIEW",
                "The selected artifact is not UTF-8 text.",
                "Use the project's artifact interface to open the full file.",
            ) from error
        if args.query is not None:
            try:
                document = json.loads(text)
            except json.JSONDecodeError as error:
                raise ScopeError(
                    "INVALID_QUERY",
                    "The selected artifact is not JSON.",
                    "Read it with a character range instead.",
                ) from error
            try:
                value = _json_path(document, args.query)
            except ScopeError as error:
                keys = list(document)[:40] if isinstance(document, dict) else []
                preview = text[:2000]
                return _result(
                    "Queried JSON path was not found; returned metadata and a bounded preview",
                    {
                        **data,
                        "query": args.query,
                        "query_available": False,
                        "query_error": error.code,
                        "available_top_level_keys": keys,
                        "content": preview,
                        "truncated": len(text) > len(preview),
                        "next_action": "Retry with one of available_top_level_keys or read a character range.",
                    },
                )
            text = json.dumps(value, ensure_ascii=False, default=str)
            data = {**data, "query": args.query, "query_type": type(value).__name__}
        limits = args.range or ArtifactRange(length=8000 if args.query is not None else 2000)
        start = limits.start
        if start > len(text):
            raise ScopeError(
                "INVALID_RANGE",
                "The range starts after the end of the artifact.",
                "Use an offset between zero and the reported total character count.",
                total_chars=len(text),
            )
        end = min(start + limits.length, len(text))
        return _result(
            "Read project artifact text" if args.query is None else "Read project artifact JSON path",
            {
                **data,
                "content": text[start:end],
                "start": start,
                "end": end,
                "total_chars": len(text),
                "next_start": end if end < len(text) else None,
                "preview_available": True,
                "media_type": "text/html"
                if artifact.type == "report_html"
                else "application/json",
                "range": {
                    "start": start,
                    "length": limits.length,
                    "returned_chars": end - start,
                },
            },
        )
