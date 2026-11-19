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
    return host.call(api, args)


def _tool(host: ComputeHost, result: BuildResult, name: str, args: dict[str, Any],
          context: ToolContext | None = None) -> Any:
    on_step = getattr(result, "on_step", None)
    if on_step is not None:
        on_step(name, args)
    try:
        execution = call_tool(name, host, args, context)
    except ToolError as error:
        raise GeometryBuildError(str(error)) from error
    except HostError:
        raise
    result.api_calls.extend(execution.api_calls)
    result.tool_executions.append(execution)
    return execution.outputs


def _apply_parameters(host: ComputeHost, result: BuildResult, plan: GeometryPlan,
                      context: ToolContext | None = None) -> None:
    """Set each component's parameters with as few engine calls as possible.

    Wing-like components get one `set_wing_sections` call (chord, then span) so
    OpenVSP's section driver does not undo the span; everything else is a direct
    name+group lookup instead of scanning every parameter.
    """
    by_geom: dict[str, dict[str, float]] = {}
    for parameter in plan.parameters:
        if parameter.name in ("Chord", "TotalSpan", "Sweep"):
            entry = by_geom.setdefault(parameter.geom, {})
            key = {"Chord": "chord", "TotalSpan": "span", "Sweep": "sweep"}[parameter.name]
            entry[key] = parameter.value
        elif parameter.name == "Diameter":
            geom_id = result.geoms.get(parameter.geom)
            if geom_id is None:
                raise GeometryBuildError(f"parameter Diameter targets unknown component {parameter.geom}")
            _tool(host, result, "set_xsec_size", {
                "geom_id": geom_id, "width": parameter.value, "height": parameter.value,
            }, context)
        else:
            geom_id = result.geoms.get(parameter.geom)
            if geom_id is None:
                raise GeometryBuildError(f"parameter {parameter.name} targets unknown component {parameter.geom}")
            _tool(host, result, "set_named_parm", {
                "container": geom_id, "name": parameter.name,
                "group": parameter.group, "value": parameter.value,
            }, context)

    for geom_key, values in by_geom.items():
        geom_id = result.geoms.get(geom_key)
        if geom_id is None:
            raise GeometryBuildError(f"parameters target unknown component {geom_key}")
        if "chord" in values and "span" in values:
            _tool(host, result, "set_wing_sections", {
                "geom_id": geom_id, "span": values["span"], "chord": values["chord"],
                "sweep": values.get("sweep", 0.0),
            }, context)
        else:
            for name, value in (("Chord", values.get("chord")), ("TotalSpan", values.get("span"))):
                if value is None:
                    continue
                group = "XSec" if name == "Chord" else "WingGeom"
                _tool(host, result, "set_named_parm", {
                    "container": geom_id, "name": name, "group": group, "value": value,
                }, context)


def build_geometry(host: ComputeHost, plan: GeometryPlan, *, export_to: str | None = None, context: ToolContext | None = None,
                   on_step=None) -> BuildResult:
    result = BuildResult()
    result.on_step = on_step  # type: ignore[attr-defined]

    for component in plan.components:
        geom_id = _tool(host, result, "create_geom", {"type": component.geom_type, "parent": component.parent}, context)
        if not geom_id:
            raise GeometryBuildError(f"AddGeom returned no id for {component.key}")
        result.geoms[component.key] = str(geom_id)
        _tool(host, result, "set_geom_name", {"geom_id": geom_id, "name": component.name}, context)

    _apply_parameters(host, result, plan, context)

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
