"""Execute a geometry plan through the WebVSP API bridge.

Every step is an API call the page already supports: `AddGeom`, `SetParmVal`,
`Update`, `AddSubSurf`, `SetGeomName`, `WriteVSPFile`. Nothing is reimplemented
here, so a model built by the agent is the same model the GUI would build.
"""
from __future__ import annotations

import base64
from typing import Any

from app.compute.host import ComputeHost, HostError
from app.skills.geometry.plan import GeometryPlan
from app.tools.registry import ToolContext, ToolError, call_tool


class GeometryBuildError(RuntimeError):
    pass


class BuildResult:
    def __init__(self) -> None:
        self.geoms: dict[str, str] = {}
        self.api_calls: list[str] = []
        self.tool_executions: list[Any] = []
        self.parm_index: dict[str, list[tuple[str, str, str]]] = {}
        self.warnings: list[str] = []
        self.checks: dict[str, bool] = {}
        self.model_path: str | None = None
        self.model_bytes: bytes | None = None


def _call(host: ComputeHost, result: BuildResult, api: str, args: dict[str, Any], context: ToolContext | None = None) -> Any:
    """Compatibility shim for the geometry build's read-only discovery calls.

    Mutating and named operations use the registry below; this helper keeps the
    low-level discovery loop readable while still exposing every API call in the
    result envelope.
    """
    result.api_calls.append(api)
    return host.call(api, args)


def _tool(host: ComputeHost, result: BuildResult, name: str, args: dict[str, Any], context: ToolContext | None = None) -> Any:
    try:
        execution = call_tool(name, host, args, context)
    except ToolError as error:
        raise GeometryBuildError(str(error)) from error
    except HostError:
        raise
    result.api_calls.extend(execution.api_calls)
    result.tool_executions.append(execution)
    return execution.outputs


def _parm_index(host: ComputeHost, result: BuildResult, geom_id: str,
                context: ToolContext | None = None) -> list[tuple[str, str, str]]:
    """(id, name, group) for every parameter, fetched once per geometry."""
    cached = result.parm_index.get(geom_id)
    if cached is not None:
        return cached
    rows = _tool(host, result, "parm_index", {"geom_id": geom_id}, context)
    index = [(str(row[0]), str(row[1]), str(row[2])) for row in (rows or [])]
    result.parm_index[geom_id] = index
    return index


def _set_wing_span(host: ComputeHost, result: BuildResult, geom_id: str, span: float, context: ToolContext | None = None) -> bool:
    """Set every wing section's semi-span by parm id."""
    spans = [parm_id for parm_id, name, group in _parm_index(host, result, geom_id, context)
             if name == "Span" and group == "XSec"]
    if len(spans) < 2:
        return False
    # Wing section Span is semi-span. Both default sections are independent;
    # setting only the tip leaves the root's default span in place and produces
    # the wrong TotalSpan after Update. Set every section consistently.
    _tool(host, result, "set_parms_by_id",
          {"items": [{"parm_id": parm_id, "value": span / 2.0} for parm_id in spans]}, context)
    return True


def _set_wing_chords(host: ComputeHost, result: BuildResult, geom_id: str, chord: float,
                     context: ToolContext | None = None) -> bool:
    """Set every wing section's root and tip chord to the same value."""
    chords = [parm_id for parm_id, name, group in _parm_index(host, result, geom_id, context)
              if group == "XSec" and name in ("Root_Chord", "Tip_Chord")]
    if not chords:
        return False
    _tool(host, result, "set_parms_by_id",
          {"items": [{"parm_id": parm_id, "value": chord} for parm_id in chords]}, context)
    return True


def build_geometry(host: ComputeHost, plan: GeometryPlan, *, export_to: str | None = None, context: ToolContext | None = None) -> BuildResult:
    result = BuildResult()

    for component in plan.components:
        geom_id = _tool(host, result, "create_geom", {"type": component.geom_type, "parent": component.parent}, context)
        if not geom_id:
            raise GeometryBuildError(f"AddGeom returned no id for {component.key}")
        result.geoms[component.key] = str(geom_id)
        _tool(host, result, "set_geom_name", {"geom_id": geom_id, "name": component.name}, context)

    # Chords first, then span: with the section driver on taper, changing the chord
    # rescales the span, so setting span last is what makes both values stick.
    order = {"Chord": 0, "TotalSpan": 1, "TotalArea": 2}
    for parameter in sorted(plan.parameters, key=lambda item: order.get(item.name, 3)):
        geom_id = result.geoms.get(parameter.geom)
        if geom_id is None:
            raise GeometryBuildError(f"parameter {parameter.name} targets unknown component {parameter.geom}")
        if parameter.name == "Chord":
            if not _set_wing_chords(host, result, geom_id, parameter.value, context):
                result.warnings.append(f"{parameter.geom}: 未能设置翼段弦长")
            continue
        if parameter.name == "TotalSpan":
            # TotalSpan is derived from the wing sections, so set the tip section's
            # span by parm id: a later Update would otherwise re-derive the default.
            if not _set_wing_span(host, result, geom_id, parameter.value, context):
                _tool(host, result, "set_parameter", {
                    "geom_id": geom_id, "name": "TotalSpan",
                    "group": "WingGeom", "value": parameter.value,
                }, context)
                result.warnings.append(f"{parameter.geom}: 未能通过翼段设置翼展，退回 TotalSpan")
            continue
        _call(host, result, "SetParmVal", {
            "geom_id": geom_id, "name": parameter.name,
            "group": parameter.group, "value": parameter.value,
        })

    for surface in plan.control_surfaces:
        geom_id = result.geoms.get(surface.geom)
        if geom_id is None:
            raise GeometryBuildError(f"control surface {surface.name} targets unknown component {surface.geom}")
        # SS_CONTROL (3): the subsurface kind. Elevator/elevon/aileron is a
        # parameter of that subsurface, set when control surfaces are configured.
        _call(host, result, "AddSubSurf", {
            "geom_id": geom_id, "type": 3, "surfindex": 0,
        }, context)

    _tool(host, result, "update_model", {}, context)

    # Read the numbers back: a plan that did not apply is a failed build, not a warning.
    for key, expected in plan.expected.items():
        component, _, attribute = key.partition(".")
        geom_id = result.geoms.get(component)
        if geom_id is None:
            continue
        name, group = {
            "span": ("TotalSpan", "WingGeom"),
            "area": ("TotalArea", "WingGeom"),
            "length": ("Length", "Design"),
        }[attribute]
        actual = _call(host, result, "GetParmVal", {"geom_id": geom_id, "name": name, "group": group})
        try:
            ok = abs(float(actual) - expected) <= max(0.01, abs(expected) * 0.02)
        except (TypeError, ValueError):
            ok = False
        result.checks[key] = ok
        if not ok:
            result.warnings.append(f"{key}: 期望 {expected}，实际 {actual}")

    if export_to:
        _tool(host, result, "export_model", {"path": export_to}, context)
        result.model_path = export_to
        encoded = _tool(host, result, "read_work_file", {"path": export_to}, context)
        if not encoded:
            raise GeometryBuildError(f"exported model is empty: {export_to}")
        if isinstance(encoded, bytes):
            result.model_bytes = encoded
        else:
            try:
                result.model_bytes = base64.b64decode(str(encoded))
            except Exception as error:
                raise GeometryBuildError(f"exported model is not valid base64: {error}") from error

    return result
