"""Live browser model identity, open, and report contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Identifier, Number, Strict


class ModelOpen(Strict):
    path: Identifier = Field(
        description="Workspace-relative .vsp3 path, e.g. 'rect.vsp3'. Never guess one."
    )


class ReportBuild(Strict):
    evidence_refs: list[Identifier] = Field(min_length=1, max_length=12)
    format: Literal["html"]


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
    adv_link_names: list[str] | None = None
    preset_groups: list[str] | None = None
    modes: list[str] | None = None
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
    ambiguous_parameter_names: list[str] | None = None
    parameter_id_sample: list[Identifier] | None = None
    sections: list[BrowserSurface] | None = None
    dimensions: list[BrowserDimension] | None = None
    missing: list[str] = Field(default_factory=list)


class BrowserBatchedGeometryRead(BrowserGeometryRead):
    section_id: Identifier | None
    unmatched_parameters: list[Identifier] | None = Field(default=None, max_length=32)
