"""Turn an approved concept plus its sizing into a concrete OpenVSP build plan.

The plan is data: components, parameters and control surfaces. Nothing here calls
the engine; `build.py` executes the plan through the bridge, so a plan can be
reviewed, diffed and approved before any model changes.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.domain.schemas import Layout, Requirements
from app.skills.sizing.sizing import SizingResult

OPENVSP_GEOM_TYPES = {
    "wing": "WING",
    "fuselage": "FUSELAGE",
    "pod": "POD",
    "propeller": "PROP",
}


class ParameterSet(BaseModel):
    geom: str
    name: str
    group: str
    value: float
    unit: str | None = None


class ControlSurface(BaseModel):
    geom: str
    name: str
    kind: Literal["elevator", "aileron", "elevon", "rudder", "flap", "canard"] = "elevator"
    span_fraction: float = 0.6
    chord_fraction: float = 0.25


class Component(BaseModel):
    key: str
    geom_type: str
    parent: str = ""
    name: str
    symmetry: bool = False


class GeometryPlan(BaseModel):
    layout: Layout
    components: list[Component] = Field(default_factory=list)
    parameters: list[ParameterSet] = Field(default_factory=list)
    control_surfaces: list[ControlSurface] = Field(default_factory=list)
    expected: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


def plan_geometry(requirements: Requirements, sizing: SizingResult, *, layout: Layout | None = None) -> GeometryPlan:
    """The plan for one concept. Wing geometry comes from sizing; tails from ratios."""
    layout = layout or sizing.layout
    span = sizing.span_m
    area = sizing.wing_area_m2
    chord = sizing.mean_chord_m

    plan = GeometryPlan(layout=layout)
    plan.components.append(Component(key="wing", geom_type="WING", name="Wing", symmetry=True))
    # A constant chord keeps the section layout simple; the plan records the
    # chord so the builder can set both sections instead of trusting the default.
    chord = area / span
    # Area is derived from chord x span; setting TotalArea as well would rescale
    # the sections after both are applied, so it is only checked, never written.
    plan.parameters += [
        ParameterSet(geom="wing", name="TotalSpan", group="WingGeom", value=round(span, 4), unit="m"),
        ParameterSet(geom="wing", name="Chord", group="XSec", value=round(chord, 4), unit="m"),
        ParameterSet(geom="wing", name="Sweep", group="XSec", value=0.0, unit="deg"),
    ]
    plan.expected["wing.span"] = round(span, 4)
    plan.expected["wing.area"] = round(area, 4)

    if layout in (Layout.conventional, Layout.canard):
        # Tail volume coefficients: horizontal 0.5, vertical 0.04 of wing reference.
        tail_area = area * 0.22
        tail_span = span * 0.38
        plan.components.append(Component(key="htail", geom_type="WING", name="HorizontalTail", symmetry=True))
        plan.parameters += [
            ParameterSet(geom="htail", name="TotalSpan", group="WingGeom", value=round(tail_span, 4), unit="m"),
            ParameterSet(geom="htail", name="Chord", group="XSec",
                         value=round(tail_area / tail_span, 4), unit="m"),
            ParameterSet(geom="htail", name="Sweep", group="XSec", value=0.0, unit="deg"),
        ]
        plan.expected["htail.span"] = round(tail_span, 4)

    if layout is Layout.conventional:
        fin_area = area * 0.10
        fin_span = span * 0.16
        plan.components.append(Component(key="vtail", geom_type="WING", name="VerticalTail"))
        plan.parameters += [
            ParameterSet(geom="vtail", name="TotalSpan", group="WingGeom", value=round(fin_span, 4), unit="m"),
            ParameterSet(geom="vtail", name="Chord", group="XSec",
                         value=round(fin_area / fin_span, 4), unit="m"),
            ParameterSet(geom="vtail", name="Sweep", group="XSec", value=0.0, unit="deg"),
        ]
        plan.expected["vtail.span"] = round(fin_span, 4)

    if layout in (Layout.conventional, Layout.canard, Layout.flying_wing, Layout.tailless):
        # A body: fuselage for conventional/canard, a shallow pod for the wing-only layouts.
        length = max(0.6 * span, 2.0 * chord)
        if layout in (Layout.flying_wing, Layout.tailless):
            plan.components.append(Component(key="pod", geom_type="POD", name="Pod"))
            plan.parameters += [
                ParameterSet(geom="pod", name="Length", group="Design", value=round(length, 4), unit="m"),
                ParameterSet(geom="pod", name="Diameter", group="XSec",
                             value=round(max(0.15, length / 8.0), 4), unit="m"),
            ]
            plan.expected["pod.length"] = round(length, 4)
        else:
            plan.components.append(Component(key="fuselage", geom_type="FUSELAGE", name="Fuselage"))
            plan.parameters += [
                ParameterSet(geom="fuselage", name="Length", group="Design",
                             value=round(length, 4), unit="m"),
                ParameterSet(geom="fuselage", name="Diameter", group="XSec",
                             value=round(max(0.15, length / 8.0), 4), unit="m"),
            ]
            plan.expected["fuselage.length"] = round(length, 4)

    if layout is Layout.flying_wing:
        plan.control_surfaces += [
            ControlSurface(geom="wing", name="ElevonL", kind="elevon"),
            ControlSurface(geom="wing", name="ElevonR", kind="elevon"),
        ]
    elif layout is Layout.tailless:
        plan.control_surfaces.append(ControlSurface(geom="wing", name="Elevon", kind="elevon"))
    elif layout is Layout.canard:
        plan.control_surfaces += [
            ControlSurface(geom="htail", name="CanardFlap", kind="canard"),
            ControlSurface(geom="wing", name="Elevator", kind="elevator"),
        ]
    else:
        plan.control_surfaces += [
            ControlSurface(geom="htail", name="Elevator", kind="elevator"),
            ControlSurface(geom="vtail", name="Rudder", kind="rudder"),
        ]

    if sizing.aspect_ratio < 6:
        plan.warnings.append("展弦比偏低，诱导阻力可能偏高")
    return plan
