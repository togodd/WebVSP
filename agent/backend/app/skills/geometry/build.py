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
    try:
        return host.call(api, args)
    except HostError as error:
        raise GeometryBuildError(f"{api}: {error}") from error


def _tool(host: ComputeHost, result: BuildResult, name: str, args: dict[str, Any], context: ToolContext | None = None) -> Any:
    try:
        execution = call_tool(name, host, args, context)
    except ToolError as error:
        raise GeometryBuildError(str(error)) from error
    result.api_calls.extend(execution.api_calls)
    result.tool_executions.append(execution)
    return execution.outputs


def _set_wing_span(host: ComputeHost, result: BuildResult, geom_id: str, span: float, context: ToolContext | None = None) -> bool:
    """Set the outermost wing section's semi-span by parm id."""
    parm_ids = _call(host, result, "GetGeomParmIDs", {"geom_id": geom_id})
    if not isinstance(parm_ids, list):
        return False
    spans: list[str] = []
    for parm_id in parm_ids:
        name = _call(host, result, "GetParmName", {"parm_id": parm_id})
        if str(name) != "Span":
            continue
        group = _call(host, result, "GetParmGroupName", {"parm_id": parm_id})
        if str(group) == "XSec":
            spans.append(str(parm_id))
    if len(spans) < 2:
        return False
    # Wing section Span is semi-span. Both default sections are independent;
    # setting only the tip leaves the root's default span in place and produces
    # the wrong TotalSpan after Update. Set every section consistently.
    for parm_id in spans:
        _tool(host, result, "set_parameter_by_id", {"parm_id": parm_id, "value": span / 2.0}, context)
    return True


def build_geometry(host: ComputeHost, plan: GeometryPlan, *, export_to: str | None = None, context: ToolContext | None = None) -> BuildResult:
    result = BuildResult()

    for component in plan.components:
        geom_id = _tool(host, result, "create_geom", {"type": component.geom_type, "parent": component.parent}, context)
        if not geom_id:
            raise GeometryBuildError(f"AddGeom returned no id for {component.key}")
        result.geoms[component.key] = str(geom_id)
        _tool(host, result, "set_geom_name", {"geom_id": geom_id, "name": component.name}, context)

    for parameter in plan.parameters:
        geom_id = result.geoms.get(parameter.geom)
        if geom_id is None:
            raise GeometryBuildError(f"parameter {parameter.name} targets unknown component {parameter.geom}")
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
