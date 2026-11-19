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


class GeometryBuildError(RuntimeError):
    pass


class BuildResult:
    def __init__(self) -> None:
        self.geoms: dict[str, str] = {}
        self.api_calls: list[str] = []
        self.warnings: list[str] = []
        self.checks: dict[str, bool] = {}
        self.model_path: str | None = None
        self.model_bytes: bytes | None = None


def _call(host: ComputeHost, result: BuildResult, api: str, args: dict[str, Any]) -> Any:
    result.api_calls.append(api)
    try:
        return host.call(api, args)
    except HostError as error:
        raise GeometryBuildError(f"{api}: {error}") from error


def _set_wing_span(host: ComputeHost, result: BuildResult, geom_id: str, span: float) -> bool:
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
        _call(host, result, "SetParmValByID", {"parm_id": parm_id, "value": span / 2.0})
    return True


def build_geometry(host: ComputeHost, plan: GeometryPlan, *, export_to: str | None = None) -> BuildResult:
    result = BuildResult()

    for component in plan.components:
        geom_id = _call(host, result, "AddGeom", {"type": component.geom_type, "parent": component.parent})
        if not geom_id:
            raise GeometryBuildError(f"AddGeom returned no id for {component.key}")
        result.geoms[component.key] = str(geom_id)
        _call(host, result, "SetGeomName", {"geom_id": geom_id, "name": component.name})

    for parameter in plan.parameters:
        geom_id = result.geoms.get(parameter.geom)
        if geom_id is None:
            raise GeometryBuildError(f"parameter {parameter.name} targets unknown component {parameter.geom}")
        if parameter.name == "TotalSpan":
            # TotalSpan is derived from the wing sections, so set the tip section's
            # span by parm id: a later Update would otherwise re-derive the default.
            if not _set_wing_span(host, result, geom_id, parameter.value):
                _call(host, result, "SetParmVal", {
                    "geom_id": geom_id, "name": "TotalSpan",
                    "group": "WingGeom", "value": parameter.value,
                })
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
        })

    _call(host, result, "Update", {})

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
        _call(host, result, "WriteVSPFile", {"file_name": export_to})
        result.model_path = export_to
        encoded = _call(host, result, "read_work_file", {"path": export_to})
        if not encoded:
            raise GeometryBuildError(f"exported model is empty: {export_to}")
        result.model_bytes = base64.b64decode(str(encoded))

    return result
