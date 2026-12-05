"""Design operation schemas."""

from __future__ import annotations
import re
from typing import Annotated, Literal
from pydantic import Field, field_validator, model_validator
from app.agent3.engineering_tools import (
    Identifier,
    Number,
    Strict,
)

from .limits import _LocalRef, _Name


_NACA4 = re.compile(r"^(?:00|[1-9][1-9])(?:0[1-9]|[1-9][0-9])$")


def _naca_code(value: str) -> str:
    """Validate a NACA designation, naming the real limitation when it is not four digits."""
    text = re.sub(r"^naca(?:4:|-|\s+)", "", str(value).strip(), flags=re.IGNORECASE).strip()
    if _NACA4.fullmatch(text):
        return text
    if re.fullmatch(r"\d{5}", text):
        raise ValueError(
            f"NACA {text} is a five-digit section and requires the typed native profile. "
            "Use profile={family:'naca5', code:'23015'} for native five-digit sections, or coordinates/CST for reflex sections."
        )
    if re.fullmatch(r"\d", text) or len(text) > 5:
        raise ValueError(
            f"{text!r} is not a NACA designation this build accepts; give four digits such as 2412."
        )
    raise ValueError(
        f"{text!r} is not a valid four-digit NACA code (first two digits digits of camber, last two thickness)."
    )


class Snapshot(Strict):
    model_ref: Identifier = Field(
        description="From vsp_inspect(action='live'), including when the live model is empty."
    )

    name: _Name | None = Field(default=None, description="Optional label for the frozen base.")


class ExistingTarget(Strict):
    geometry_id: Identifier


class NewTarget(Strict):
    ref: _LocalRef = Field(
        description="Local ref of an earlier add_geometry operation in the same candidate."
    )


class NamedTarget(Strict):
    name: str = Field(
        min_length=1,
        max_length=120,
        description="Exact name, allowed only when case-insensitively unique. For same-named parts inspect the hierarchy and pass the confirmed geometry_id.",
    )


Target = ExistingTarget | NewTarget | NamedTarget


class Section(Strict):
    surface_index: int = Field(ge=0, le=999)
    section_index: int = Field(
        ge=0,
        le=999,
        description="Zero-based native station index, including wing station 0.",
    )


class ParameterId(Strict):
    parameter_ref: Identifier


class ParameterName(Strict):
    name: Identifier
    group: Identifier | None = Field(
        default=None,
        description="Exact native group (internal or display) if needed to disambiguate.",
    )


class AddGeometry(Strict):
    kind: Literal["add_geometry"]
    ref: _LocalRef
    type: Identifier = Field(
        description="An exact type name from workspace(action='freeze_live').geometry_types (the engine's own list), e.g. WING, FUSELAGE, POD, STACK, PROP."
    )
    name: _Name | None = None
    parent: Target | None = None
    note: str | None = Field(
        default=None,
        max_length=200,
        description="Free-text remark; ignored by the build.",
    )


class SetParameter(Strict):
    kind: Literal["set_parameter"]
    # ``parameter_ref`` is meaningful only in the model instance that produced it.
    # Keep the full observed name/group pair available for readback validation.
    """Set one scoped native parameter and require the value to read back on that exact part and section."""
    note: str | None = Field(
        default=None,
        max_length=200,
        description="Free-text remark; ignored by the build.",
    )
    target: Target | None = Field(
        default=None,
        description="Optional for exact parameter_ref IDs; required for names.",
    )
    section: Section | None = Field(
        default=None,
        description="Native station for panel inputs; omit for targetless parameter_ref. Station 0 is root airfoil.",
    )
    parameter: ParameterId | ParameterName = Field(
        description="Use the exact scoped native parameter. For leading-edge sweep when Sweep_Location is 0, use name=Sweep, group=XSec and the chosen wing panel. Never substitute a whole-wing size or Sec_Sweep for that angle."
    )
    value: Number | None = Field(
        default=None,
        description="Absolute value in the parameter's native OpenVSP units. Give this, or one of the deltas below.",
    )
    # Fine tuning without a read-first round trip: the page resolves the current value.
    delta: Number | None = Field(
        default=None,
        description="Add this amount to the current value (native units), e.g. -0.02.",
    )
    delta_percent: Number | None = Field(
        default=None,
        description="Scale the current value by this percentage, e.g. 5 means +5%.",
    )

    @model_validator(mode="after")
    def expand_section_group(self):
        if self.target is None and not isinstance(self.parameter, ParameterId):
            raise ValueError("A name-based set_parameter requires target.")
        if self.target is None and self.section is not None:
            raise ValueError("A targetless parameter_ref already identifies its station; omit section.")
        given = [
            name
            for name, present in (
                ("value", self.value is not None),
                ("delta", self.delta is not None),
                ("delta_percent", self.delta_percent is not None),
            )
            if present
        ]
        if len(given) != 1:
            raise ValueError("Give exactly one of value, delta or delta_percent.")
        if self.delta_percent is not None and self.delta_percent <= -100:
            raise ValueError("delta_percent must be greater than -100.")
        # The agent often spells a wing station as the native display group
        # XSec_1. Normalize that to an explicit section before the browser
        # build. Otherwise Taper/Sweep look ambiguous when both XSec_0 and
        # XSec_1 exist, and the build fails before it can read the parameter.
        if self.section is None and isinstance(self.parameter, ParameterName):
            match = re.fullmatch(
                r"(?:XSec|WingSect|Section)_(\d+)", self.parameter.group or ""
            )
            if match:
                self.section = Section(
                    surface_index=0, section_index=int(match.group(1))
                )
                self.parameter.group = "XSec"
        return self


class SetContainerParameter(Strict):
    kind: Literal["set_container_parameter"]
    container_name: Identifier | None = None
    container_id: Identifier | None = None
    parameter: ParameterId | ParameterName
    value: Number
    note: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def exact_container(self):
        if (self.container_name is None) == (self.container_id is None):
            raise ValueError("Use exactly one container_name or inspected container_id")
        return self


class SetAirfoil(Strict):
    kind: Literal["set_airfoil"]
    note: str | None = Field(
        default=None,
        max_length=200,
        description="Free-text remark; ignored by the build.",
    )
    target: Target
    section: Section
    naca4: str | None = Field(default=None,
        description="Compatibility four-digit shorthand. Use profile for all native airfoil families."
    )
    profile: 'AirfoilProfile | None' = None

    @field_validator("naca4")
    @classmethod
    def four_digit_only(cls, value: str | None) -> str | None:
        return _naca_code(value) if value is not None else None

    @model_validator(mode='after')
    def one_profile(self):
        if (self.naca4 is None) == (self.profile is None):
            raise ValueError('Give exactly one profile or compatibility naca4')
        return self


class AddSection(Strict):
    kind: Literal["add_section"]
    target: Target
    section: Section | None = Field(
        default=None, description="Surface selector. section_index anchors insertion after that station unless index is given."
    )
    shape: int | None = Field(
        default=None,
        ge=0,
        le=30,
        description="Native XSec curve type; 7 is a four-series airfoil.",
    )
    index: int | None = Field(
        default=None,
        ge=1,
        le=999,
        description="Index of new internal station. Default inserts before the final station.",
    )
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
    parent: ExistingTarget | None = Field(
        default=None, description="New parent, or omit to move to the top level."
    )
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
    shape: int = Field(
        ge=0,
        le=30,
        description="Native XSec type: 0 point, 1 circle, 2 ellipse, 6/7 airfoil.",
    )
    note: str | None = Field(default=None, max_length=200)


class BatchValue(Strict):
    parameter_ref: Identifier
    value: Number


class FiveDigitProfile(Strict):
    family: Literal["naca5"]
    code: str = Field(pattern=r"^[1-6][1-5]0(?:0[1-9]|[1-9][0-9])$", description="Native non-reflex five-digit NACA code. Reflex sections require CST/coordinate input.")


class FourDigitProfile(Strict):
    family: Literal['naca4']
    code: str

    @field_validator('code')
    @classmethod
    def valid_code(cls, value):
        return _naca_code(value)


class SixSeriesProfile(Strict):
    family: Literal["six_series"]
    series: Literal["63", "64", "65", "66", "67", "63A", "64A", "65A"]
    thickness_ratio: Number = Field(gt=0, le=.5)
    ideal_cl: Number = Field(ge=0, le=2)
    a: Number = Field(default=1, ge=0, le=1, description="A-series fixes this to 0.8 natively.")


class CstProfile(Strict):
    family: Literal["cst"]
    upper: list[Number] = Field(min_length=2, max_length=32)
    lower: list[Number] = Field(min_length=2, max_length=32)


class AnalyticProfile(Strict):
    family: Literal["biconvex", "wedge"]
    thickness_ratio: Number = Field(gt=0, le=.5)


class CoordinateProfile(Strict):
    family: Literal["coordinates"]
    data: str = Field(min_length=1, max_length=256_000, description="Selig/Lednicer .dat file contents, parsed by native OpenVSP.")


class ModifiedFourProfile(Strict):
    family: Literal['naca4_modified']
    thickness_ratio: Number = Field(gt=0, le=.5)
    camber: Number = Field(ge=0, le=.2)
    camber_location: Number = Field(gt=0, lt=1)
    thickness_location: Number = Field(ge=.2, le=.6)
    leading_edge_radius_index: Number = Field(ge=0, le=9)


class ModifiedFiveProfile(Strict):
    family: Literal['naca5_modified']
    thickness_ratio: Number = Field(gt=0, le=.5)
    ideal_cl: Number = Field(ge=0, le=2)
    camber_location: Number = Field(ge=.05, le=.25)
    thickness_location: Number = Field(ge=.2, le=.6)
    leading_edge_radius_index: Number = Field(ge=0, le=9)


class OneSixProfile(Strict):
    family: Literal['one_six_series']
    thickness_ratio: Number = Field(gt=0, le=.5)
    ideal_cl: Number = Field(ge=0, le=2)


class VktProfile(Strict):
    family: Literal['vkt']
    epsilon: Number = Field(gt=0, le=1)
    kappa: Number = Field(ge=-1, le=1)
    tau_deg: Number = Field(ge=0, le=180)


AirfoilProfile = Annotated[ModifiedFourProfile | ModifiedFiveProfile | OneSixProfile | VktProfile | FourDigitProfile | FiveDigitProfile | SixSeriesProfile | CstProfile | AnalyticProfile | CoordinateProfile, Field(discriminator='family')]
SetAirfoil.model_rebuild()


class BatchSetParameters(Strict):
    kind: Literal["batch_set_parameters"]
    target: Target
    values: list[BatchValue] = Field(min_length=1, max_length=128)


class SetGeomSet(Strict):
    kind: Literal["set_geom_set"]
    target: Target
    set_index: int | None = Field(default=None, ge=3, le=999)
    enabled: bool
    name: _Name | None = None

    @model_validator(mode="after")
    def require_set(self):
        if self.set_index is None and self.name is None:
            raise ValueError("Provide a native set index or a user set name")
        return self


class SetMassProps(Strict):
    kind: Literal["set_mass_props"]
    target: Target
    properties: dict[Literal["Density", "Mass_Area", "Shell_Flag", "PointMass", "CGx", "CGy", "CGz", "Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz"], Number] = Field(min_length=1, max_length=13,
        description="Native model mass/length units. Stored solid/shell/point-mass properties; no aircraft equipment assumptions inferred.")


class TransformGeometry(Strict):
    kind: Literal["transform_geometry"]
    target: Target
    translation: tuple[Number, Number, Number] | None = None
    rotation_deg: tuple[Number, Number, Number] | None = None

    @field_validator("translation", "rotation_deg", mode="before")
    @classmethod
    def json_array_to_vector(cls, value):
        # Strict models do not coerce JSON arrays to tuples, while the model-facing
        # schema correctly advertises a three-number array.
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def has_transform(self):
        if self.translation is None and self.rotation_deg is None:
            raise ValueError("A translation or rotation vector is required")
        return self


class AddParmLink(Strict):
    kind: Literal["add_parm_link"]
    source: Identifier
    destination: Identifier
    scale: Number = 1
    offset: Number = 0


class AddControlSurface(Strict):
    kind: Literal["add_control_surface"]
    target: Target
    name: _Name
    surface_index: int = Field(default=0, ge=0, le=31)
    u_start: Number = Field(ge=0, lt=1)
    u_end: Number = Field(gt=0, le=1)
    chord_fraction: Number = Field(gt=0, lt=1)
    deflection_mode: Literal['symmetric', 'antisymmetric', 'custom'] = 'symmetric'
    gains: list[Number] | None = Field(default=None, min_length=1, max_length=32)

    @model_validator(mode="after")
    def ordered_span(self):
        if (self.deflection_mode == 'custom') != (self.gains is not None):
            raise ValueError('Supply gains only for custom deflection mode')
        if self.u_start >= self.u_end:
            raise ValueError("Control surface u_start must precede u_end")
        return self


class SetDriverGroup(Strict):
    kind: Literal['set_driver_group']
    target: Target
    section_index: int = Field(ge=1, le=999)
    drivers: list[int] = Field(min_length=3, max_length=3, description='Three independent native WSECT_DRIVER enum values.')

    @model_validator(mode='after')
    def unique_drivers(self):
        if len(set(self.drivers)) != 3 or any(d < 0 or d > 7 for d in self.drivers):
            raise ValueError('Use three distinct native wing driver values in 0..7')
        return self


class RescaleWing(Strict):
    kind: Literal['rescale_wing']
    target: Target
    projected_span: Number = Field(gt=0, le=1e6)
    area: Number | None = Field(default=None, gt=0, le=1e12, description='Omit to preserve native TotalArea. Uses sequential TotalProjectedSpan and TotalChord updates.')


class AddGeometryAnalysis(Strict):
    kind: Literal['add_geometry_analysis']
    primary: Target
    secondary: Target


class AddFeaStruct(Strict):
    kind: Literal['add_fea_struct']
    target: Target
    surface_index: int = Field(default=0, ge=0, le=31)
    skin: bool = True


class AddFeaPart(Strict):
    kind: Literal['add_fea_part']
    target: Target
    structure_index: int = Field(ge=0, le=999)
    part_type: int = Field(ge=0, le=9, description='Native FEA_PART_TYPE enum; validate against build.')


class ConfigureActuatorDisk(Strict):
    kind: Literal['configure_actuator_disk']
    target: Target
    diameter: Number = Field(gt=0, le=1e6)
    rpm: Number = Field(gt=0, le=1e6)
    ct: Number = Field(ge=0, le=10)
    cp: Number = Field(ge=0, le=10)


Operation = Annotated[
    SetDriverGroup | RescaleWing | AddGeometryAnalysis | AddFeaStruct | AddFeaPart | ConfigureActuatorDisk | BatchSetParameters | SetGeomSet | SetMassProps | TransformGeometry | AddParmLink | AddControlSurface |
    AddGeometry
    | SetParameter
    | SetContainerParameter
    | SetAirfoil
    | AddSection
    | DeleteSectionOp
    | RenameGeometry
    | ReparentGeometry
    | DeleteGeometry
    | VspaeroAutoGroup
    | VspaeroGroupName
    | VspaeroAddAll
    | VspaeroRefWing
    | SetSectionShape,
    Field(discriminator="kind"),
]

AtomicOperation = Annotated[
    SetParameter | BatchSetParameters | SetContainerParameter | SetMassProps |
    TransformGeometry | RenameGeometry | SetGeomSet | SetDriverGroup |
    RescaleWing | AddParmLink,
    Field(discriminator="kind"),
]
