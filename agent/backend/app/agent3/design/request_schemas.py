"""Design request schemas."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .common import Identifier, Number, Strict
from .limits import _MAX_OPERATIONS, _Name
from .operation_schemas import AtomicOperation, Section


class EditComponent(Strict):
    """Batch atomic edits against an existing candidate, producing the next version."""

    candidate_ref: Identifier = Field(
        description="Frozen base_ref or candidate_ref to edit. Returns a derived candidate."
    )
    operations: list[AtomicOperation] = Field(
        min_length=1,
        max_length=_MAX_OPERATIONS,
        description="Atomic edits against existing native geometry or parameter IDs.",
    )
    label: _Name | None = Field(default=None, description="Label for the new version.")
    decision_note: str | None = Field(
        default=None, max_length=400, description="Optional design rationale for lineage tracking."
    )


class ListCandidates(Strict):
    limit: int = Field(default=8, ge=1, le=20)
    offset: int = Field(default=0, ge=0, le=10_000)
    scope: Literal["thread", "project"] = Field(
        default="thread",
        description="Default 'thread' lists only candidates created in the current conversation; pass 'project' for cross-thread history.",
    )


class CompareCandidates(Strict):
    """Diff two stored candidates: geometry, headline dimensions, and recorded sweeps."""

    candidate_a: Identifier = Field(description="Baseline candidate_ref.")
    candidate_b: Identifier = Field(description="Candidate to compare against the baseline.")
    parameter_names: list[Identifier] | None = Field(
        default=None, min_length=1, max_length=12
    )
    evidence_a: Identifier | None = Field(default=None)
    evidence_b: Identifier | None = Field(default=None)
    alpha: Number | None = Field(default=None)
    required_cl: Annotated[Number, Field(gt=0)] | None = Field(default=None)

    @model_validator(mode="after")
    def common_target(self):
        if (self.evidence_a is None) != (self.evidence_b is None):
            raise ValueError("Provide both evidence_a and evidence_b.")
        if self.alpha is not None and self.required_cl is not None:
            raise ValueError("Compare at either equal alpha or required CL, not both.")
        if self.evidence_a is None and (self.alpha is not None or self.required_cl is not None):
            raise ValueError("Provide both evidence refs to compare aerodynamics.")
        return self


class CandidateRef(Strict):
    candidate_ref: Identifier


class ApplyCandidate(CandidateRef):
    replacement_base_ref: Identifier | None = Field(default=None)


class InspectCandidate(CandidateRef):
    container_name: Identifier | None = None
    container_id: Identifier | None = None
    geometry_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=12)
    geometry_id: Identifier | None = Field(default=None)
    section: Section | None = None
    parameter_query: Identifier | None = Field(default=None)
    include: list[Identifier] | None = Field(default=None, max_length=8)
    parameter_names: list[Identifier] | None = Field(default=None, min_length=1, max_length=32)
    include_analysis_settings: bool = Field(default=False)
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=20, ge=1, le=50)

    @model_validator(mode="after")
    def geometry_scope(self):
        if self.include == ["links"] and (
            self.include_analysis_settings
            or any((
                self.container_id, self.container_name, self.geometry_id,
                self.geometry_ids, self.section, self.parameter_query, self.parameter_names,
            ))
        ):
            raise ValueError("Use include=['links'] alone with optional offset and limit")
        if self.container_id is not None or self.container_name is not None:
            if (
                (self.container_id is not None and self.container_name is not None)
                or self.geometry_id is not None
                or self.geometry_ids is not None
                or self.section is not None
            ):
                raise ValueError("Use one native container selector without geometry/section selectors")
            return self
        if self.geometry_ids is not None and (self.geometry_id is not None or self.section is not None):
            raise ValueError("Use geometry_ids for a batch read, or geometry_id with a section, not both.")
        if (
            self.geometry_id is None
            and self.geometry_ids is None
            and (self.section is not None or self.parameter_query is not None or self.parameter_names is not None)
        ):
            raise ValueError(
                "A geometry_id is required for section or parameter queries. Call inspect with no "
                "geometry_id first to list the candidate's geometries and their ids."
            )
        if self.parameter_names is not None:
            seen: set[str] = set()
            unique: list[str] = []
            for name in self.parameter_names:
                key = name.casefold()
                if key not in seen:
                    seen.add(key)
                    unique.append(name)
            self.parameter_names = unique
        return self


class NewBase(Strict):
    name: _Name | None = Field(default=None)


class BlankBase(Strict):
    geometry_count: int = Field(ge=0, le=0)
    geometry_types: list[Identifier]
    snapshot_sha256: str
    snapshot_base64: str | None = None
    snapshot_size: int | None = Field(default=None, ge=0)
