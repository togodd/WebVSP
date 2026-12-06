"""Atomic design edit operation schemas exposed via vsp_edit."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .common import Identifier, Number, Strict
from .limits import _Name


class Snapshot(Strict):
    model_ref: Identifier | None = Field(
        default=None,
        description="Optional model_ref from vsp_inspect(action='live'); omitted freezes the current bound tab's live model.",
    )
    name: _Name | None = Field(default=None, description="Optional label for the frozen base.")


class ExistingTarget(Strict):
    geometry_id: Identifier


class NamedTarget(Strict):
    name: str = Field(
        min_length=1,
        max_length=120,
        description="Exact name, allowed only when case-insensitively unique.",
    )


Target = ExistingTarget | NamedTarget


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


class SetParameter(Strict):
    """Set one scoped native parameter and require exact native readback."""

    kind: Literal["set_parameter"]
    note: str | None = Field(default=None, max_length=200)
    target: Target | None = Field(default=None)
    section: Section | None = Field(default=None)
    parameter: ParameterId | ParameterName
    value: Number | None = Field(default=None)
    delta: Number | None = Field(default=None)
    delta_percent: Number | None = Field(default=None)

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
        if self.section is None and isinstance(self.parameter, ParameterName):
            match = re.fullmatch(
                r"(?:XSec|WingSect|Section)_(\d+)", self.parameter.group or ""
            )
            if match:
                self.section = Section(surface_index=0, section_index=int(match.group(1)))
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


class RenameGeometry(Strict):
    kind: Literal["rename_geometry"]
    target: ExistingTarget
    name: _Name
    note: str | None = Field(default=None, max_length=200)


class BatchValue(Strict):
    parameter_ref: Identifier
    value: Number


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
    properties: dict[
        Literal[
            "Density", "Mass_Area", "Shell_Flag", "PointMass",
            "CGx", "CGy", "CGz", "Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz",
        ],
        Number,
    ] = Field(min_length=1, max_length=13)


class AddParmLink(Strict):
    kind: Literal["add_parm_link"]
    source: Identifier
    destination: Identifier
    scale: Number = 1
    offset: Number = 0


class SetDriverGroup(Strict):
    kind: Literal["set_driver_group"]
    target: Target
    section_index: int = Field(ge=1, le=999)
    drivers: list[int] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def unique_drivers(self):
        if len(set(self.drivers)) != 3 or any(d < 0 or d > 7 for d in self.drivers):
            raise ValueError("Use three distinct native wing driver values in 0..7")
        return self


AtomicOperation = Annotated[
    SetParameter
    | BatchSetParameters
    | SetContainerParameter
    | SetMassProps
    | RenameGeometry
    | SetGeomSet
    | SetDriverGroup
    | AddParmLink,
    Field(discriminator="kind"),
]
