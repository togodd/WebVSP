"""Artifact lookup and sweep HTML report builder (used by REST report endpoints)."""

from __future__ import annotations

import html
import json
from typing import Any
from uuid import uuid4

from app.agent3.convergence import STANDARD_MAX_LOG10_RESIDUAL
from app.agent3.evidence import sweep_evidence
from app.agent3.models import ToolResult
from app.domain.schemas import Artifact

from .common import (
    ScopeError,
    _case,
    _descriptor,
    _result,
    sweep_quality,
)
from .live_contracts import ReportBuild


class ReportsTools:
    def get_artifact(self, ref: str) -> Artifact:
        if ref.startswith("task_"):
            raise ScopeError(
                "ARTIFACT_NOT_FOUND",
                f"'{ref}' is an engineering task ID, not a project artifact_ref.",
                "Read project ledger outputs directly via `al.ledger.get()` inside `run_python(runtime='engineering')`.",
            )
        if ref.startswith("base_"):
            raise ScopeError(
                "ARTIFACT_NOT_FOUND",
                f"'{ref}' is a frozen base snapshot ref, not a text artifact.",
                "Inspect frozen snapshots with `run_python(runtime='vsp', snapshot_ref=...)` or `vsp_render(snapshot_ref=...)`.",
            )
        artifact = self.state.database.get_artifact(ref)
        if artifact is None or artifact.project_id != self.project_id:
            raise ScopeError(
                "ARTIFACT_NOT_FOUND",
                "That artifact is not available in this project.",
                "Use an artifact_ref returned by `vsp_analyze` or `run_python`, or list them via `al.artifacts.list()`.",
            )
        return artifact

    def build_report(
        self, args: ReportBuild, *, include_historical: bool = False
    ) -> ToolResult:
        included: list[dict[str, Any]] = []
        missing: list[dict[str, str]] = []
        evidence: list[dict[str, Any]] = []
        for ref in dict.fromkeys(args.evidence_refs):
            try:
                artifact = self.get_artifact(ref)
                receipt = sweep_evidence(
                    self.state, self.project_id, artifact, include_historical=include_historical
                )
                if receipt is None:
                    raise ScopeError(
                        "INVALID_EVIDENCE",
                        "The selected artifact has no readable sweep cases.",
                        "",
                    )
            except ScopeError as error:
                missing.append({"evidence_ref": ref, "code": error.code, "reason": str(error)})
                continue
            _, record, cases, bound = receipt
            included.append(_descriptor(artifact))
            observations = [_case(row) for row in cases]
            inputs = record.get("effective_inputs")
            verified_input = bound and bool(inputs) and bool(record.get("solver_build"))
            quality = sweep_quality(observations, snapshot_bound=verified_input)
            evidence.append({
                "source": _descriptor(artifact),
                "inputs": inputs or record.get("inputs"),
                "reference": (record.get("data") or {}).get("reference") if bound else record.get("reference"),
                "recorded_case_count": len(observations),
                "snapshot_verified": bound,
                "effective_config_verified": verified_input,
                "quality": quality,
                "convergence_threshold": STANDARD_MAX_LOG10_RESIDUAL if verified_input else None,
                "recorded_cases": observations[:41],
                "cases_truncated": len(observations) > 41,
            })
        if not included:
            raise ScopeError(
                "AVAILABLE_EVIDENCE_REQUIRED",
                "No selected sweep evidence was available for a report.",
                "Choose a sweep artifact reference from vsp_analyze.",
                included=included,
                missing=missing,
            )
        report = "".join((
            "<!doctype html><html><head><meta charset='utf-8'><title>WebVSP evidence report</title></head><body>",
            "<h1>Selected WebVSP sweep evidence</h1><p>Each result identifies its evidence artifact, snapshot verification, residual threshold and sampled angles.</p>",
            "<pre>",
            html.escape(json.dumps({"evidence": evidence, "missing": missing}, ensure_ascii=False, indent=2)),
            "</pre></body></html>",
        ))
        verified = bool(evidence) and all(item["quality"]["grade"] == "verified" for item in evidence)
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
