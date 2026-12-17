"""Design request schemas."""

from __future__ import annotations

from pydantic import Field, model_validator

from .common import Identifier, Strict
from .limits import _Name
from .operation_schemas import Section


class CandidateRef(Strict):
    candidate_ref: Identifier = Field(
        description="Frozen snapshot/candidate ref, exact literal 'live' (freezes the current live canvas), or '/work/<file>.vsp3'."
    )


class ApplyCandidate(CandidateRef):
    replacement_base_ref: Identifier | None = Field(default=None)


class InspectCandidate(CandidateRef):
    container_name: Identifier | None = None
    container_id: Identifier | None = None
    geometry_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=12)
    geometry_id: Identifier | None = Field(default=None)
    section: Section | None = None
    parameter_query: Identifier | None = Field(default=None)
    include: list[Identifier] | None = Field(
        default=None,
        max_length=8,
        description="Optional extras from ['sets', 'links', 'bbox', 'children', 'summary']. Omit on a top-level call to read paginated parts (up to limit, default 50; follow next_offset until null) with origin, full bbox, wing panels/sections, fuselage stations, mass, and named sets.",
    )
    parameter_names: list[Identifier] | None = Field(default=None, min_length=1, max_length=32)
    include_analysis_settings: bool = Field(default=False)
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=50, ge=1, le=50)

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
