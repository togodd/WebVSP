"""Design receipt schemas."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator

from .common import Identifier, Number, Strict
from .limits import _MAX_OPERATIONS, _LocalRef
from .live_contracts import (
    BrowserContext,
    BrowserIdentity,
    InspectionAirfoil,
    SemanticGeometry,
)
from .operation_schemas import Section


class PartSummary(Strict):
    type: Identifier
    dimensions: dict[str, Number]
    airfoil_brief: list[InspectionAirfoil] | None = Field(default=None, max_length=2)
    control_count: int = Field(ge=0)
    stored_mass_kg: Number | None = None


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
    kind: Literal[
        "set_airfoil_profile", "set_driver_group", "rescale_wing", "add_geometry_analysis", "add_fea_struct", "add_fea_part", "configure_actuator_disk", "batch_set_parameters", "set_geom_set", "set_mass_props", "transform_geometry", "add_parm_link", "add_control_surface",
        "add_geometry",
        "set_parameter",
        "set_container_parameter",
        "set_airfoil",
        "add_section",
        "delete_section",
        "rename_geometry",
        "reparent_geometry",
        "delete_geometry",
        "vspaero_auto_group",
        "vspaero_group_name",
        "vspaero_add_all",
        "vspaero_ref_wing",
        "set_section_shape",
    ]
    geometry_id: Identifier | None = None
    container_id: Identifier | None = None
    container_name: str | None = None
    ref: _LocalRef | None = None
    type: Identifier | None = None
    name: str | None = None
    section_id: Identifier | None = None
    resolved_section: Section | None = None
    section_resolution: (
        Literal["explicit", "group_suffix", "single_wing_panel", "ghost_panel_redirect"]
        | None
    ) = None
    naca4: str | None = None
    details: dict | None = None
    parameters: list[ReadParameter] | None = Field(default=None, max_length=128)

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
    snapshot_base64: str | None = None
    snapshot_size: int | None = Field(default=None, ge=0)
    geometry_count: int = Field(ge=0)
    readback: list[ReadOperation] = Field(min_length=1, max_length=_MAX_OPERATIONS)
    # Final whole-wing native totals, so a build receipt can be checked without
    # spending another inspect call (and without trusting a level parameter).
    totals: list[MeasuredTotals] | None = Field(default=None, max_length=24)
    # A later operation or driver may rewrite an earlier value; that is reported,
    # not a failed build.
    changed_after_write: list[WriteDrift] = Field(
        default_factory=list, max_length=_MAX_OPERATIONS
    )
    changed_after_write_airfoil: list[AirfoilDrift] = Field(
        default_factory=list, max_length=_MAX_OPERATIONS
    )
    already_at_value: list[str] | None = Field(default=None, max_length=_MAX_OPERATIONS)
    warnings: list[str] | None = Field(default=None, max_length=16)
    planform: list[MeasuredPlanform] | None = Field(default=None, max_length=24)
    adv_link_readback: list[dict] | None = Field(default=None, max_length=64)
    configuration_counts: dict[str, int] | None = None


class SolverBuild(Strict):
    solver_build: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class ApplyReceipt(Strict):
    identity: BrowserIdentity
    context: BrowserContext
    geometry_count: int = Field(ge=0)
    model_name: str | None = None
    replaced_live_model: bool | None = None
