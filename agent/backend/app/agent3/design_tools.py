"""Native snapshot, isolated candidate, and approval-gated promotion tools."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from typing import Annotated, Any, Callable, Literal
from uuid import uuid4

from pydantic import (AliasChoices, BaseModel, Field, StringConstraints, ValidationError,
                      field_validator, model_validator)

from app.agent3.engineering_tools import (
    AlphaSweep, BrowserContext, BrowserIdentity, BrowserModel, Identifier, Number, ScopeError, Strict,
    _bind_model, _descriptor, _failure, _result,
)
from app.agent3.isolated_jobs import PROVENANCE, compatible_sweep
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.run_audit import solver_audit_origin
from app.agent3.sweep_comparison import compare_sweeps
from app.agent3.tools import Registry, ToolError
from app.agent3.workspace_tools import write_workspace_bytes
from app.compute.host import Cancelled
from app.domain.schemas import Artifact, TaskStatus, TaskType

_BASE_TYPE = "design_base_vsp3"
_CANDIDATE_TYPE = "design_candidate_vsp3"
# Public alias for modules that save candidates into the workspace.
CANDIDATE_TYPE = _CANDIDATE_TYPE
_MAX_BYTES = 3 * 1024 * 1024  # WebSocket JSON carries base64; keep two snapshots below its limit.
_MAX_OPERATIONS = 128  # Keep in sync with designBridge.ts.
_SHA256 = re.compile(r"[a-f0-9]{64}")
_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
_LocalRef = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")]

def reference_check(item: Artifact, overrides: dict[str, Any]) -> dict[str, Any] | None:
    """Compare explicit VSPAERO references with the candidate's stored native totals."""
    requested = {key: overrides[key] for key in ("Sref", "bref", "cref") if key in overrides}
    if not requested:
        return None
    rows = []
    matched = None
    for entry in (item.metadata or {}).get("totals") or []:
        values = entry.get("totals") if isinstance(entry, dict) else None
        if not isinstance(values, dict):
            continue
        row = {"geometry_id": entry.get("id"), "name": entry.get("name"),
               "TotalArea": values.get("TotalArea"), "TotalSpan": values.get("TotalSpan"),
               "TotalChord": values.get("TotalChord")}
        rows.append(row)
        if ((requested.get("Sref") is None or row["TotalArea"] == requested["Sref"]) and
                (requested.get("bref") is None or row["TotalSpan"] == requested["bref"]) and
                (requested.get("cref") is None or row["TotalChord"] == requested["cref"])):
            matched = matched or row
    fields = {"Sref": "TotalArea", "bref": "TotalSpan", "cref": "TotalChord"}
    missing = [key for key in requested if not any(row[fields[key]] is not None for row in rows)]
    status = "insufficient" if missing else "matched" if matched is not None else "mismatched"
    return {"requested": requested, "candidate_totals": rows[:24],
            "matches": None if missing else matched is not None,
            "status": status, "missing_fields": missing, "matched_geometry": matched,
            "note": "Candidate totals are native stored values; a missing field makes the check insufficient, and a differing explicit reference is reported rather than silently normalized."}

_NACA4 = re.compile(r"^(?:00|[1-9][1-9])(?:0[1-9]|[1-9][0-9])$")


def _naca_code(value: str) -> str:
    """Validate a NACA designation, naming the real limitation when it is not four digits."""
    text = str(value).strip()
    if _NACA4.fullmatch(text):
        return text
    if re.fullmatch(r"\d{5}", text):
        raise ValueError(f"NACA {text} is a five-digit section, which this build does not implement. "
                         "Use a four-digit code (e.g. 0012, 2412, 4415) or model the section in python_run.")
    if re.fullmatch(r"\d", text) or len(text) > 5:
        raise ValueError(f"{text!r} is not a NACA designation this build accepts; give four digits such as 2412.")
    raise ValueError(f"{text!r} is not a valid four-digit NACA code (first two digits digits of camber, last two thickness).")


class Snapshot(Strict):
    model_ref: Identifier = Field(description="From model_inspect, including when the live model is empty.")


class ExistingTarget(Strict):
    geometry_id: Identifier


class NewTarget(Strict):
    ref: _LocalRef = Field(description="Local ref of an earlier add_geometry operation in the same candidate.")


class NamedTarget(Strict):
    name: str = Field(min_length=1, max_length=120,
                      description="Exact name, allowed only when case-insensitively unique. For same-named parts inspect the hierarchy and pass the confirmed geometry_id.")


Target = ExistingTarget | NewTarget | NamedTarget


class Section(Strict):
    surface_index: int = Field(ge=0, le=999)
    section_index: int = Field(ge=0, le=999, description="Zero-based native station index, including wing station 0.")


class ParameterId(Strict):
    parameter_ref: Identifier


class ParameterName(Strict):
    name: Identifier
    group: Identifier | None = Field(default=None, description="Exact native group (internal or display) if needed to disambiguate.")


class AddGeometry(Strict):
    kind: Literal["add_geometry"]
    ref: _LocalRef
    type: Identifier = Field(description="An exact type name from design_snapshot.geometry_types (the engine's own list), e.g. WING, FUSELAGE, POD, STACK, PROP.")
    name: _Name | None = None
    parent: Target | None = None
    note: str | None = Field(default=None, max_length=200, description="Free-text remark; ignored by the build.")


class SetParameter(Strict):
    kind: Literal["set_parameter"]
    # ``parameter_ref`` is meaningful only in the model instance that produced it.
    # Keep the full observed name/group pair available for readback validation.
    """Set one scoped native parameter and require the value to read back on that exact part and section."""
    note: str | None = Field(default=None, max_length=200, description="Free-text remark; ignored by the build.")
    target: Target
    section: Section | None = Field(default=None, description="Use the native indices reported by geometry inspection on an existing part. Multi-panel wings require a station for panel inputs; a single panel may default to station 1. Station 0 is the root airfoil, not a panel; some named panel inputs at 0 redirect to 1 (see section_resolution).")
    parameter: ParameterId | ParameterName = Field(description="Use the exact scoped native parameter. For leading-edge sweep when Sweep_Location is 0, use name=Sweep, group=XSec and the chosen wing panel. Never substitute a whole-wing size or Sec_Sweep for that angle.")
    value: Number | None = Field(default=None,
        description="Absolute value in the parameter's native OpenVSP units. Give this, or one of the deltas below.")
    # Fine tuning without a read-first round trip: the page resolves the current value.
    delta: Number | None = Field(default=None,
        description="Add this amount to the current value (native units), e.g. -0.02.")
    delta_percent: Number | None = Field(default=None,
        description="Scale the current value by this percentage, e.g. 5 means +5%.")

    @model_validator(mode="after")
    def expand_section_group(self):
        given = [name for name, present in (("value", self.value is not None),
                                            ("delta", self.delta is not None),
                                            ("delta_percent", self.delta_percent is not None)) if present]
        if len(given) != 1:
            raise ValueError("Give exactly one of value, delta or delta_percent.")
        if self.delta_percent is not None and self.delta_percent <= -100:
            raise ValueError("delta_percent must be greater than -100.")
        # The agent often spells a wing station as the native display group
        # XSec_1. Normalize that to an explicit section before the browser
        # build. Otherwise Taper/Sweep look ambiguous when both XSec_0 and
        # XSec_1 exist, and the build fails before it can read the parameter.
        if self.section is None and isinstance(self.parameter, ParameterName):
            match = re.fullmatch(r"(?:XSec|WingSect|Section)_(\d+)", self.parameter.group or "")
            if match:
                self.section = Section(surface_index=0, section_index=int(match.group(1)))
                self.parameter.group = "XSec"
        return self


class SetAirfoil(Strict):
    kind: Literal["set_airfoil"]
    note: str | None = Field(default=None, max_length=200, description="Free-text remark; ignored by the build.")
    target: Target
    section: Section
    naca4: str = Field(description="Four-digit designation, e.g. '0012' or '2412'. Five-digit and 6-series are not implemented.")

    @field_validator("naca4")
    @classmethod
    def four_digit_only(cls, value: str) -> str:
        return _naca_code(value)


class AddSection(Strict):
    kind: Literal["add_section"]
    target: Target
    section: Section | None = Field(default=None, description="Surface to add to; defaults to surface 0.")
    shape: int | None = Field(default=None, ge=0, le=30, description="Native XSec curve type; 7 is a four-series airfoil.")
    index: int | None = Field(default=None, ge=0, le=999, description="Where to insert; default appends at the end.")
    note: str | None = Field(default=None, max_length=200)


class DeleteSectionOp(Strict):
    kind: Literal["delete_section"]
    target: ExistingTarget
    section: Section
    note: str | None = Field(default=None, max_length=200)


class RenameGeometry(Strict):
    kind: Literal["rename_geometry"]
    target: ExistingTarget
    name: _Name
    note: str | None = Field(default=None, max_length=200)


class ReparentGeometry(Strict):
    kind: Literal["reparent_geometry"]
    target: ExistingTarget
    parent: ExistingTarget | None = Field(default=None, description="New parent, or omit to move to the top level.")
    note: str | None = Field(default=None, max_length=200)


class DeleteGeometry(Strict):
    kind: Literal["delete_geometry"]
    target: ExistingTarget
    note: str | None = Field(default=None, max_length=200)


class VspaeroAutoGroup(Strict):
    kind: Literal["vspaero_auto_group"]
    note: str | None = Field(default=None, max_length=200)


class VspaeroGroupName(Strict):
    kind: Literal["vspaero_group_name"]
    index: int = Field(ge=0, le=99)
    name: str = Field(min_length=1, max_length=60)
    note: str | None = Field(default=None, max_length=200)


class VspaeroAddAll(Strict):
    kind: Literal["vspaero_add_all"]
    index: int = Field(ge=0, le=99)
    note: str | None = Field(default=None, max_length=200)


class VspaeroRefWing(Strict):
    kind: Literal["vspaero_ref_wing"]
    target: Target
    note: str | None = Field(default=None, max_length=200)


class SetSectionShape(Strict):
    kind: Literal["set_section_shape"]
    target: Target
    section: Section
    shape: int = Field(ge=0, le=30, description="Native XSec type: 0 point, 1 circle, 2 ellipse, 6/7 airfoil.")
    note: str | None = Field(default=None, max_length=200)


Operation = Annotated[AddGeometry | SetParameter | SetAirfoil | AddSection | DeleteSectionOp
                     | RenameGeometry | ReparentGeometry | DeleteGeometry
                     | VspaeroAutoGroup | VspaeroGroupName | VspaeroAddAll | VspaeroRefWing | SetSectionShape,
                     Field(discriminator="kind")]


def _validate_sweep_locations(operations: list[Operation]) -> None:
    """Reject an impossible final pair before dispatching a disposable browser build."""
    pairs: dict[str, dict[str, float]] = {}
    for op in operations:
        if (not isinstance(op, SetParameter) or not isinstance(op.parameter, ParameterName)
                or op.parameter.name not in {"Sweep_Location", "Sec_Sweep_Location"}):
            continue
        key = str((op.target.model_dump(), op.section.model_dump() if op.section else None))
        pairs.setdefault(key, {})[op.parameter.name] = op.value
    for pair in pairs.values():
        if (len(pair) == 2 and abs(pair["Sweep_Location"] - pair["Sec_Sweep_Location"]) < 0.001):
            requested = pair["Sweep_Location"]
            other = 0.0 if requested >= 0.5 else 1.0
            raise ScopeError("PARAMETER_CONSTRAINT", "Sweep_Location and Sec_Sweep_Location must be different; "
                             f"both were requested as {requested}.",
                             f"Use Sweep_Location={requested} together with Sec_Sweep_Location={other} "
                             f"(0 is leading edge, 1 is trailing edge); never set both to {requested}. "
                             "Repeating this pair cannot succeed.")


class CreateCandidate(Strict):
    base_ref: Identifier = Field(pattern=r"^(?:base_)?[0-9a-f]{32}$",
        description="The frozen base_… token returned by design_snapshot (current open model) or design_new_base (empty vehicle). Pass exactly that return value before building. Never pass a model_ref, geometry_id, or local ref.")
    operations: list[Operation] = Field(min_length=1, max_length=_MAX_OPERATIONS)

    @field_validator("operations", mode="before")
    @classmethod
    def one_operation_is_a_list(cls, value):
        # A single operation object is an obvious slip; wrapping it is unambiguous.
        if isinstance(value, dict) and "kind" in value:
            return [value]
        return value
    label: _Name | None = None

    @model_validator(mode="after")
    def validate_order(self):
        refs = set()
        for op in self.operations:
            if isinstance(op, AddGeometry):
                if op.parent is not None and isinstance(op.parent, NewTarget) and op.parent.ref not in refs:
                    raise ValueError("Local geometry refs must refer to a preceding add_geometry operation.")
                if op.ref in refs:
                    raise ValueError("Every add_geometry ref must be unique.")
                refs.add(op.ref)
                continue
            target = getattr(op, "target", None)
            if isinstance(target, NewTarget) and target.ref not in refs:
                raise ValueError("Local geometry refs must refer to a preceding add_geometry operation.")
        return self


class EditComponent(Strict):
    """Batch edits against an existing candidate, producing the next version."""

    @field_validator("operations", mode="before")
    @classmethod
    def one_operation_is_a_list(cls, value):
        if isinstance(value, dict) and "kind" in value:
            return [value]
        return value

    candidate_ref: Identifier = Field(description="Candidate to edit; the result is a new candidate derived from it.")
    operations: list[Operation] = Field(min_length=1, max_length=_MAX_OPERATIONS,
                                        description="Only set_parameter and set_airfoil: geometry must already exist. "
                                                    "Every target is a geometry_id (or a local ref declared earlier in this list).")
    label: _Name | None = Field(default=None, description="Label for the new version, e.g. v2_washout.")


class ListCandidates(Strict):
    limit: int = Field(default=8, ge=1, le=20)
    offset: int = Field(default=0, ge=0, le=10_000)


class CompareCandidates(Strict):
    """Diff two stored candidates: geometry, headline dimensions, and recorded sweeps."""

    candidate_a: Identifier = Field(description="Baseline candidate_ref.")
    candidate_b: Identifier = Field(description="Candidate to compare against the baseline.")
    parameter_names: list[Identifier] | None = Field(default=None, min_length=1, max_length=12,
        description="Native parameters to compare per geometry, e.g. TotalSpan, TotalArea, Root_Chord.")
    run_a: Identifier | None = Field(default=None, description="Completed analysis run ID for candidate A.")
    run_b: Identifier | None = Field(default=None, description="Completed analysis run ID for candidate B.")
    alpha: Number | None = Field(default=None, description="Equal-angle comparison; with no target uses the common angle closest to zero.")
    required_cl: Annotated[Number, Field(gt=0)] | None = Field(default=None, description="Compare at the mission's required CL (assumes shared dynamic pressure and requires common Sref).")

    @model_validator(mode="after")
    def common_target(self):
        if (self.run_a is None) != (self.run_b is None):
            raise ValueError("Provide both run_a and run_b, or neither for a geometry-only comparison.")
        if self.alpha is not None and self.required_cl is not None:
            raise ValueError("Compare at either equal alpha or required CL, not both.")
        if self.run_a is None and (self.alpha is not None or self.required_cl is not None):
            raise ValueError("Provide both run IDs to compare aerodynamics.")
        return self


class CandidateRef(Strict):
    candidate_ref: Identifier
    # Models sometimes echo a field from another tool; ignoring it beats spending a turn.
    artifact_ref: str | None = Field(default=None, max_length=200,
                                     description="Ignored; accepted for compatibility with candidate listings.")


class InspectCandidate(CandidateRef):
    geometry_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=12,
        description="Read several parts in ONE call (preferred for a whole-aircraft check): each part comes back with its "
                    "drivers, surfaces and bounding box. Omit both ids to list the tree.")
    geometry_id: Identifier | None = Field(default=None, description="If omitted, list the candidate's geometries. Pass a returned ID to discover parameters and sections.")
    section: Section | None = None
    parameter_query: Identifier | None = Field(default=None, description="Optional substring of the native parameter name or group.")
    include: list[Identifier] | None = Field(default=None, max_length=8,
        description="Ignored; accepted for symmetry with model geometry inspection.")
    parameter_names: list[Identifier] | None = Field(default=None, min_length=1, max_length=32, description="Optional exact native parameter names, returned together in one bounded call.")
    include_analysis_settings: bool = Field(default=False, description="Also read captured VSPAERO override defaults and native limits.")
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=20, ge=1, le=50, description="Page size, at most 50.")

    @model_validator(mode="after")
    def geometry_scope(self):
        if self.geometry_ids is not None and (self.geometry_id is not None or self.section is not None):
            raise ValueError("Use geometry_ids for a batch read, or geometry_id with a section, not both.")
        if self.geometry_id is None and self.geometry_ids is None and (self.section is not None or self.parameter_query is not None or self.parameter_names is not None):
            raise ValueError("A geometry_id is required for section or parameter queries. Call inspect with no "
                             "geometry_id first to list the candidate's geometries and their ids.")
        if self.parameter_query is not None and self.parameter_names is not None:
            raise ValueError("Use exact parameter_names or parameter_query, not both.")
        if self.parameter_names is not None:
            # A repeated name asks for the same value twice; keep the first and read on.
            seen: set[str] = set()
            unique: list[str] = []
            for name in self.parameter_names:
                key = name.casefold()
                if key in seen:
                    continue
                seen.add(key)
                unique.append(name)
            self.parameter_names = unique
        return self


class CatalogGeometry(Strict):
    id: Identifier
    type: Identifier
    name: str
    # A top-level part has no parent; treat "absent" and "null" the same way.
    parent: Identifier | None = None
    # Model-space origin of the part: lets a caller verify the layout it intended
    # (wing sitting on the fuselage, tail at the right arm) instead of assuming it.
    origin: list[float] | None = Field(default=None, min_length=3, max_length=3)
    # The handful of parameters worth setting on this part, so a caller does not have to
    # discover them one substring query at a time.
    drivers: list[CatalogParameter] | None = Field(default=None, max_length=64)
    # True when this part's bounding box misses its parent: the numbers place it in
    # space next to the aircraft instead of on it.
    detached: bool | None = None


class CatalogParameter(Strict):
    id: Identifier
    name: Identifier
    group: str
    groupName: str
    container: Identifier
    active: bool
    type: int
    lower: Number | None
    upper: Number | None
    value: Number | None


class FleetPart(Strict):
    id: Identifier
    name: str
    type: Identifier
    origin: list[float] | None = Field(default=None, min_length=3, max_length=3)
    totals: dict[str, float] | None = None


class BBox(Strict):
    min: list[float] = Field(min_length=3, max_length=3)
    max: list[float] = Field(min_length=3, max_length=3)


class InspectPart(Strict):
    geometry: CatalogGeometry
    # A POD, BodyOfRevolution or mesh part has no cross sections: an empty list is a
    # property of the geometry, not an invalid receipt.
    surfaces: list[CatalogSurface] = Field(default_factory=list, max_length=32)
    drivers: list[CatalogParameter] | None = Field(default=None, max_length=64)
    bbox: BBox | None = None
    # True when the bounding box could not be read: the detached check did not run for it.
    bbox_missing: bool | None = None


class CatalogSurface(Strict):
    id: Identifier
    xsecs: list[Identifier]


class InspectionReceipt(Strict):
    snapshot_sha256: str
    parts: list[InspectPart] | None = Field(default=None, max_length=12)
    geometries: list[CatalogGeometry] | None = Field(default=None, max_length=50)
    geometry: CatalogGeometry | None = None
    section_id: Identifier | None = None
    surfaces: list[CatalogSurface] | None = None
    parameters: list[CatalogParameter] | None = Field(default=None, max_length=50)
    # A name that occurs on several panels is returned as every match, never last-one-wins.
    ambiguous_parameter_names: list[Identifier] | None = Field(default=None, max_length=32)
    unmatched_parameter_names: list[Identifier] | None = Field(default=None, max_length=32)
    # World-coordinate bounds of the queried geometry when include=["bbox"] asked for them.
    bbox: BBox | None = None
    # Every part's origin and headline totals, so one call describes the whole aircraft.
    fleet: list[FleetPart] | None = Field(default=None, max_length=24)
    analysis_settings: list[CatalogParameter] | None = Field(default=None, max_length=32)
    total: int = Field(ge=0)
    next_offset: int | None = Field(default=None, ge=0)


_ANALYSIS_READBACK_KEYS = frozenset({
    "MachStart", "BetaStart", "ReCref", "Vinf", "Rho", "Sref", "bref", "cref",
    "Xcg", "Ycg", "Zcg", "WakeNumIter", "RefFlag",
})


class AnalysisSettings(Strict):
    MachStart: Annotated[Number, Field(ge=0, le=5)] | None = None
    BetaStart: Annotated[Number, Field(ge=-180, le=180)] | None = None
    ReCref: Annotated[Number, Field(gt=0, le=1e12)] | None = None
    Vinf: Annotated[Number, Field(ge=0, le=1e6)] | None = Field(default=None, description="Freestream speed in the model's consistent native units; does not derive Mach or Reynolds number.")
    Rho: Annotated[Number, Field(gt=0, le=1e3)] | None = Field(default=None, description="Density in the model's consistent native units.")
    Sref: Annotated[Number, Field(gt=0, le=1e12)] | None = None
    bref: Annotated[Number, Field(gt=0, le=1e6)] | None = None
    cref: Annotated[Number, Field(gt=0, le=1e6)] | None = None

    @model_validator(mode="before")
    @classmethod
    def accept_native_spelling(cls, data):
        """VSPAERO spells these lowercase; models habitually write Bref/Cref."""
        if isinstance(data, dict):
            data = dict(data)
            for alt, name in (("Bref", "bref"), ("Cref", "cref")):
                if alt in data and name not in data:
                    data[name] = data.pop(alt)
        return data
    Xcg: Annotated[Number, Field(ge=-1e12, le=1e12)] | None = None
    Ycg: Annotated[Number, Field(ge=-1e12, le=1e12)] | None = None
    Zcg: Annotated[Number, Field(ge=-1e12, le=1e12)] | None = None
    WakeNumIter: int | None = Field(default=None, ge=3, le=255)
    RefFlag: int | None = Field(default=None, ge=0, le=1,
        description="VSPAERO reference mode: 0 selects manual reference dimensions; 1 uses automatic geometry references. Explicit Sref/bref/cref require 0.")
    GeomSet: int | None = Field(default=None, ge=-1, le=999,
        description="VSPAERO thick-geometry set index; 0=all, 1=shown, -1=none.")
    ThinGeomSet: int | None = Field(default=None, ge=-1, le=999,
        description="VSPAERO thin-geometry set index; use -1 (none) when thick and thin sets overlap.")


class AnalyzeCandidate(CandidateRef):
    candidate_ref: Identifier = Field(description="A candidate_ref, or the base_ref of a frozen snapshot for a true baseline analysis.")
    conditions: AlphaSweep
    analysis_settings: AnalysisSettings | None = Field(default=None, description="Explicit isolated native solver overrides. Omitted values come from the frozen candidate. Reference dimensions require manual reference mode.")


class NewBase(Strict):
    name: _Name | None = Field(default=None, description="Optional label for the new empty base.")


class BlankBase(Strict):
    geometry_count: int = Field(ge=0, le=0, description="A new base contains no geometry.")
    geometry_types: list[Identifier]
    snapshot_sha256: str
    snapshot_base64: str


class NativeSnapshot(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    model_name: str
    geometry_count: int = Field(ge=0)
    geometry_types: list[Identifier]
    snapshot_sha256: str
    snapshot_base64: str


class ReadParameter(Strict):
    parameter_ref: Identifier
    name: Identifier
    # Native provenance from the page, so a caller can match this receipt against
    # the value it read before the build without trusting a bare name.
    group: str | None = None
    groupName: str | None = None
    container: str | None = None
    previous: Number
    actual: Number
    # VSP may recompute a derived parameter: report what was asked and what took effect.
    requested: Number | None = None
    recomputed: bool | None = None


class ReadOperation(Strict):
    kind: Literal["add_geometry", "set_parameter", "set_airfoil", "add_section", "delete_section",
                  "rename_geometry", "reparent_geometry", "delete_geometry",
                  "vspaero_auto_group", "vspaero_group_name", "vspaero_add_all", "vspaero_ref_wing",
                  "set_section_shape"]
    geometry_id: Identifier | None = None
    ref: _LocalRef | None = None
    type: Identifier | None = None
    name: str | None = None
    section_id: Identifier | None = None
    resolved_section: Section | None = None
    section_resolution: Literal["explicit", "group_suffix", "single_wing_panel", "ghost_panel_redirect"] | None = None
    naca4: str | None = None
    parameters: list[ReadParameter] | None = Field(default=None, max_length=4)

    @field_validator("geometry_id", "ref", "section_id", "naca4", mode="before")
    @classmethod
    def blank_identifier_means_absent(cls, value):
        # A page may spell "this operation has no geometry" as an empty string. Treating
        # that as absent keeps a valid build from being rejected as a bad receipt.
        return None if value == "" else value


class WriteDrift(Strict):
    name: str
    requested: Number
    effective: Number | None = None


class AirfoilDrift(Strict):
    geometry_id: Identifier
    section_index: int
    effective_shape: Number | None = None


class MeasuredPlanform(Strict):
    """Planform read back from the native tessellation, not from the parameter names."""

    id: Identifier
    name: str
    span: Number
    rootChord: Number
    tipChord: Number
    leSweep: Number
    teSweep: Number
    shape: Literal["delta", "swept", "tapered", "rectangular", "vertical", "unknown"]
    # A vertical surface (tail rotated out of the horizontal plane) has no planform.
    vertical: bool | None = None


class MeasuredTotals(Strict):
    id: Identifier
    name: str
    totals: dict[str, Number]


class BuiltSnapshot(Strict):
    snapshot_sha256: str
    snapshot_base64: str
    geometry_count: int = Field(ge=0)
    readback: list[ReadOperation] = Field(min_length=1, max_length=_MAX_OPERATIONS)
    # Final whole-wing native totals, so a build receipt can be checked without
    # spending another inspect call (and without trusting a level parameter).
    totals: list[MeasuredTotals] | None = Field(default=None, max_length=24)
    # A later operation or driver may rewrite an earlier value; that is reported,
    # not a failed build.
    changed_after_write: list[WriteDrift] = Field(default_factory=list, max_length=_MAX_OPERATIONS)
    changed_after_write_airfoil: list[AirfoilDrift] = Field(default_factory=list, max_length=_MAX_OPERATIONS)
    already_at_value: list[str] | None = Field(default=None, max_length=32)
    warnings: list[str] | None = Field(default=None, max_length=16)
    planform: list[MeasuredPlanform] | None = Field(default=None, max_length=24)


class SolverBuild(Strict):
    solver_build: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class AnalysisReceipt(SolverBuild):
    job_ref: Annotated[str, StringConstraints(pattern=r"^[a-f0-9-]{36}$")]
    snapshot_sha256: str
    model_name: str
    status: Literal["running"]


class PreviewReceipt(Strict):
    shown: Literal[True]
    snapshot_sha256: str
    surface_count: int = Field(gt=0)
    vertex_count: int = Field(gt=0, le=500_000)


class ApplyReceipt(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    geometry_count: int = Field(ge=0)
    model_name: str | None = None
    replaced_live_model: bool | None = None


def _invalid_host(effect: str = "no_change", detail: str = "") -> ScopeError:
    """A receipt the page produced that does not describe what we asked for.

    `detail` names the check that failed: without it the model (and we) can only guess.
    """
    message = "The browser did not provide a valid native design receipt."
    if detail:
        message = f"{message} ({detail})"
    return ScopeError("INVALID_HOST_RESPONSE", message,
                      "Inspect the originating browser and do not retry an uncertain write.", effect=effect)


def _decode(encoded: str, digest: str) -> bytes:
    if not _SHA256.fullmatch(digest) or not encoded or len(encoded) > 4 * ((_MAX_BYTES + 2) // 3):
        raise _invalid_host()
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise _invalid_host() from error
    if not data or len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise _invalid_host()
    return data


def _verify_readback(operations: list[Operation], items: list[ReadOperation]) -> None:
    if len(operations) != len(items):
        raise _invalid_host()
    refs = {}
    for op, item in zip(operations, items):
        if op.kind != item.kind:
            raise _invalid_host(detail=f"operation {op.kind} reported as {item.kind}")
        if isinstance(op, AddGeometry):
            if (item.ref != op.ref or not item.type or item.type.casefold() != op.type.casefold()
                    or (op.name is not None and item.name != op.name)):
                raise _invalid_host(detail=f"geometry {op.ref} came back as {item.type}/{item.name}")
            refs[op.ref] = item.geometry_id
            continue
        target = getattr(op, "target", None)
        if isinstance(op, (VspaeroAutoGroup, VspaeroGroupName, VspaeroAddAll)):
            if item.parameters or item.geometry_id:
                raise _invalid_host()
            continue
        expected_id = (target.geometry_id if isinstance(target, ExistingTarget)
                       else refs[target.ref] if isinstance(target, NewTarget) else None)
        # add_section reports the NEW section id even though the operation names none.
        if isinstance(op, RenameGeometry) and item.name != op.name:
            raise _invalid_host()
        if isinstance(op, (DeleteGeometry, ReparentGeometry, RenameGeometry, VspaeroRefWing)) and not item.geometry_id:
            raise _invalid_host()
        # A section parameter can also be named by its group (XSec, XSec_1, WingSect_2):
        # the page resolves the station from that spelling, so expect a section back.
        group = getattr(getattr(op, "parameter", None), "group", None) or ""
        by_group = bool(re.match(r"^(?:XSec|XSecCurve|WingSect|Section)_\d+$", str(group)))
        inferred = item.section_resolution == "single_wing_panel"
        if inferred:
            panel_names = {"Taper", "Sweep", "Sweep_Location", "Sec_Sweep", "Sec_Sweep_Location",
                           "Dihedral", "Root_Chord", "Tip_Chord", "Avg_Chord", "Span", "Area",
                           "Aspect", "Twist", "Twist_Location"}
            if (not isinstance(op, SetParameter) or not isinstance(op.parameter, ParameterName)
                    or op.parameter.name not in panel_names or op.section is not None
                    or group not in ("", "XSec") or item.resolved_section != Section(surface_index=0, section_index=1)):
                raise _invalid_host(detail="invalid implicit wing-panel resolution")
        if item.section_resolution == "explicit" and item.resolved_section != getattr(op, "section", None):
            raise _invalid_host(detail="explicit section changed during resolution")
        if item.section_resolution == "ghost_panel_redirect":
            if not isinstance(op, SetParameter) or not isinstance(op.parameter, ParameterName) or op.section is None:
                raise _invalid_host(detail="invalid ghost-panel redirect")
            if op.section != Section(surface_index=0, section_index=0) or item.resolved_section != Section(surface_index=0, section_index=1):
                raise _invalid_host(detail="ghost-panel redirect must resolve 0 to 1")
        wants_section = (getattr(op, "section", None) is not None) or isinstance(op, AddSection) or by_group or inferred
        if (expected_id is not None and item.geometry_id != expected_id) or wants_section != bool(item.section_id):
            raise _invalid_host()
        actual = item.parameters or []
        if isinstance(op, SetParameter):
            # A sweep-reference write may also move its partner, because OpenVSP requires
            # Sweep_Location != Sec_Sweep_Location. That is one operation, two values.
            partners = {"Sweep_Location": "Sec_Sweep_Location", "Sec_Sweep_Location": "Sweep_Location"}
            expected_name = getattr(getattr(op, "parameter", None), "name", None)
            allowed = 2 if expected_name in partners else 1
            if not 1 <= len(actual) <= allowed:
                raise _invalid_host()
            if (isinstance(op.parameter, ParameterId) and actual[0].parameter_ref != op.parameter.parameter_ref
                    or isinstance(op.parameter, ParameterName) and actual[0].name != op.parameter.name):
                raise _invalid_host()
            if len(actual) == 2 and actual[1].name != partners[expected_name]:
                raise _invalid_host(detail=f"unexpected co-adjusted parameter {actual[1].name}")
            # Equal values are the normal case. A different value is accepted only when
            # the host says VSP recomputed it, and it is surfaced to the caller below.
            # Same tolerance as the page: a round-trip through VSP can turn 1.6 into
            # 1.5999999999999994, which is not a different value.
            # A delta was resolved against a value the backend has not seen, so only
            # an absolute request can be checked exactly; both are reported back.
            if op.value is not None:
                tolerance = 1e-9 * max(1.0, abs(op.value))
                if abs(op.value - actual[0].actual) > tolerance and not actual[0].recomputed:
                    raise _invalid_host(detail=f"{actual[0].name} read back {actual[0].actual}, asked {op.value}")
        elif isinstance(op, SetSectionShape):
            if not item.section_id or item.parameters:
                raise _invalid_host(detail="set_section_shape reported no station")
        elif isinstance(op, (AddSection, DeleteSectionOp, RenameGeometry, ReparentGeometry, DeleteGeometry,
                             VspaeroAutoGroup, VspaeroGroupName, VspaeroAddAll, VspaeroRefWing)):
            if item.parameters:
                raise _invalid_host()
        elif isinstance(op, VspaeroRefWing):
            if item.geometry_id != expected_id or item.parameters:
                raise _invalid_host()
            if item.parameters:
                raise _invalid_host()
        else:
            observed = {p.name: p.actual for p in actual}
            expected = {"CamberInputFlag": 0, "Camber": int(op.naca4[0]) / 100,
                        "CamberLoc": int(op.naca4[1]) / 10 or .2, "ThickChord": int(op.naca4[2:]) / 100}
            if item.naca4 != op.naca4 or observed != expected:
                raise _invalid_host()


def _archive_candidate(runtime: Any, item: Any, data: bytes, label: str | None) -> dict[str, Any]:
    """Write every candidate into the workspace.

    Keeping intermediate designs is the default. Report the archived path only if the
    browser verifies it; an unconfirmed archive does not fail the build.
    """
    if not getattr(runtime, "_browser_session", None) or not getattr(runtime, "_browser_run", None):
        return {}
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", label or "candidate").strip("._")[:60] or "candidate"
    path = f"candidates/{safe}-{item.id[:8]}.vsp3"
    try:
        result = write_workspace_bytes(runtime.browser_call, path=path, data=data,
                                       sha256=item.content_hash, overwrite=False)
    except Exception as error:  # noqa: BLE001 - archiving must not lose the build
        return {"archive_error": str(error)[:300],
                "archive_hint": "Reload the project tab and check the workspace before saving with workspace_save_candidate."}
    if result.ok:
        return {"archived_path": path, "archive_note": "Archived in the workspace; mention this path in the final answer."}
    if result.data.get("code") == "FILE_EXISTS":
        hint = "This path is occupied; choose a different path with workspace_save_candidate."
    elif result.data.get("effect_state") == "no_change":
        hint = "Save it with workspace_save_candidate."
    else:
        hint = "Reload the project tab and check the workspace before saving with workspace_save_candidate."
    return {"archive_error": str(result.error)[:300], "archive_hint": hint, "archive_failure": result.data}


def register_design_tools(registry: Registry, runtime: Any, project_id: str) -> None:
    """Register only in a browser-bound Agent registry. No live fallback exists."""
    state = runtime.state

    def browser(api: str, args: dict[str, Any], schema: type[BaseModel], *, mutates: bool = False):
        if not getattr(runtime, "_browser_session", None) or not getattr(runtime, "_browser_run", None):
            raise ScopeError("HOST_OFFLINE", "A WebVSP browser bound to this run is required.",
                             "Send the request from the project tab with the model open.")
        effect = "unknown" if mutates else "no_change"
        try:
            result = runtime.browser_call("engineering_design_" + api, args)
        except Cancelled:
            raise
        except ToolError as error:
            data = error.data
            state = data.get("effect_state", effect)
            code = data.get("code", "BROWSER_TOOL_FAILED")
            action = data.get("next_action", "inspect_original_tab" if state == "unknown" else "reconnect_browser")
            raise ScopeError(code, str(error)[:400], action, effect=state,
                             retryable=state == "no_change" and code in {"HOST_OFFLINE", "HOST_TIMEOUT"}) from error
        except Exception as error:
            detail = str(error)[:300] if str(error) else "No confirmed browser response."
            raise ScopeError("OUTCOME_UNKNOWN" if mutates else "BROWSER_TOOL_FAILED", detail,
                             "Inspect the live model before retrying." if mutates
                             else "Reopen this conversation in the WebVSP tab, then retry.", effect=effect) from error
        if isinstance(result, dict) and result.get("ok") is False:
            code = str(result.get("code", "BROWSER_TOOL_FAILED"))[:64]
            if result.get("effect_state") == "no_change":
                effect = "no_change"
            message = str(result.get("message", "The browser could not complete the request."))[:400]
            if "Sweep_Location equal to Sec_Sweep_Location" in message or "PARAMETER_CONSTRAINT" in message:
                raise ScopeError("PARAMETER_CONSTRAINT", message,
                                 "Sweep_Location and Sec_Sweep_Location must differ (0=leading edge, 1=trailing edge). "
                                 "Inspect both current values; change the conflicting input. A new snapshot or identical retry will not fix this.",
                                 effect=effect)
            raise ScopeError(code, message,
                             "Inspect the live model; do not retry an uncertain apply." if effect == "unknown" else
                             "Verify the target and inputs; take a fresh snapshot if the base is stale.", effect=effect)
        try:
            return schema.model_validate(result)
        except ValidationError as error:
            # Name the offending fields: "not a valid receipt" alone hides whether the
            # page or the request is wrong, and the caller cannot fix what it cannot see.
            detail = "; ".join(
                f"{'.'.join(map(str, item['loc'])) or 'receipt'}: {item['msg']}"
                for item in error.errors(include_input=False, include_url=False)[:4])
            raise _invalid_host(effect, detail=detail) from error

    def project_artifact(ref: str, kind: str) -> Artifact:
        item = state.database.get_artifact(ref)
        if item is None or item.project_id != project_id or item.type != kind:
            # A label such as "v1_baseline" is not a reference. Resolve it when it is
            # unambiguous instead of failing with a message the caller cannot act on.
            wanted = kind == _CANDIDATE_TYPE and str(ref).strip().casefold()
            if wanted:
                matches = [candidate for candidate in state.database.list_artifacts(project_id)
                           if candidate.project_id == project_id and candidate.type == kind
                           and str((candidate.metadata or {}).get("label") or "").casefold() == wanted]
                if len(matches) == 1:
                    return matches[0]
                if len(matches) > 1:
                    raise ScopeError("AMBIGUOUS_REFERENCE",
                                     f"Several candidates are labelled {ref}.",
                                     "Pass the candidate_ref from design_candidate_list, not the label.")
            raise ScopeError("DESIGN_NOT_FOUND", "That snapshot or candidate is not in this project.",
                             "Use the base_ref from design_snapshot or a candidate_ref from design_candidate_list.")
        return item

    def project_snapshot(ref: str) -> Artifact:
        """A base or candidate snapshot: both are frozen .vsp3 bytes and read-only."""
        item = state.database.get_artifact(str(ref))
        if item is not None and item.project_id == project_id and item.type in {_BASE_TYPE, _CANDIDATE_TYPE}:
            return item
        try:
            return project_artifact(ref, _CANDIDATE_TYPE)
        except ScopeError as error:
            if error.code == "AMBIGUOUS_REFERENCE":
                raise
            raise ScopeError("DESIGN_NOT_FOUND", "That snapshot or candidate is not in this project.",
                             "Use the base_ref from design_snapshot or a candidate_ref from design_candidate_list.") from error

    def snapshot_label(item: Artifact) -> str:
        return str(item.metadata.get("label") or item.metadata.get("model_name") or item.id[:8])

    def candidate_role(item: Artifact) -> str:
        """The frozen base is the baseline; a built candidate is a variant of it.

        A candidate with no `derived_from` is still derived from its `base_ref` by its
        operations, so it is not the original baseline merely because its lineage field
        is empty. Only an explicit `role: baseline` can override this.
        """
        explicit = (item.metadata or {}).get("role")
        if explicit in {"baseline", "improvement"}:
            return explicit
        return "baseline" if item.type == _BASE_TYPE else "improvement"

    def candidate_summary(item: Artifact) -> dict[str, Any]:
        metadata = item.metadata or {}
        return {"candidate_ref": item.id, "label": snapshot_label(item),
                "role": candidate_role(item), "derived_from": metadata.get("derived_from"),
                "snapshot_sha256": item.content_hash,
                **({"totals": metadata["totals"]} if metadata.get("totals") else {})}

    def lineage_root(item: Artifact) -> str:
        seen: set[str] = set()
        current = item
        while True:
            seen.add(current.id)
            parent = (current.metadata or {}).get("derived_from")
            if not isinstance(parent, str) or parent in seen:
                return current.id
            nxt = state.database.get_artifact(parent)
            if nxt is None or nxt.project_id != project_id:
                return current.id
            current = nxt

    def payload(item: Artifact) -> dict[str, str]:
        if not _SHA256.fullmatch(item.content_hash) or not 0 < item.size_bytes <= _MAX_BYTES:
            raise ScopeError("SNAPSHOT_UNAVAILABLE", "Invalid snapshot artifact.", "Capture a fresh model snapshot.")
        try:
            data = state.artifacts.read_bytes(item.content_hash)
        except OSError as error:
            raise ScopeError("SNAPSHOT_UNAVAILABLE", "Snapshot bytes are unavailable.", "Capture a fresh model snapshot.") from error
        if len(data) != item.size_bytes or hashlib.sha256(data).hexdigest() != item.content_hash:
            raise ScopeError("SNAPSHOT_UNAVAILABLE", "Snapshot bytes failed integrity verification.", "Capture a fresh model snapshot.")
        return {"snapshot_sha256": item.content_hash, "snapshot_base64": base64.b64encode(data).decode("ascii")}

    def live_model():
        if not getattr(runtime, "_browser_session", None) or not getattr(runtime, "_browser_run", None):
            raise ScopeError("HOST_OFFLINE", "A WebVSP browser bound to this run is required.",
                             "Send the request from the project tab with the model open.")
        result = runtime.browser_call("engineering_model_inspect", {})
        try:
            return BrowserModel.model_validate(result)
        except ValidationError as error:
            raise ScopeError("INVALID_HOST_RESPONSE", "The browser returned an invalid model hierarchy.",
                             "Reconnect WebVSP and inspect the model again.") from error

    def save(kind: str, data: bytes, meta: dict[str, Any], parent: str | None = None) -> Artifact:
        ref = ("base_" if kind == _BASE_TYPE else "") + uuid4().hex
        artifact = state.artifacts.create(artifact_id=ref, project_id=project_id, artifact_type=kind,
                                          data=data, metadata=meta, parent_artifact_id=parent)
        return state.database.save_artifact(artifact)

    def snapshot(args: Snapshot) -> ToolResult:
        # The browser adapter captures the native file and checks identity + revision
        # before and after capture; the model_ref is validated before storing bytes.
        receipt: NativeSnapshot = browser("snapshot", {}, NativeSnapshot)
        if (receipt.identity.sessionId != receipt.context.sessionId
                or receipt.identity.sessionId != runtime._browser_session):
            raise _invalid_host()
        if args.model_ref != _bind_model(project_id, receipt.identity):
            raise ScopeError("STALE_MODEL", "The model reference no longer identifies the bound tab's model.",
                             "Call model_inspect and design_snapshot again.")
        result = {"base_revision": receipt.context.engineRevision, "model_ref": args.model_ref,
                  "model_name": receipt.model_name, "geometry_count": receipt.geometry_count,
                  "geometry_types": receipt.geometry_types}
        model = live_model()
        if model.identity != receipt.identity or model.context.engineRevision != receipt.context.engineRevision:
            raise ScopeError("STALE_MODEL", "The model changed between snapshot and geometry signature capture.",
                             "Read the model again and take a new isolated snapshot.")
        result["geometry_ids"] = [geom.id for geom in model.geometries]
        result["geometries"] = [{"id": geom.id, "name": geom.name, "type": geom.type,
                                  "parent_id": geom.parentId, "children": geom.childIds[:32]}
                                 for geom in model.geometries[:128]]
        item = save(_BASE_TYPE, _decode(receipt.snapshot_base64, receipt.snapshot_sha256), {
            **result, "identity": receipt.identity.model_dump(),
        })
        return _result("Captured an isolated design base; the live model is unchanged", {
            **result, "base_ref": item.id, "snapshot_sha256": item.content_hash,
        }, effect="committed")

    def new_base(args: NewBase) -> ToolResult:
        """A genuinely empty native base, independent of the tab's current model."""
        receipt: BlankBase = browser("blank_base", {}, BlankBase)
        data = _decode(receipt.snapshot_base64, receipt.snapshot_sha256)
        description = {"source": "blank", "base_revision": 0, "model_ref": "blank",
                       "model_name": args.name or "New model", "geometry_count": 0,
                       "geometry_types": receipt.geometry_types, "identity": None}
        item = save(_BASE_TYPE, data, description)
        return _result("Created an empty isolated design base; the tab's current model was not read or changed", {
            "base_ref": item.id, "source": "blank", "snapshot_sha256": item.content_hash,
            "geometry_count": 0, "geometry_types": receipt.geometry_types,
            "hint": "Build candidates from this base_ref; promote the chosen one with design_candidate_apply to create the new model.",
        }, effect="committed")

    def create(args: CreateCandidate) -> ToolResult:
        base = project_artifact(args.base_ref, _BASE_TYPE)
        metadata = base.metadata or {}
        hierarchy = metadata.get("geometries")
        existing_ids = set(metadata.get("geometry_ids", []))
        additions: set[str] = set()
        for index, op in enumerate(args.operations):
            target = getattr(op, "target", None)
            if isinstance(target, NamedTarget) and isinstance(hierarchy, list):
                requested = target.name.casefold()
                base_matches = [geometry for geometry in hierarchy
                                if str(geometry.get("name") or "").casefold() == requested]
                already_added = requested in {name.casefold() for name in additions}
                if len(base_matches) > 1 or already_added and not any(isinstance(x, AddGeometry) and
                    str(x.name or "").casefold() == requested for x in args.operations[:index]):
                    return _failure(ScopeError("AMBIGUOUS_TARGET", f"More than one geometry is named {target.name}.",
                        "Read the hierarchy and use the selected geometry_id; do not select by name."))
                if len(base_matches) == 0 and not already_added:
                    return _failure(ScopeError("TARGET_NOT_FOUND", f"No geometry is named {target.name} in the frozen model.",
                        "Inspect the frozen model and pass a geometry_id or a preceding local add_geometry ref."))
            if isinstance(op, AddGeometry) and op.name:
                additions.add(op.name)
            if isinstance(op, SetParameter) and isinstance(op.parameter, ParameterId):
                # A ref names one parameter in one model build. It cannot belong to a part
                # this same candidate creates, and an explicit geometry must be a part of
                # the frozen base. A unique name is resolved by the page within that part.
                if isinstance(target, NewTarget) or (isinstance(target, ExistingTarget) and existing_ids
                                                     and target.geometry_id not in existing_ids):
                    return _failure(ScopeError("PARAMETER_REF_OUT_OF_SCOPE",
                        "A parameter_ref can only address an existing geometry of the frozen model.",
                        "Re-inspect that part and use its returned parameter_ref with its geometry_id; "
                        "for a part created in this build, address the parameter by name and group."))
        operations = [op.model_dump(exclude_none=True) for op in args.operations]
        built: BuiltSnapshot = browser("candidate_create", {
            **payload(base), "model_name": base.metadata["model_name"], "operations": operations,
            "label": args.label,
        }, BuiltSnapshot)
        _verify_readback(args.operations, built.readback)
        expected_count = (base.metadata["geometry_count"] + sum(isinstance(op, AddGeometry) for op in args.operations)
                          - sum(isinstance(op, DeleteGeometry) for op in args.operations))
        if built.geometry_count != expected_count:
            raise _invalid_host(detail=f"geometry count {built.geometry_count}, expected {expected_count}")
        data = _decode(built.snapshot_base64, built.snapshot_sha256)
        if built.snapshot_sha256 == base.content_hash:
            raise ScopeError("NO_DESIGN_CHANGE", "The isolated operations did not change the captured model.",
                             "Choose a changed value or use analysis_submit on the unchanged model.")
        # Creating the same geometry twice adds a duplicate wing to the project and makes
        # the next round slower. Point at the candidate that already holds this result.
        existing = next((item for item in state.database.list_artifacts(project_id)
                         if item.project_id == project_id and item.type == _CANDIDATE_TYPE
                         and item.content_hash == built.snapshot_sha256), None)
        if existing is not None:
            raise ScopeError(
                "DUPLICATE_CANDIDATE",
                f"Candidate {existing.id[:8]} already holds exactly this geometry; a second copy was not stored.",
                f"Iterate on that candidate with design_component_edit(candidate_ref='{existing.id}', ...) "
                "instead of rebuilding from the base. Create again only for a genuinely different layout, "
                "and then change more than a label.")
        description = {"base_ref": base.id, "base_revision": base.metadata["base_revision"],
                       "model_ref": base.metadata["model_ref"], "label": args.label,
                       "geometry_count": built.geometry_count, "operations": operations,
                       **({"totals": [item.model_dump() for item in built.totals]} if built.totals else {}),
                       **({"planform": [item.model_dump() for item in built.planform]} if built.planform else {}),
                       "readback": [item.model_dump(exclude_none=True) for item in built.readback]}
        item = save(_CANDIDATE_TYPE, data, description, base.id)
        archived = _archive_candidate(runtime, item, data, args.label)
        recomputed = [{"name": parameter.name, "requested": parameter.requested,
                       "effective": parameter.actual, "geometry_id": entry.geometry_id}
                      for entry in built.readback for parameter in (entry.parameters or [])
                      if parameter.recomputed]
        drifted = [item.model_dump() for item in built.changed_after_write]
        return _result(
            "Built and checked a native candidate in an isolated OpenVSP engine; no solver run or live edits"
            + (f"; OpenVSP recomputed {len(recomputed)} derived value(s)" if recomputed else "")
            + (f"; {len(drifted)} value(s) changed after being written" if drifted else ""), {
            **description, "candidate_ref": item.id, "snapshot_sha256": item.content_hash,
            "artifact": _descriptor(item), "analysis_status": "not_run",
            **archived,
            **({"warnings": built.warnings} if built.warnings else {}),
            **({"planform": [item.model_dump() for item in built.planform]} if built.planform else {}),
            **({"totals": [item.model_dump() for item in built.totals]} if built.totals else {}),
            "keep_this_version": f"workspace_save_candidate(candidate_ref='{item.id}', "
                                 f"path='<project>/{item.metadata.get('label') or item.id[:8]}.vsp3')",
            **({"recomputed_parameters": recomputed,
                "recomputed_hint": "These values are derived in the current driver selection; change the "
                                   "driving parameter, or accept the effective values explicitly."} if recomputed else {}),
            **({"changed_after_write": drifted,
                "changed_hint": "A later operation or driver rewrote these after they were set; inspect the "
                                "candidate and report the effective values."} if drifted else {}),
            **({"changed_after_write_airfoil": [item.model_dump() for item in built.changed_after_write_airfoil]}
               if built.changed_after_write_airfoil else {}),
        }, effect="committed")

    def list_candidates(args: ListCandidates) -> ToolResult:
        items = [item for item in state.database.list_artifacts(project_id)
                 if item.project_id == project_id and item.type == _CANDIDATE_TYPE]
        items.sort(key=lambda item: item.created_at, reverse=True)
        page = items[args.offset:args.offset + args.limit]
        end = args.offset + len(page)
        return _result(f"Found {len(items)} isolated candidates; showing {args.offset + 1 if page else 0}-{end}",
                       {"candidates": [
            {"candidate_ref": item.id, "base_ref": item.metadata["base_ref"],
             "label": item.metadata["label"], "base_revision": item.metadata["base_revision"],
             "derived_from": item.metadata.get("derived_from"), "role": candidate_role(item),
             "geometry_count": item.metadata["geometry_count"], "snapshot_sha256": item.content_hash,
             **({"totals": item.metadata["totals"]} if item.metadata.get("totals") else {})}
            for item in page], "total": len(items), "offset": args.offset,
            "returned_count": len(page), "next_offset": end if end < len(items) else None})

    def compare(args: CompareCandidates) -> ToolResult:
        """Diff two stored candidates so an optimisation round has a numeric verdict."""
        first = project_snapshot(args.candidate_a)
        second = project_snapshot(args.candidate_b)
        names = args.parameter_names or ["TotalSpan", "TotalArea", "Root_Chord", "Tip_Chord"]

        def read(item: Artifact) -> dict[str, Any]:
            # The tree listing already carries each part's drivers, so one call per
            # candidate is enough. Identity is the geometry id (and a hierarchy path
            # fallback), never the display name: two Twin wings are different parts.
            reply: InspectionReceipt = browser("candidate_inspect", {
                **payload(item), "model_name": snapshot_label(item),
                "query": {"offset": 0, "limit": 50, "parameter_names": names},
            }, InspectionReceipt)
            if reply.snapshot_sha256 != item.content_hash:
                raise _invalid_host(detail="comparison read a different snapshot")
            if reply.geometries is None:
                raise _invalid_host(detail="comparison received no geometry tree")
            wanted = {name.casefold() for name in names}
            by_id = {part.id: part for part in reply.geometries}
            fleet = {part.id: part for part in (reply.fleet or [])}

            def path(part) -> tuple[str, ...]:
                names_out: list[str] = []
                seen: set[str] = set()
                current = part
                while current is not None and current.id not in seen:
                    seen.add(current.id)
                    names_out.append(current.name)
                    current = by_id.get(current.parent) if current.parent else None
                return tuple(reversed(names_out))

            parts = []
            for part in reply.geometries:
                # A name can occur on several panels. Keep every match and label it with
                # its native group instead of overwriting the previous value.
                counts = {}
                for parm in part.drivers or []:
                    if parm.name.casefold() in wanted:
                        counts[parm.name] = counts.get(parm.name, 0) + 1
                totals = {}
                for parm in part.drivers or []:
                    if parm.name.casefold() not in wanted:
                        continue
                    label = parm.group if parm.group and parm.group != parm.groupName else parm.groupName
                    key = f"{parm.name} [{label}]" if counts.get(parm.name, 0) > 1 else parm.name
                    totals[key] = parm.value
                for key, value in ((fleet.get(part.id).totals if fleet.get(part.id) else {}) or {}).items():
                    if key.casefold() in wanted or key.startswith("Total"):
                        totals.setdefault(key, value)
                parts.append({"id": part.id, "name": part.name, "path": path(part), "totals": totals})
            return {"parts": parts, "total": reply.total, "complete": len(parts) >= reply.total}

        def sweep(item: Artifact, run_id: str) -> tuple[Artifact, dict[str, Any]]:
            task = state.database.get_task(run_id)
            if (task is None or task.project_id != project_id or task.task_type != TaskType.isolated_vspaero
                    or task.status != TaskStatus.succeeded or task.payload.get("mode") != "sweep"
                    or (task.payload.get("inputs") or {}).get("snapshot_sha256") != item.content_hash):
                raise ScopeError("SWEEP_MISMATCH", "Run is not a completed isolated sweep for this candidate's snapshot.",
                                 "Pass the correct run_a and run_b from analysis_get_run.")
            matches = [evidence for evidence in state.database.list_artifacts(project_id)
                       if evidence.project_id == project_id and evidence.type == "aero_result"
                       and evidence.metadata.get("mode") == "sweep" and evidence.metadata.get("task_id") == run_id]
            if len(matches) == 1:
                evidence = matches[0]
                try:
                    raw = state.artifacts.read_bytes(evidence.content_hash)
                    if len(raw) == evidence.size_bytes and hashlib.sha256(raw).hexdigest() == evidence.content_hash:
                        record = json.loads(raw)
                        if (isinstance(record, dict) and record.get("mode") == "sweep" and record.get("provenance") == PROVENANCE
                                and record.get("inputs") == task.payload["inputs"] and isinstance(record.get("cases"), list)
                                and record["cases"] and all(isinstance(row, dict) for row in record["cases"])):
                            return evidence, record
                except (OSError, ValueError, RecursionError):
                    pass
            raise ScopeError("INVALID_EVIDENCE", "Run has missing, ambiguous or unbound solver evidence.",
                             "Choose a valid isolated sweep from analysis_get_run.")

        left, right = read(first), read(second)
        geometry: list[dict[str, Any]] = []
        used: set[str] = set()
        matched = 0
        right_by_id = {part["id"]: part for part in right["parts"]}
        for part in left["parts"]:
            other = right_by_id.get(part["id"])
            if other is None:
                # The same hierarchy path is a safe fallback; if it is shared, refuse
                # to guess and say the pair is ambiguous.
                candidates = [item for item in right["parts"]
                              if item["id"] not in used and item["path"] == part["path"]]
                if len(candidates) == 1:
                    other = candidates[0]
                elif len(candidates) > 1:
                    geometry.append({"geometry": part["name"], "geometry_id": part["id"],
                                     "path": list(part["path"]), "status": "ambiguous"})
                    continue
            if other is None:
                geometry.append({"geometry": part["name"], "geometry_id": part["id"],
                                 "path": list(part["path"]), "status": "only_in_a"})
                continue
            used.add(other["id"])
            matched += 1
            changes = {}
            for key, before in part["totals"].items():
                after = other["totals"].get(key)
                if before is None or after is None or before == after:
                    continue
                changes[key] = {"a": before, "b": after,
                                "delta": round(after - before, 6),
                                "percent": round((after - before) / before * 100, 3) if before else None}
            if changes:
                geometry.append({"geometry": part["name"], "geometry_id": part["id"],
                                 "path": list(part["path"]), "status": "changed", "parameters": changes})
        for part in right["parts"]:
            if part["id"] not in used:
                # Only report as one-sided after the id/path alignment above.
                if not any(entry["geometry_id"] == part["id"] for entry in geometry):
                    geometry.append({"geometry": part["name"], "geometry_id": part["id"],
                                     "path": list(part["path"]), "status": "only_in_b"})

        aero = None
        note = "Choose a recorded sweep for each candidate using run_a and run_b to compare aerodynamics."
        sources = None
        if args.run_a is not None and args.run_b is not None:
            art_a, record_a = sweep(first, args.run_a)
            art_b, record_b = sweep(second, args.run_b)
            aero, note = compare_sweeps(record_a, record_b, alpha=args.alpha, lift_coefficient=args.required_cl)
            sources = [{"run_id": run_id, "artifact_ref": art.id, "reference": record.get("reference"),
                        "cases": record["cases"] if aero is None else None}
                       for run_id, art, record in ((args.run_a, art_a, record_a), (args.run_b, art_b, record_b))]
        roles = {"a": candidate_role(first), "b": candidate_role(second)}
        baseline_ref = first.id if roles["a"] == "baseline" else second.id if roles["b"] == "baseline" else None
        baseline_note = (None if baseline_ref else
                         "Neither input is an original baseline; both are derived candidates. "
                         "Do not call this a baseline-vs-improvement comparison.")
        return _result(
            f"Compared {first.metadata.get('label') or first.id[:8]} → {second.metadata.get('label') or second.id[:8]}", {
            "candidate_a": first.id, "candidate_b": second.id, "roles": roles,
            "baseline_candidate": baseline_ref, "baseline_note": baseline_note,
            "geometry_count": {"a": first.metadata["geometry_count"], "b": second.metadata["geometry_count"]},
            "geometry_seen": {"a": len(left["parts"]), "b": len(right["parts"]), "matched": matched},
            "geometry_complete": bool(left["complete"] and right["complete"]),
            "geometry": geometry, "aero": aero, "aero_note": note, "aero_sources": sources,
            "save_hint": f"workspace_save_candidate(candidate_ref='{second.id}', path='<project>/v<n>.vsp3') "
                         "keeps the version you just compared.",
        })

    def inspect(args: InspectCandidate) -> ToolResult:
        item = project_snapshot(args.candidate_ref)
        reply: InspectionReceipt = browser("candidate_inspect", {
            **payload(item), "model_name": snapshot_label(item),
            "query": args.model_dump(exclude={"candidate_ref"}, exclude_none=True),
        }, InspectionReceipt)
        if args.geometry_ids is not None:
            if reply.parts is None or reply.snapshot_sha256 != item.content_hash:
                raise _invalid_host(detail="batch read returned no parts")
            returned = [part.geometry.id for part in reply.parts]
            if not set(returned) <= set(args.geometry_ids):
                raise _invalid_host(detail="batch read returned parts that were not requested")
            missing = [identifier for identifier in args.geometry_ids if identifier not in returned]
            return _result(f"Read {len(reply.parts)} of {len(args.geometry_ids)} parts in one call", {
                "candidate_ref": item.id, "snapshot_sha256": reply.snapshot_sha256,
                "parts": [part.model_dump(exclude_none=True) for part in reply.parts],
                **({"missing": missing} if missing else {})})
        end = args.offset + args.limit
        expected_next = end if end < reply.total else None
        if (reply.snapshot_sha256 != item.content_hash or reply.next_offset != expected_next
                or (reply.analysis_settings is not None) != args.include_analysis_settings
                or (reply.analysis_settings is not None and {p.name for p in reply.analysis_settings} != _ANALYSIS_READBACK_KEYS)):
            raise _invalid_host()
        expected_length = min(args.limit, max(reply.total - args.offset, 0))
        if args.geometry_id is None:
            if (reply.geometries is None or reply.geometry is not None or reply.parameters is not None
                    or len(reply.geometries) != expected_length or reply.total != item.metadata["geometry_count"]):
                raise _invalid_host()
        elif (reply.geometry is None or reply.geometry.id != args.geometry_id or reply.geometries is not None
              or reply.parameters is None or len(reply.parameters) != expected_length or reply.surfaces is None
              or (reply.section_id is not None) != (args.section is not None)
              or (args.parameter_names is not None and not {p.name.casefold() for p in reply.parameters} <= {name.casefold() for name in args.parameter_names})): 
            raise _invalid_host()
        result = reply.model_dump(exclude_none=True)
        if reply.parameters is not None:
            result["parameters"] = [{**parm.model_dump(), "parameter_ref": parm.id} for parm in reply.parameters]
        return _result("Read native data from the isolated candidate", {
            **result, "candidate_ref": item.id, "next_offset": reply.next_offset,
            "units": "Native OpenVSP values; physical units are not inferred.",
        })

    def analyze(args: AnalyzeCandidate) -> ToolResult:
        item = project_snapshot(args.candidate_ref)
        if not item.metadata["geometry_count"]:
            raise ScopeError("AVAILABLE_INPUT_REQUIRED", "The captured candidate has no geometry.", "Build a nonempty candidate.")
        conditions = args.conditions.model_dump()
        overrides = args.analysis_settings.model_dump(exclude_none=True) if args.analysis_settings is not None else {}
        name = snapshot_label(item)
        role = candidate_role(item)
        design_identity = {"candidate_ref": item.id, "candidate_label": snapshot_label(item),
                           "kind": "baseline" if item.type == _BASE_TYPE else "candidate",
                           "role": role, "derived_from": item.metadata.get("derived_from"),
                           "lineage_root_ref": lineage_root(item)}
        build: SolverBuild = browser("solver_build", {}, SolverBuild)
        reference_source = "requested" if any(key in overrides for key in ("Sref", "bref", "cref")) else "captured_defaults"
        reference_values = dict(overrides)
        if reference_source == "captured_defaults":
            try:
                inspected: InspectionReceipt = browser("candidate_inspect", {
                    **payload(item), "model_name": name,
                    "query": {"offset": 0, "limit": 1, "include_analysis_settings": True},
                }, InspectionReceipt)
                if inspected.snapshot_sha256 == item.content_hash and inspected.analysis_settings:
                    defaults = {p.name: p.value for p in inspected.analysis_settings if p.value is not None}
                    reference_values = {key: defaults[key] for key in ("Sref", "bref", "cref") if key in defaults}
            except Exception:  # noqa: BLE001 - the reference note is optional, not a reason to fail analysis
                reference_values = {}
        measured_reference = reference_check(item, reference_values)
        if measured_reference is not None:
            measured_reference["source"] = reference_source
        reference_warning = None
        if (measured_reference is not None and reference_source == "captured_defaults"
                and measured_reference["status"] != "matched"):
            reference_warning = ("Captured candidate solver references do not match its stored geometry totals. "
                                 "Pass analysis_settings with Sref/bref/cref and RefFlag=0 before trusting coefficients.")
        inputs = {"candidate_ref": item.id, "model_ref": item.metadata["model_ref"],
                  "model_name": name, "conditions": conditions, "snapshot_sha256": item.content_hash,
                  "solver_build": build.solver_build, **({"analysis_settings": overrides} if overrides else {}),
                  **({"reference_check": measured_reference} if measured_reference else {})}
        if existing := compatible_sweep(state, project_id, inputs):
            return _result("Reused a sweep for the same frozen model, conditions and solver build", {
                "run_id": existing.id, "run_status": existing.status.value,
                "inputs": existing.payload["inputs"], "design_identity": design_identity,
                "reused": True, "hint": "Read this run with analysis_get_run.",
            })
        receipt: AnalysisReceipt = browser("candidate_analyze", {
            **payload(item), "conditions": conditions, "model_name": name, "solver_build": build.solver_build,
            **({"analysis_settings": overrides} if overrides else {}),
        }, AnalysisReceipt)
        if (receipt.snapshot_sha256 != item.content_hash or receipt.model_name != name
                or receipt.solver_build != build.solver_build):
            runtime.browser_call("engineering_analysis_cancel", {"job_ref": receipt.job_ref})
            raise _invalid_host()
        try:
            task = state.runner.submit(project_id=project_id, task_type=TaskType.isolated_vspaero,
                                       payload={"mode": "sweep", "job_ref": receipt.job_ref, "inputs": inputs,
                                                "browser_session_id": runtime._browser_session, "agent_run_id": runtime._browser_run,
                                                 **({"audit_origin": origin} if (origin := solver_audit_origin()) else {})})
        except Exception:
            runtime.browser_call("engineering_analysis_cancel", {"job_ref": receipt.job_ref})
            raise
        return _result("Started VSPAERO against the exact frozen snapshot", {
            "run_id": task.id, "task_id": task.id, "run_status": task.status.value, "inputs": inputs,
            "design_identity": design_identity,
            **({"reference_check": measured_reference} if measured_reference else {}),
            **({"reference_warning": reference_warning} if reference_warning else {}),
            "hint": "Read the actual cases, convergence and metrics with analysis_get_run.",
        }, effect="queued")

    def preview(args: CandidateRef) -> ToolResult:
        item = project_artifact(args.candidate_ref, _CANDIDATE_TYPE)
        def live_ref() -> str:
            try:
                model = BrowserModel.model_validate(runtime.browser_call("engineering_model_inspect", {}))
            except Exception as error:
                raise ScopeError("HOST_OFFLINE", "The live model could not be read before preview.",
                                 "Reopen this conversation in the WebVSP tab, then retry.") from error
            if model.context.sessionId != model.identity.sessionId:
                raise ScopeError("INVALID_HOST_RESPONSE", "The browser returned inconsistent model identity.",
                                 "Read the current browser model again.")
            return _bind_model(project_id, model.identity)
        before_ref = live_ref()
        shown: PreviewReceipt = browser("candidate_preview", {
            **payload(item), "model_name": item.metadata["label"] or ("Candidate " + item.id[:8]),
        }, PreviewReceipt)
        if shown.snapshot_sha256 != item.content_hash:
            raise _invalid_host()
        after_ref = live_ref()
        if before_ref != after_ref:
            raise ScopeError("LIVE_MODEL_CHANGED", "The candidate preview replaced the live model.",
                             "Reopen the original model and retry the read-only preview.", effect="unknown")
        return _result("Opened a read-only preview of the native candidate in this browser; the live model is unchanged", {
            **shown.model_dump(), "candidate_ref": item.id, "model_ref": before_ref,
            "live_model_unchanged": True,
        })

    def apply(args: CandidateRef) -> ToolResult:
        item = project_artifact(args.candidate_ref, _CANDIDATE_TYPE)
        base = project_artifact(item.metadata["base_ref"], _BASE_TYPE)
        if base.metadata.get("source") == "blank":
            receipt: ApplyReceipt = browser("candidate_apply_new_model", {
                **payload(item), "model_name": item.metadata.get("label") or item.metadata["model_name"],
            }, ApplyReceipt, mutates=True)
            if (receipt.identity.sessionId != runtime._browser_session
                    or receipt.context.sessionId != runtime._browser_session
                    or receipt.geometry_count != item.metadata["geometry_count"]
                    or not getattr(receipt, "replaced_live_model", False)):
                raise _invalid_host("unknown")
            return _result("Created the approved design as a new model in the tab, as an unsaved edit; the previous model was replaced", {
                "candidate_ref": item.id, "snapshot_sha256": item.content_hash, "source": "blank",
                "engine_context": receipt.context.model_dump(), "replaced_live_model": True,
                "model_ref": _bind_model(project_id, receipt.identity),
                "geometry_count": receipt.geometry_count, "design_identity": candidate_summary(item),
            }, effect="committed")
        if base.metadata["identity"]["sessionId"] != getattr(runtime, "_browser_session", None):
            raise ScopeError("STALE_MODEL", "Candidate base is from a different browser session.",
                             "Capture a fresh base for the current model and rebuild the candidate.")
        receipt: ApplyReceipt = browser("candidate_apply", {
            **payload(item), "base": payload(base), "identity": base.metadata["identity"],
            "base_revision": base.metadata["base_revision"],
        }, ApplyReceipt, mutates=True)
        if (receipt.identity.sessionId != runtime._browser_session or receipt.context.sessionId != runtime._browser_session
                or receipt.identity.modelEpoch == base.metadata["identity"]["modelEpoch"]
                or receipt.context.engineRevision <= base.metadata["base_revision"]
                or receipt.geometry_count != item.metadata["geometry_count"]):
            raise _invalid_host("unknown")
        return _result("Applied the approved candidate to the live model as an unsaved edit", {
            "candidate_ref": item.id, "snapshot_sha256": item.content_hash,
            "engine_context": receipt.context.model_dump(), "model_ref": _bind_model(project_id, receipt.identity),
            "geometry_count": receipt.geometry_count, "design_identity": candidate_summary(item),
        }, effect="committed")

    def edit(args: EditComponent) -> ToolResult:
        """Apply parameter/airfoil changes on top of an existing candidate."""
        item = project_artifact(args.candidate_ref, _CANDIDATE_TYPE)
        operations = [op.model_dump(exclude_none=True) for op in args.operations]
        built: BuiltSnapshot = browser("candidate_create", {
            **payload(item), "model_name": item.metadata.get("model_name") or "candidate",
            "operations": operations, "label": args.label or item.metadata.get("label"),
        }, BuiltSnapshot)
        _verify_readback(args.operations, built.readback)
        expected = (item.metadata["geometry_count"] + sum(isinstance(op, AddGeometry) for op in args.operations)
                    - sum(isinstance(op, DeleteGeometry) for op in args.operations))
        if built.geometry_count != expected:
            raise _invalid_host()
        data = _decode(built.snapshot_base64, built.snapshot_sha256)
        if built.snapshot_sha256 == item.content_hash:
            same = ", ".join(built.already_at_value or []) or "every requested parameter"
            # Say what this means, not what was skipped: the candidate already IS the
            # requested state, so the next step is analysis or saving, not another edit.
            return _result(
                f"Candidate {item.id[:8]} already had the requested values; no new version was created",
                {
                    "candidate_ref": item.id,
                    "snapshot_sha256": item.content_hash,
                    "artifact": _descriptor(item),
                    "analysis_status": "not_run",
                    "changed": False,
                    "no_change": True,
                    "no_new_version": True,
                    "already_at_value": built.already_at_value or [],
                    "hint": "Continue from this candidate with analysis, comparison, saving, or a genuinely different edit.",
                })
        description = {"base_ref": item.metadata["base_ref"], "derived_from": item.id,
                       "base_revision": item.metadata.get("base_revision"),
                       "model_ref": item.metadata.get("model_ref"), "label": args.label,
                       "geometry_count": built.geometry_count, "operations": operations,
                       **({"totals": [entry.model_dump() for entry in built.totals]} if built.totals else {}),
                       **({"planform": [entry.model_dump() for entry in built.planform]} if built.planform else {}),
                       "readback": [entry.model_dump(exclude_none=True) for entry in built.readback]}
        created = save(_CANDIDATE_TYPE, data, description, item.id)
        archived = _archive_candidate(runtime, created, data, args.label or item.metadata.get("label"))
        recomputed = [{"name": parameter.name, "requested": parameter.requested,
                       "effective": parameter.actual, "geometry_id": entry.geometry_id}
                      for entry in built.readback for parameter in (entry.parameters or []) if parameter.recomputed]
        drifted = [item.model_dump() for item in built.changed_after_write]
        airfoil_drift = [item.model_dump() for item in built.changed_after_write_airfoil]
        return _result(
            "Edited the candidate in an isolated engine; a new version was stored"
            + (f"; {len(drifted)} value(s) changed after being written" if drifted else "")
            + (f"; {len(airfoil_drift)} airfoil value(s) changed after being written" if airfoil_drift else ""), {
            **description, "candidate_ref": created.id, "snapshot_sha256": created.content_hash,
            "artifact": _descriptor(created), "analysis_status": "not_run", "changed": True,
            **archived,
            **({"warnings": built.warnings} if built.warnings else {}),
            **({"planform": [item.model_dump() for item in built.planform]} if built.planform else {}),
            **({"totals": [item.model_dump() for item in built.totals]} if built.totals else {}),
            **({"recomputed_parameters": recomputed} if recomputed else {}),
            **({"changed_after_write": drifted,
                "changed_hint": "A later operation or driver rewrote these after they were set; report the effective values."} if drifted else {}),
            **({"changed_after_write_airfoil": airfoil_drift} if airfoil_drift else {}),
        }, effect="committed")

    def register(name: str, schema: type[BaseModel], handler: Callable, description: str, **kwargs):
        def run(raw: dict[str, Any]) -> ToolResult:
            if not project_id:
                return _failure(ScopeError("PROJECT_REQUIRED", "No project is bound.", "Open a project in WebVSP."))
            if schema is CreateCandidate:
                ref = raw.get("base_ref")
                if isinstance(ref, str) and ref.strip().startswith("model_"):
                    return _failure(ScopeError("BASE_REF_REQUIRED", "A live model_ref is not a frozen base_ref.",
                        "Call design_snapshot(model_ref), then pass its returned base_ref to design_candidate_create."))
            try:
                return handler(schema.model_validate(raw))
            except ValidationError as error:
                detail = "; ".join(f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
                                   for item in error.errors(include_input=False, include_url=False)[:4])
                return _failure(ScopeError("INVALID_ARGUMENT", detail, "Correct the arguments using the tool schema."))
            except ScopeError as error:
                return _failure(error)
        registry.register(ToolSpec(name=name, family="design", description=description,
                                   parameters=schema.model_json_schema(), **kwargs), run)

    register("design_snapshot", Snapshot, snapshot,
             "Freeze the model currently open in the tab (even when empty) without changing it. Use this only when the user wants to modify or analyse that open model; for a brand-new design from requirements use design_new_base instead. Pass model_ref from model_inspect.",
             host="page", effect="artifact")
    register("design_new_base", NewBase, new_base,
             "Start a brand-new design from an EMPTY isolated vehicle. Use this for forward design from requirements so the currently open tab model is neither read nor treated as the baseline; then create candidates from the returned base_ref and promote one with design_candidate_apply.",
             host="page", effect="artifact")
    register("design_candidate_create", CreateCandidate, create,
             "Build an isolated .vsp3 variant using ordered native operations. No live model edit or solver; displays the candidate and attempts an intermediate workspace archive. Read back the exact requested part, station, parameter, previous and actual value before saving. A recomputed value can differ from the request; an archive is not delivery to the user's path.",
             host="page", effect="artifact")
    register("design_component_edit", EditComponent, edit,
             "Edit an existing candidate in place and get a NEW version: batch up to 32 set_parameter / set_airfoil / "
             "add_section / delete_section operations "
             "against the geometries that already exist, in one isolated build with per-value readback. Use design_candidate_inspect "
             "first to read the exact parameter names, groups, active flags and limits; a failure names the offending parameter and "
             "its native limits. The result keeps lineage (derived_from) and is archived to the workspace.",
             host="page", effect="artifact")
    # Forgiving spellings: a model that says "candidate_edit" or "candidate_build" means
    # the tool above, and a failed name lookup costs a turn without teaching anything.
    for alias, target in (("design_candidate_edit", "design_component_edit"),
                          ("design_candidate_build", "design_candidate_create"),
                          ("design_edit", "design_component_edit"),
                          ("design_candidate_inspect_geometry", "design_candidate_inspect")):
        registry.alias(alias, target)
    register("design_candidate_list", ListCandidates, list_candidates,
             "List stored candidates in the current project; candidates have no implicit scores.", effect="read")
    register("design_candidate_compare", CompareCandidates, compare,
             "Diff two stored candidates, or a base snapshot against a candidate, numerically. Parts are matched by native geometry identity and hierarchy path, never by display name; geometry_seen and geometry_complete report the coverage. Pass explicit run_a and run_b for aerodynamic deltas at an equal angle or required CL. The tool checks common solver, flow and reference quantities, and reports raw evidence and no deltas if incompatible.",
             effect="read")
    register("design_candidate_inspect", InspectCandidate, inspect,
             "Read a frozen candidate or base snapshot's native geometry tree, cross-section indices and numeric parameter catalogue. To learn what a geometry type accepts, call this ONCE with parameter_names listing the 6–16 names you need (for a wing: TotalSpan, TotalArea, Root_Chord, Tip_Chord, Taper, Sweep, X_Rel_Location, Z_Rel_Location) instead of probing them one by one; a name that does not exist is reported in unmatched_parameter_names, and a name shared by several panels returns every match plus ambiguous_parameter_names. Use section or parameter_ref to disambiguate. Request 1-16 exact parameter_names together to reduce round trips, or use parameter_query for substring search. After creating a default shape, inspect it before editing. When rebuilding new geometry from the original base, use discovered names/groups with local refs rather than prior candidate IDs.",
             host="page", effect="read")
    register("design_candidate_analyze", AnalyzeCandidate, analyze,
             "Run an isolated VSPAERO alpha sweep on a built candidate or a frozen base snapshot (use base_ref for the true baseline), optionally with explicit native solver settings. Wait for any earlier sweep to complete, then read actual evidence using analysis_get_run. Does not derive speed from Mach or vice versa, or edit either stored or live geometry.",
             host="page", effect="execute", approval="auto", cost="expensive")
    register("design_candidate_preview", CandidateRef, preview,
             "Show a read-only 3D view of the exact stored candidate in the connected browser. No solver or live model edit. Use when the user wants to see the candidate before deciding whether to apply it.",
             host="page", effect="read")
    register("design_candidate_apply", CandidateRef, apply,
             "Apply the exact stored candidate to the live model only after approval and only if its original live base still matches. Replaces the live model as an unsaved edit; does not write a workspace file.",
             host="page", effect="write", approval="once")
