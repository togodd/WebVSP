"""Project-scoped model reads, isolated analysis and evidence tools for Agent 3.

The caller binds browser calls to the runtime initiating the turn. Scoped model
reads detect model replacement. Isolated solver jobs use a copy captured before
execution, and historical jobs retain their original evidence classification.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.agent3.models import ToolResult
from app.domain.schemas import Artifact


Identifier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]
Number = Annotated[float, Field(allow_inf_nan=False)]
GeometryField = Literal["dimensions", "sections", "parameters", "constraints"]
RunField = Literal["inputs", "metrics", "artifacts", "cases"]
_ROUTE_ERRORS = {
    "STALE_MODEL": "Call vsp_inspect(action=live) again and rediscover the geometry IDs.",
    "STALE_BASE": "Read the current model again and resubmit against the new snapshot.",
    "AVAILABLE_INPUT_REQUIRED": "Make sure the browser model has geometry before submitting analysis.",
    "GEOMETRY_NOT_FOUND": "Call vsp_inspect(action=live) again and select an existing geometry ID.",
    "CROSS_SECTION_NOT_FOUND": "Use section coordinates or copy the actual section_id from vsp_inspect(action=geometry, include=['sections']), not the surface id. Do not repeat the same arguments.",
    "QUERY_LIMIT": "Use explicit station coordinates or a narrower read; the engine did not scan the entire requested scope.",
    "SESSION_CLOSED": "Reconnect the project's browser and read the model again.",
    "HOST_OFFLINE": "Reconnect the project's browser and read the model again.",
    "INVALID_ARGUMENT": "Check the requested geometry and section IDs.",
    "INVALID_HOST_RESPONSE": "Read the target again and check the connected browser's engineering adapter version.",
    "UNSUPPORTED_OPERATION": "Choose a browser-supported read.",
    "UNSUPPORTED_BRIDGE": "Update the WebVSP page and engine together to enable batched reads.",
    "HOST_TIMEOUT": "The live browser read timed out. Wait for the page/model load to finish; retry once, narrowing the read if the tool accepts parameters.",
    "BROWSER_TOOL_FAILED": "The browser did not complete the read. Reconnect and retry; change the scope instead of repeating the identical call.",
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
    name: Identifier | None = Field(
        default=None, description="Case-insensitive exact name; returns all matches."
    )
    type: Identifier | None = None
    selected_only: bool = False


class ModelOpen(Strict):
    path: Identifier = Field(
        description="Workspace-relative .vsp3 path, e.g. 'rect.vsp3'. Never guess one."
    )


class ModelInspect(Strict):
    geometry_filter: GeometryFilter | None = None
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=50, ge=1, le=100)
    include: list[GeometryField | Literal["sets"]] | None = Field(
        default=None,
        max_length=4,
        description="Accepted for symmetry with geometry inspection; the live list always returns ids, hierarchy and named sets.",
    )


class StationAddress(Strict):
    surface_index: int = Field(
        ge=0, le=999, description="Zero-based native XSec surface index."
    )
    section_index: int = Field(
        ge=0,
        le=999,
        description="Zero-based native station index. On wings 0 is the root airfoil, not a panel.",
    )


class GeometryInspect(Strict):
    model_ref: Identifier | None = Field(
        default=None,
        description="Optional current model_ref; when omitted, resolve the live browser model and validate it.",
    )
    geometry_id: Identifier = Field(
        description="The target part's id from vsp_inspect(action='live').geometries."
    )
    include: list[GeometryField] = Field(
        default_factory=lambda: ["sections"],
        min_length=1,
        max_length=4,
        description="Defaults to sections and a semantic summary. Include parameters and exact parameter_names for a targeted read.",
    )
    section: StationAddress | None = Field(
        default=None,
        description="Station coordinates from the selected surface: surface_index and section_index (for the outer panel, outer_section_index). Use section OR section_id, not both.",
    )
    section_id: Identifier | None = Field(
        default=None,
        description="Alternative to section: copy the opaque station ID from sections[].xsecs or outer_section_id; not sections[].id or a numeric index.",
    )
    parameter_names: list[Identifier] | None = Field(
        default=None,
        min_length=1,
        max_length=32,
        description="Exact native names (case-insensitive). For wing-section leading-edge sweep read Sweep and Sweep_Location at the chosen station; do not use span, Sec_Sweep, or a broad geometry scan.",
    )
    parameter_query: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Case-insensitive substring search over name/group/container when the exact name is unknown. Do not combine with a broad scan when parameter_names can be used.",
    )

    @model_validator(mode="before")
    @classmethod
    def recover_explicit_station_address(cls, args: Any) -> Any:
        # Some providers serialize an explicit coordinate pair in the older ID slot.
        # Parse only the same strict, complete address; never guess an omitted index.
        if (
            isinstance(args, dict)
            and args.get("section") is None
            and isinstance(args.get("section_id"), str)
        ):
            raw = args["section_id"].strip()
            if raw.startswith("{") and len(raw) <= 160:
                try:
                    station = StationAddress.model_validate_json(raw)
                except ValidationError:
                    return args
                return {**args, "section": station, "section_id": None}
        return args

    @model_validator(mode="after")
    def one_station_selector(self) -> GeometryInspect:
        if "include" not in self.model_fields_set and (self.parameter_names or self.parameter_query):
            self.include = ["parameters"]
        if self.section is not None and self.section_id is not None:
            raise ValueError("Pass section or section_id, not both.")
        return self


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


class RunRef(Strict):
    run_id: Identifier


class RunList(Strict):
    limit: int = Field(default=5, ge=1, le=20)
    model_ref: Identifier | None = Field(
        default=None,
        description="Match the current model's exact snapshot digest before reusing results.",
    )
    required_metric: Literal["pitch_slope"] | None = Field(
        default=None,
        description="Only return completed runs with usable samples for this metric.",
    )

    @model_validator(mode="after")
    def metric_requires_current_model(self):
        if self.required_metric is not None and self.model_ref is None:
            raise ValueError(
                "Pass the current model_ref when looking for reusable metric results."
            )
        return self


class RunGet(RunRef):
    include: list[RunField] | None = Field(default=None, min_length=1, max_length=4)
    cursor: Identifier | None = None
    wait_seconds: int = Field(
        default=0,
        ge=0,
        le=20,
        description="Wait briefly for a running job before returning its current state.",
    )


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
    unit: Identifier | None = Field(
        default=None,
        description="Use 'native' only for deliberate native-value comparison; physical units are not inferred.",
    )


class RecordCheck(Strict):
    kind: Literal["results_present", "frozen_inputs", "best_ld"]


class CountCheck(Strict):
    kind: Literal["minimum_recorded_converged_cases"]
    minimum: int = Field(ge=1, le=41)


class EvidenceVerify(Strict):
    subject: Annotated[GeometrySubject | RunSubject, Field(discriminator="kind")]
    checks: list[ParameterCheck | RecordCheck | CountCheck] = Field(
        min_length=1, max_length=16
    )

    @model_validator(mode="after")
    def validate_scope(self):
        if any(
            isinstance(check, ParameterCheck)
            != isinstance(self.subject, GeometrySubject)
            for check in self.checks
        ):
            raise ValueError(
                "Choose parameter_value checks for geometry or recorded analysis checks for an analysis_run."
            )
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
    query: str | None = Field(default=None, min_length=1, max_length=200,
                              description="Optional dotted JSON path with array indices, e.g. data.stability[0].fields.CL_Total. The value is returned as bounded UTF-8 JSON.")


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


class BrowserSet(Strict):
    index: int = Field(ge=0, le=999)
    name: str
    geometry_ids: list[Identifier] = Field(default_factory=list, max_length=512)


class BrowserModel(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    fileName: str
    geometries: list[BrowserGeometry]
    selectedGeometryIds: list[Identifier]
    sets: list[BrowserSet] | None = Field(default=None, max_length=64)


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


class InspectionCst(Strict):
    upper: list[Number] = Field(min_length=2, max_length=32)
    lower: list[Number] = Field(min_length=2, max_length=32)


class InspectionAirfoil(Strict):
    surface: int = Field(ge=0)
    station: int = Field(ge=0)
    shape: int
    naca4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    CamberInputFlag: Number | None = None
    Camber: Number | None = None
    CamberLoc: Number | None = None
    ThickChord: Number | None = None
    parameters: dict[str, Number] | None = None
    cst_coefficients: InspectionCst | None = None


class InspectionSubsurface(Strict):
    id: Identifier
    name: str
    type: int
    range: dict[str, Number]


class InspectionSection(Strict):
    id: Identifier
    surface: int = Field(ge=0)
    station: int = Field(ge=0)
    shape: int
    width: Number = Field(ge=0)
    height: Number = Field(ge=0)
    parameters: dict[str, Number]


class InspectionBounds(Strict):
    min: list[Number] = Field(min_length=3, max_length=3)
    max: list[Number] = Field(min_length=3, max_length=3)


class InspectionJoint(Strict):
    axis: int = Field(ge=0, le=2)
    angle_deg: Number
    translation: Number
    children: list[Identifier] = Field(max_length=128)


class InspectionBogie(Strict):
    id: Identifier
    parameters: dict[str, Number]


class SemanticGeometry(Strict):
    type: Identifier
    dimensions: dict[str, Number]
    mass_properties: dict[str, Number]
    sections: list[InspectionSection] | None = Field(default=None, max_length=32)
    engine_model: dict[str, Number] | None = None
    engine_faces: dict[str, str] | None = None
    joint: InspectionJoint | None = None
    bounds: list[InspectionBounds] | None = Field(default=None, max_length=16)
    bogies: list[InspectionBogie] | None = Field(default=None, max_length=8)
    scope: str | None = Field(default=None, max_length=400)
    drivers: dict[str, dict[str, Number]] | None = None
    airfoils: list[InspectionAirfoil] | None = Field(default=None, max_length=32)
    subsurfaces: list[InspectionSubsurface] | None = Field(default=None, max_length=32)
    sets: list[str] | None = Field(default=None, max_length=64)
    truncated: bool | None = None


class BrowserGeometryRead(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    geometry: BrowserGeometry
    semantic_summary: SemanticGeometry | None = None
    parameters: list[BrowserParameter] | None = None
    # A requested name that occurs on several stations (for example Sweep on a wing).
    ambiguous_parameter_names: list[str] | None = None
    # Cheap id sample for a follow-up call that names the parameters it wants.
    parameter_id_sample: list[Identifier] | None = None
    sections: list[BrowserSurface] | None = None
    dimensions: list[BrowserDimension] | None = None
    missing: list[str] = Field(default_factory=list)


class BrowserBatchedGeometryRead(BrowserGeometryRead):
    section_id: Identifier | None
    unmatched_parameters: list[Identifier] | None = Field(default=None, max_length=32)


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


def _bind_model(project_id: str, identity: BrowserIdentity) -> str:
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


_COMPACT_SOLVER_KEYS = (
    "AlphaStart",
    "AlphaEnd",
    "AlphaNpts",
    "BetaStart",
    "BetaEnd",
    "BetaNpts",
    "MachStart",
    "MachEnd",
    "MachNpts",
    "ReCref",
    "ReCrefEnd",
    "ReCrefNpts",
    "Vinf",
    "Rho",
    "Sref",
    "bref",
    "cref",
    "Xcg",
    "Ycg",
    "Zcg",
    "RefFlag",
    "WakeNumIter",
    "NCPU",
    "GeomSet",
    "ThinGeomSet",
    "FixedWakeFlag",
    "UseModeFlag",
    "Symmetry",
)

MAX_LOG10_RESIDUAL_NOTE = (
    "Residuals are a solver-quality signal, not a gate on reporting: "
    "always publish the numbers with their residual."
)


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
        elif any(b[1] <= a[1] for a, b in zip(ordered, ordered[1:])):
            problems.append(
                "lift does not rise with angle within the attached-flow sweep assumption"
            )
        if max(cl for _, cl, _ in points) - min(cl for _, cl, _ in points) <= 1e-6:
            problems.append(
                "lift coefficient never changes, so the sweep carries no signal"
            )
    # No zero-lift-offset test: the closest sample need not be near zero, and
    # camber, incidence and trim can produce lift at a true zero body attitude.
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
