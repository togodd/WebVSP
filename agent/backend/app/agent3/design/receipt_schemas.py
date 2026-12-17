"""Design receipt schemas."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from .common import Identifier, Number, Strict
from .live_contracts import (
    BrowserContext,
    BrowserIdentity,
    InspectionAirfoil,
    SemanticGeometry,
)


class PartSummary(Strict):
    type: Identifier
    dimensions: dict[str, Number]
    airfoil_brief: list[InspectionAirfoil] | None = Field(default=None, max_length=2)
    control_count: int = Field(ge=0)
    stored_mass_kg: Number | None = None
    copies: int | None = Field(default=None, ge=1)
    symmetry: str | None = None
    point_mass_per_copy_kg: Number | None = None
    rotation_deg: list[Number] | None = Field(default=None, min_length=3, max_length=3)
    panels: list[dict[str, Number | str | None]] | None = Field(default=None, max_length=16)
    sections: list[dict[str, Number | str | None]] | None = Field(default=None, max_length=16)


class CatalogGeometry(Strict):
    id: Identifier
    type: Identifier
    name: str
    # A top-level part has no parent; treat "absent" and "null" the same way.
    parent: Identifier | None = None
    # Model-space origin of the part: lets a caller verify the layout it intended
    # (wing sitting on the fuselage, tail at the right arm) instead of assuming it.
    origin: list[float] | None = Field(default=None, min_length=3, max_length=3)
    # Full-symmetry world-coordinate bounding box across all surface copies.
    bbox: BBox | None = None
    # The handful of parameters worth setting on this part, so a caller does not have to
    # discover them one substring query at a time.
    drivers: list[CatalogParameter] | None = Field(default=None, max_length=64)
    # True when this part's bounding box misses its parent: the numbers place it in
    # space next to the aircraft instead of on it.
    detached: bool | None = None
    summary: PartSummary | None = None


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


class InspectionSet(Strict):
    index: int = Field(ge=0, le=999)
    name: str
    geometry_ids: list[Identifier] = Field(default_factory=list, max_length=512)


class InspectionControlGroup(Strict):
    id: Identifier
    name: str
    ActiveFlag: Number | None = None
    gains: dict[str, Number]


class VehiclePart(Strict):
    id: Identifier
    name: str
    summary: PartSummary


class VehicleSummary(Strict):
    named_sets: list[InspectionSet] = Field(max_length=64)
    control_groups: list[InspectionControlGroup] = Field(max_length=32)
    vspaero_brief: dict[str, Number]
    mass_scope: str
    total_stored_mass_kg: Number | None = None
    geometries: list[VehiclePart] | None = Field(default=None, max_length=50)
    adv_links: list[dict] | None = Field(default=None, max_length=32)
    var_presets: list[dict] | None = Field(default=None, max_length=32)
    modes: list[dict] | None = Field(default=None, max_length=32)
    truncated: bool | None = None


class InspectionLink(Strict):
    id: Identifier
    source: Identifier
    target: Identifier
    scale: Number
    offset: Number


class InspectionReceipt(Strict):
    snapshot_sha256: str
    container_id: Identifier | None = None
    container_name: str | None = None
    parts: list[InspectPart] | None = Field(default=None, max_length=12)
    geometries: list[CatalogGeometry] | None = Field(default=None, max_length=50)
    geometry: CatalogGeometry | None = None
    semantic_summary: SemanticGeometry | None = None
    vehicle_summary: VehicleSummary | None = None
    missing: list[str] | None = Field(default=None, max_length=64)
    section_id: Identifier | None = None
    surfaces: list[CatalogSurface] | None = None
    parameters: list[CatalogParameter] | None = Field(default=None, max_length=50)
    # A name that occurs on several panels is returned as every match, never last-one-wins.
    ambiguous_parameter_names: list[Identifier] | None = Field(
        default=None, max_length=32
    )
    unmatched_parameter_names: list[Identifier] | None = Field(
        default=None, max_length=32
    )
    # Native child geometry IDs when include=["children"] asked for them.
    children: list[Identifier] | None = Field(default=None, max_length=128)
    # Native named-set membership when include=["sets"] asked for it.
    sets: list[InspectionSet] | None = Field(default=None, max_length=64)
    links: list[InspectionLink] | None = Field(default=None, max_length=50)
    # World-coordinate bounds of the queried geometry when include=["bbox"] asked for them.
    bbox: BBox | None = None
    # Every part's origin and headline totals, so one call describes the whole aircraft.
    fleet: list[FleetPart] | None = Field(default=None, max_length=24)
    analysis_settings: list[CatalogParameter] | None = Field(
        default=None, max_length=32
    )
    total: int = Field(ge=0)
    next_offset: int | None = Field(default=None, ge=0)


class NativeSnapshot(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    model_name: str
    geometry_count: int = Field(ge=0)
    geometry_types: list[Identifier]
    snapshot_sha256: str
    snapshot_base64: str | None = None
    snapshot_size: int | None = Field(default=None, ge=0)


class SnapshotChunk(Strict):
    data_base64: str
    eof: bool
    size: int = Field(ge=1)


class SolverBuild(Strict):
    solver_build: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class ApplyReceipt(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    geometry_count: int = Field(ge=0)
    model_name: str | None = None
    replaced_live_model: bool | None = None
