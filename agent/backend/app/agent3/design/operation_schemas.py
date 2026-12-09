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
    surface_index: int = Field(default=0, ge=0, le=999)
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
        if isinstance(self.parameter, ParameterName):
            match = re.fullmatch(
                r"(XSec|XSecCurve|WingSect|Section)_(\d+)", self.parameter.group or ""
            )
            if match:
                idx = int(match.group(2))
                canonical_group = "XSecCurve" if match.group(1) == "XSecCurve" else "XSec"
                if self.section is None:
                    self.section = Section(surface_index=0, section_index=idx)
                    self.parameter.group = canonical_group
                elif self.section.surface_index == 0 and self.section.section_index == idx:
                    self.parameter.group = canonical_group
                else:
                    raise ValueError(
                        f"Conflicting section selector: section=(surface_index={self.section.surface_index}, "
                        f"section_index={self.section.section_index}) conflicts with parameter.group='{self.parameter.group}'. "
                        "Omit either section or the _N suffix on parameter.group."
                    )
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

    @model_validator(mode="before")
    @classmethod
    def normalize_mass_aliases(cls, raw):
        if not isinstance(raw, dict):
            return raw
        props = raw.get("properties")
        if not isinstance(props, dict) or ("mass_kg" not in props and "cg" not in props):
            return raw
        merged = dict(props)
        if "mass_kg" in merged:
            if "PointMass" in merged:
                raise ValueError("Provide either PointMass or mass_kg in set_mass_props.properties, not both.")
            merged["PointMass"] = merged.pop("mass_kg")
        if "cg" in merged:
            cg_val = merged.pop("cg")
            if not isinstance(cg_val, (list, tuple)) or len(cg_val) != 3:
                raise ValueError("set_mass_props.properties.cg must be a 3-element [x, y, z] list.")
            for axis_key, coord in zip(("CGx", "CGy", "CGz"), cg_val, strict=True):
                if axis_key in merged:
                    raise ValueError(f"Provide either {axis_key} or cg=[x,y,z] in set_mass_props.properties, not both.")
                merged[axis_key] = coord
        return {**raw, "properties": merged}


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
