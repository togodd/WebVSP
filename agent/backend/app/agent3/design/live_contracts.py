"""Live browser model/geometry inspection and artifact/report contracts."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator

from .common import _MAX_TEXT_BYTES, GeometryField, Identifier, Number, Strict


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
        description="Station coordinates from the selected surface: surface_index and section_index. Use section OR section_id, not both.",
    )
    section_id: Identifier | None = Field(
        default=None,
        description="Alternative to section: opaque station ID from sections[].xsecs.",
    )
    parameter_names: list[Identifier] | None = Field(
        default=None,
        min_length=1,
        max_length=32,
        description="Exact native names (case-insensitive).",
    )
    parameter_query: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Case-insensitive substring search over name/group/container when the exact name is unknown.",
    )

    @model_validator(mode="before")
    @classmethod
    def recover_explicit_station_address(cls, args: Any) -> Any:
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
        if "include" not in self.model_fields_set and (
            self.parameter_names or self.parameter_query
        ):
            self.include = ["parameters"]
        if self.section is not None and self.section_id is not None:
            raise ValueError("Pass section or section_id, not both.")
        return self


class ReportBuild(Strict):
    evidence_refs: list[Identifier] = Field(min_length=1, max_length=12)
    format: Literal["html"]


class ArtifactRange(Strict):
    start: int = Field(default=0, ge=0, le=_MAX_TEXT_BYTES)
    length: int = Field(default=2000, ge=1, le=8000)
    line_start: int | None = Field(default=None, ge=1, le=100_000, description="Optional 1-based start line for text artifacts.")
    line_count: int | None = Field(default=None, ge=1, le=300, description="Optional line count when line_start is given.")

    @model_validator(mode="before")
    @classmethod
    def normalize_count_alias(cls, data: Any):
        if isinstance(data, dict) and ("count" in data or "end" in data):
            out = dict(data)
            if "count" in out:
                cnt = out.pop("count")
                if "line_start" in out and "line_count" not in out:
                    out["line_count"] = cnt
                elif "length" not in out:
                    out["length"] = cnt
            if "end" in out:
                end_v = out.pop("end")
                if "length" not in out and isinstance(end_v, int):
                    start_v = out.get("start", 0) if isinstance(out.get("start"), int) else 0
                    out["length"] = max(1, min(8000, end_v - start_v))
            return out
        return data


class ArtifactGet(Strict):
    artifact_ref: Identifier
    range: ArtifactRange | None = None
    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="Optional dotted JSON path with array indices, e.g. data.stability[0].fields.CL_Total.",
    )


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
    ambiguous_parameter_names: list[str] | None = None
    parameter_id_sample: list[Identifier] | None = None
    sections: list[BrowserSurface] | None = None
    dimensions: list[BrowserDimension] | None = None
    missing: list[str] = Field(default_factory=list)


class BrowserBatchedGeometryRead(BrowserGeometryRead):
    section_id: Identifier | None
    unmatched_parameters: list[Identifier] | None = Field(default=None, max_length=32)
