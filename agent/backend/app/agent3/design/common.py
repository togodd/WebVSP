"""Shared typed primitives, result helpers, and sweep screening for design tools."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.agent3.models import ToolResult
from app.domain.schemas import Artifact

Identifier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]
Number = Annotated[float, Field(allow_inf_nan=False)]
GeometryField = Literal["dimensions", "sections", "parameters", "constraints"]
_MAX_TEXT_BYTES = 2 * 1024 * 1024

_ROUTE_ERRORS = {
    "STALE_MODEL": "Retry with snapshot_ref='live' to recapture the current browser model and geometry IDs.",
    "STALE_BASE": "Read the current model again and resubmit against the new snapshot.",
    "AVAILABLE_INPUT_REQUIRED": "Make sure the browser model has geometry before submitting analysis.",
    "GEOMETRY_NOT_FOUND": "Inspect the snapshot geometries via run_python(runtime='vsp', snapshot_ref=...) and select an existing geometry ID.",
    "CROSS_SECTION_NOT_FOUND": "Check the valid cross-section indices on the geometry via run_python(runtime='vsp', snapshot_ref=...). Do not repeat the same arguments.",
    "QUERY_LIMIT": "Use explicit station coordinates or a narrower read; the engine did not scan the entire requested scope.",
    "SESSION_CLOSED": "Reconnect the project's browser and read the model again.",
    "HOST_OFFLINE": "Reconnect the project's browser and read the model again.",
    "BROWSER_UNAVAILABLE": "This run has no live browser tab; use isolated native tools (run_python, vsp_render, vsp_analyze, fs_write).",
    "NATIVE_WORKER_UNAVAILABLE": "The native OpenVSP sidecar is unreachable; check the sidecar service or reconnect a browser tab.",
    "INVALID_ARGUMENT": "Check the requested geometry and section IDs.",
    "INVALID_HOST_RESPONSE": "Read the target again and check the connected browser's engineering adapter version.",
    "UNSUPPORTED_OPERATION": "Choose a browser-supported read.",
    "UNSUPPORTED_BRIDGE": "Update the WebVSP page and engine together to enable batched reads.",
    "HOST_TIMEOUT": "The live browser read timed out. Wait for the page/model load to finish; retry once, narrowing the read if the tool accepts parameters.",
    "BROWSER_TOOL_FAILED": "The browser did not complete the read. Reconnect and retry; change the scope instead of repeating the identical call.",
    "ENGINE_ERROR": "Read the model again or inspect it directly in the browser.",
}


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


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
        raise ValueError(
            "Use equal endpoints for one point or increasing endpoints for multiple points."
        )


class ScopeError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        next_action: str,
        *,
        retryable: bool = False,
        effect: str = "no_change",
        **details: Any,
    ):
        super().__init__(message)
        self.code, self.next_action = code, next_action
        self.retryable, self.effect, self.details = retryable, effect, details


def _result(
    summary: str, data: dict[str, Any], effect: str = "no_change"
) -> ToolResult:
    return ToolResult(
        call_id="",
        ok=True,
        summary=summary,
        data={"status": "ok", "effect_state": effect, **data},
    )


def _failure(error: ScopeError) -> ToolResult:
    return ToolResult(
        call_id="",
        ok=False,
        error=f"{error.code}: {error}",
        data={
            "status": "error",
            "code": error.code,
            "stage": error.details.get("stage", "transport"),
            "retryable": error.retryable,
            "effect_state": error.effect,
            "next_action": error.next_action,
            "error": {
                "code": error.code,
                "retryable": error.retryable,
                "next_action": error.next_action,
            },
            **error.details,
        },
    )


def _bind_model(project_id: str, identity: Any) -> str:
    key = json.dumps(
        [project_id, identity.sessionId, identity.modelEpoch], ensure_ascii=False
    )
    return "model_" + hashlib.sha256(key.encode("utf-8")).hexdigest()


def _descriptor(artifact: Artifact) -> dict[str, Any]:
    return {
        "artifact_ref": artifact.id,
        "type": artifact.type,
        "sha256": artifact.content_hash,
        "size_bytes": artifact.size_bytes,
    }


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _sweep_consistency(cases: list[dict[str, Any]]) -> tuple[bool | None, list[str]]:
    """Screen contradictions independently of residuals; None means insufficient data."""
    problems: list[str] = []
    missing: list[str] = []
    points = [
        tuple(_finite(case.get(key)) for key in ("alpha", "cl", "cd")) for case in cases
    ]
    if any(cd is not None and cd <= 0 for _, _, cd in points):
        problems.append("drag coefficient is zero or negative, which is not physical")
    if len(points) < 3:
        missing.append("fewer than three points, so no trend can be checked")
    if any(None in point for point in points):
        missing.append("some cases are missing finite alpha, lift, or drag")
    if not missing:
        ordered = sorted(points)
        if len({point[0] for point in ordered}) != len(ordered):
            problems.append("repeated angles cannot establish a lift trend")
        elif any(b[1] <= a[1] for a, b in zip(ordered, ordered[1:], strict=False)):
            problems.append(
                "lift does not rise with angle within the attached-flow sweep assumption"
            )
        if max(cl for _, cl, _ in points) - min(cl for _, cl, _ in points) <= 1e-6:
            problems.append(
                "lift coefficient never changes, so the sweep carries no signal"
            )
    return (False if problems else None if missing else True), problems + missing


def sweep_quality(
    cases: list[dict[str, Any]], *, snapshot_bound: bool
) -> dict[str, Any]:
    coherent, problems = _sweep_consistency(cases)
    flags = [case["recorded_converged"] for case in cases]
    all_converged = (
        False
        if False in flags
        else True
        if flags and all(flag is True for flag in flags)
        else None
    )
    if not snapshot_bound:
        grade, note = (
            "unverified",
            "Provenance or effective inputs are not verified; report as historical.",
        )
    elif coherent is False:
        grade, note = (
            "unusable",
            "Physical screening failed, regardless of the solver residual.",
        )
    elif coherent is None:
        grade, note = (
            "sampled",
            "Insufficient samples or data for a physical trend; report recorded values only.",
        )
    elif all_converged is True:
        grade, note = (
            "verified",
            "Snapshot, residual and physical screens passed. This does not establish mission compliance or physical validation.",
        )
    else:
        grade, note = (
            "consistent",
            "Physical screen passed, but convergence did not. Report trends with residuals, not verified improvements.",
        )
    return {
        "grade": grade,
        "snapshot_bound": snapshot_bound,
        "all_cases_converged": all_converged,
        "residual_screen_passed": all_converged,
        "physically_consistent": coherent,
        "inconsistencies": problems or None,
        "note": note,
    }


def _case(source: Any) -> dict[str, Any]:
    item = source if isinstance(source, dict) else {}
    fields = {
        name: _finite(item.get(name))
        for name in ("alpha", "mach", "cl", "cd", "cmy", "ld", "residual")
    }
    return {
        **fields,
        "recorded_converged": item.get("converged")
        if type(item.get("converged")) is bool
        else None,
    }
