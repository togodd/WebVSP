"""Design request schemas."""

from __future__ import annotations
from typing import Annotated
from pydantic import Field, field_validator, model_validator
from app.agent3.engineering_tools import (
    AlphaSweep,
    Identifier,
    Number,
    Strict,
)

from .limits import _MAX_OPERATIONS, _Name
from .operation_schemas import AddGeometry, NewTarget, Operation, Section


def _normalize_operation_input(value):
    """Accept legacy ``op`` and unambiguous ID-only set_parameter shorthand."""
    if not isinstance(value, dict):
        return value
    operation = dict(value)
    if "kind" not in operation and isinstance(operation.get("op"), str):
        operation["kind"] = operation.pop("op")
    if (
        operation.get("kind") == "set_parameter"
        and "parameter" not in operation
        and isinstance(operation.get("parameter_ref"), str)
    ):
        operation["parameter"] = {
            "parameter_ref": operation.pop("parameter_ref"),
        }
    return operation


class CreateCandidate(Strict):
    base_ref: Identifier = Field(
        pattern=r"^(?:base_)?[0-9a-f]{32}$",
        description="The frozen base_… token returned by design_snapshot (current open model) or design_new_base (empty vehicle). Pass exactly that return value before building. Never pass a model_ref, geometry_id, or local ref.",
    )
    operations: list[Operation] = Field(min_length=1, max_length=_MAX_OPERATIONS)

    @field_validator("operations", mode="before")
    @classmethod
    def one_operation_is_a_list(cls, value):
        # A single operation object is an obvious slip; wrapping it is unambiguous.
        if isinstance(value, dict):
            return [_normalize_operation_input(value)]
        if isinstance(value, list):
            return [_normalize_operation_input(item) for item in value]
        return value

    label: _Name | None = None

    @model_validator(mode="after")
    def validate_order(self):
        refs = set()
        for op in self.operations:
            if isinstance(op, AddGeometry):
                if (
                    op.parent is not None
                    and isinstance(op.parent, NewTarget)
                    and op.parent.ref not in refs
                ):
                    raise ValueError(
                        "Local geometry refs must refer to a preceding add_geometry operation."
                    )
                if op.ref in refs:
                    raise ValueError("Every add_geometry ref must be unique.")
                refs.add(op.ref)
                continue
            target = getattr(op, "target", None)
            if isinstance(target, NewTarget) and target.ref not in refs:
                raise ValueError(
                    "Local geometry refs must refer to a preceding add_geometry operation."
                )
        return self


class EditComponent(Strict):
    """Batch edits against an existing candidate, producing the next version."""

    @field_validator("operations", mode="before")
    @classmethod
    def one_operation_is_a_list(cls, value):
        if isinstance(value, dict):
            return [_normalize_operation_input(value)]
        if isinstance(value, list):
            return [_normalize_operation_input(item) for item in value]
        return value

    candidate_ref: Identifier = Field(
        description="Candidate to edit; the result is a new candidate derived from it."
    )
    operations: list[Operation] = Field(
        min_length=1,
        max_length=_MAX_OPERATIONS,
        description="Native operations against a frozen candidate, including topology edits. "
        "Every target is a geometry_id (or a local ref declared earlier in this list).",
    )
    label: _Name | None = Field(
        default=None, description="Label for the new version, e.g. v2_washout."
    )


class ListCandidates(Strict):
    limit: int = Field(default=8, ge=1, le=20)
    offset: int = Field(default=0, ge=0, le=10_000)


class CompareCandidates(Strict):
    """Diff two stored candidates: geometry, headline dimensions, and recorded sweeps."""

    candidate_a: Identifier = Field(description="Baseline candidate_ref.")
    candidate_b: Identifier = Field(
        description="Candidate to compare against the baseline."
    )
    parameter_names: list[Identifier] | None = Field(
        default=None,
        min_length=1,
        max_length=12,
        description="Native parameters to compare per geometry, e.g. TotalSpan, TotalArea, Root_Chord.",
    )
    run_a: Identifier | None = Field(
        default=None, description="Completed analysis run ID for candidate A."
    )
    run_b: Identifier | None = Field(
        default=None, description="Completed analysis run ID for candidate B."
    )
    evidence_a: Identifier | None = Field(default=None, description="Native analysis or native-coupled mission artifact for A; pair with evidence_b.")
    evidence_b: Identifier | None = Field(default=None, description="Same analysis type for B; incompatible conditions return no deltas.")
    alpha: Number | None = Field(
        default=None,
        description="Equal-angle comparison; with no target uses the common angle closest to zero.",
    )
    required_cl: Annotated[Number, Field(gt=0)] | None = Field(
        default=None,
        description="Compare at the mission's required CL (assumes shared dynamic pressure and requires common Sref).",
    )

    @model_validator(mode="after")
    def common_target(self):
        if (self.evidence_a is None) != (self.evidence_b is None):
            raise ValueError("Provide both evidence_a and evidence_b.")
        if self.evidence_a is not None and self.run_a is not None:
            raise ValueError("Choose native evidence refs or legacy run IDs, not both.")
        if (self.run_a is None) != (self.run_b is None):
            raise ValueError(
                "Provide both run_a and run_b, or neither for a geometry-only comparison."
            )
        if self.alpha is not None and self.required_cl is not None:
            raise ValueError("Compare at either equal alpha or required CL, not both.")
        if self.run_a is None and self.evidence_a is None and (
            self.alpha is not None or self.required_cl is not None
        ):
            raise ValueError("Provide both run IDs to compare aerodynamics.")
        return self


class CandidateRef(Strict):
    candidate_ref: Identifier
    # Models sometimes echo a field from another tool; ignoring it beats spending a turn.
    artifact_ref: str | None = Field(
        default=None,
        max_length=200,
        description="Ignored; accepted for compatibility with candidate listings.",
    )


class InspectCandidate(CandidateRef):
    container_name: Identifier | None = None
    container_id: Identifier | None = None
    geometry_ids: list[Identifier] | None = Field(
        default=None,
        min_length=1,
        max_length=12,
        description="Read several parts in ONE call (preferred for a whole-aircraft check): each part comes back with its "
        "drivers, surfaces and bounding box. Omit both ids to list the tree.",
    )
    geometry_id: Identifier | None = Field(
        default=None,
        description="If omitted, list the candidate's geometries. Pass a returned ID to discover parameters and sections.",
    )
    section: Section | None = None
    parameter_query: Identifier | None = Field(
        default=None,
        description="Optional substring of the native parameter name or group.",
    )
    include: list[Identifier] | None = Field(
        default=None,
        max_length=8,
        description="Ignored; accepted for symmetry with model geometry inspection.",
    )
    parameter_names: list[Identifier] | None = Field(
        default=None,
        min_length=1,
        max_length=32,
        description="Optional exact native parameter names, returned together in one bounded call.",
    )
    include_analysis_settings: bool = Field(
        default=False,
        description="Also read captured VSPAERO override defaults and native limits.",
    )
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=20, ge=1, le=50, description="Page size, at most 50.")

    @model_validator(mode="after")
    def geometry_scope(self):
        if self.container_id is not None or self.container_name is not None:
            if ((self.container_id is not None and self.container_name is not None)
                    or self.geometry_id is not None or self.geometry_ids is not None or self.section is not None):
                raise ValueError("Use one native container selector without geometry/section selectors")
            return self
        if self.geometry_ids is not None and (
            self.geometry_id is not None or self.section is not None
        ):
            raise ValueError(
                "Use geometry_ids for a batch read, or geometry_id with a section, not both."
            )
        if (
            self.geometry_id is None
            and self.geometry_ids is None
            and (
                self.section is not None
                or self.parameter_query is not None
                or self.parameter_names is not None
            )
        ):
            raise ValueError(
                "A geometry_id is required for section or parameter queries. Call inspect with no "
                "geometry_id first to list the candidate's geometries and their ids."
            )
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


class AnalysisSettings(Strict):
    MachStart: Annotated[Number, Field(ge=0, le=5)] | None = None
    BetaStart: Annotated[Number, Field(ge=-180, le=180)] | None = None
    ReCref: Annotated[Number, Field(gt=0, le=1e12)] | None = None
    Vinf: Annotated[Number, Field(ge=0, le=1e6)] | None = Field(
        default=None,
        description="Freestream speed in the model's consistent native units; does not derive Mach or Reynolds number.",
    )
    Rho: Annotated[Number, Field(gt=0, le=1e3)] | None = Field(
        default=None, description="Density in the model's consistent native units."
    )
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
    RefFlag: int | None = Field(
        default=None,
        ge=0,
        le=1,
        description="VSPAERO reference mode: 0 selects manual reference dimensions; 1 uses automatic geometry references. Explicit Sref/bref/cref require 0.",
    )
    GeomSet: int | None = Field(
        default=None,
        ge=-1,
        le=999,
        description="VSPAERO thick-geometry set index; 0=all, 1=shown, -1=none.",
    )
    ThinGeomSet: int | None = Field(
        default=None,
        ge=-1,
        le=999,
        description="VSPAERO thin-geometry set index; use -1 (none) when thick and thin sets overlap.",
    )


class AnalyzeCandidate(CandidateRef):
    candidate_ref: Identifier = Field(
        description="A candidate_ref, or the base_ref of a frozen snapshot for a true baseline analysis."
    )
    conditions: AlphaSweep
    analysis_settings: AnalysisSettings | None = Field(
        default=None,
        description="Explicit isolated native solver overrides. Omitted values come from the frozen candidate. Reference dimensions require manual reference mode.",
    )


class NewBase(Strict):
    name: _Name | None = Field(
        default=None, description="Optional label for the new empty base."
    )


class BlankBase(Strict):
    geometry_count: int = Field(
        ge=0, le=0, description="A new base contains no geometry."
    )
    geometry_types: list[Identifier]
    snapshot_sha256: str
    snapshot_base64: str | None = None
    snapshot_size: int | None = Field(default=None, ge=0)
