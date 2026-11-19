"""The agent tool registry: one contract for every WebVSP API call.

Tools are deliberately thin. They validate arguments, call the connected page
through ``ComputeHost``, and return the same execution envelope regardless of
whether they create geometry, change a parameter, or write a model. A caller can
persist that envelope as evidence without knowing the tool implementation.
"""
from __future__ import annotations

import base64
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.compute.host import ComputeHost, HostError
from app.domain.schemas import RuntimeVersion


class ToolError(RuntimeError):
    pass


class ToolExecutionResult(BaseModel):
    execution_id: str
    tool_name: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: Any = None
    api_calls: list[str] = Field(default_factory=list)

    @property
    def value(self) -> Any:
        """Phase 0 compatibility alias; evidence uses the explicit outputs field."""
        return self.outputs
    warnings: list[str] = Field(default_factory=list)
    artifact_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    project_id: str | None = None
    revision_id: str | None = None
    task_id: str | None = None
    runtime: RuntimeVersion = Field(default_factory=RuntimeVersion)
    duration_ms: float | None = None


# Backwards-compatible name for Phase 0 callers; new code should use the full name.
ToolResult = ToolExecutionResult


@dataclass
class ToolContext:
    project_id: str | None = None
    revision_id: str | None = None
    task_id: str | None = None
    runtime: RuntimeVersion = field(default_factory=RuntimeVersion)
    record: Callable[[ToolExecutionResult], None] | None = None


class CreateGeomArgs(BaseModel):
    type: str = Field(min_length=1)
    parent: str = ""


class SetParameterArgs(BaseModel):
    geom_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    group: str = Field(min_length=1)
    value: float


class SetParameterByIdArgs(BaseModel):
    parm_id: str = Field(min_length=1)
    value: float


class GeomIdArgs(BaseModel):
    geom_id: str = Field(min_length=1)


class ParmIdArgs(BaseModel):
    parm_id: str = Field(min_length=1)


class MassPropsArgs(BaseModel):
    set_index: int = 0
    num_slices: int = 20
    idir: int = 0


class ExportModelArgs(BaseModel):
    path: str = Field(min_length=1)


class EmptyArgs(BaseModel):
    pass


class ReadWorkFileArgs(BaseModel):
    path: str = Field(min_length=1)


class AddSubSurfArgs(BaseModel):
    geom_id: str = Field(min_length=1)
    type: int = 3
    surfindex: int = 0


class WingSectionsArgs(BaseModel):
    geom_id: str = Field(min_length=1)
    span: float = Field(gt=0)
    chord: float = Field(gt=0)
    sweep: float = 0.0


class XSecSizeArgs(BaseModel):
    geom_id: str = Field(min_length=1)
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class NamedParmArgs(BaseModel):
    container: str = Field(min_length=1)
    name: str = Field(min_length=1)
    group: str = Field(min_length=1)
    value: float


class PythonArgs(BaseModel):
    code: str = Field(min_length=1)


class SnapshotArgs(BaseModel):
    pass


class ParmIndexArgs(BaseModel):
    geom_id: str = Field(min_length=1)


class ParmValue(BaseModel):
    parm_id: str = Field(min_length=1)
    value: float


class SetParmsArgs(BaseModel):
    items: list[ParmValue] = Field(min_length=1)


class ModelPathArgs(BaseModel):
    path: str = Field(min_length=1)


class SetGeomNameArgs(BaseModel):
    geom_id: str = Field(min_length=1)
    name: str = Field(min_length=1)


class Tool:
    def __init__(self, name: str, description: str, schema: type[BaseModel], run: Callable[..., Any]):
        self.name = name
        self.description = description
        self.schema = schema
        self.run = run


def _call(host: ComputeHost, api: str, arguments: dict[str, Any], calls: list[str]) -> Any:
    calls.append(api)
    return host.call(api, arguments)


def _create_geom(host: ComputeHost, args: CreateGeomArgs, calls: list[str]) -> Any:
    return _call(host, "AddGeom", {"type": args.type, "parent": args.parent}, calls)


def _set_parameter(host: ComputeHost, args: SetParameterArgs, calls: list[str]) -> Any:
    value = _call(host, "SetParmVal", {
        "geom_id": args.geom_id, "name": args.name, "group": args.group, "value": args.value,
    }, calls)
    _call(host, "Update", {}, calls)
    return value


def _set_parameter_by_id(host: ComputeHost, args: SetParameterByIdArgs, calls: list[str]) -> Any:
    return _call(host, "SetParmValByID", {"parm_id": args.parm_id, "value": args.value}, calls)


def _run_mass_props(host: ComputeHost, args: MassPropsArgs, calls: list[str]) -> Any:
    return _call(host, "ComputeMassProps", {
        "set": args.set_index, "num_slices": args.num_slices, "idir": args.idir,
    }, calls)


def _export_model(host: ComputeHost, args: ExportModelArgs, calls: list[str]) -> Any:
    _call(host, "WriteVSPFile", {"file_name": args.path}, calls)
    return args.path


def _read_work_file(host: ComputeHost, args: ReadWorkFileArgs, calls: list[str]) -> Any:
    encoded = _call(host, "read_work_file", {"path": args.path}, calls)
    if not encoded:
        raise ToolError(f"read_work_file: empty file: {args.path}")
    try:
        return base64.b64decode(str(encoded))
    except Exception as error:  # noqa: BLE001
        raise ToolError(f"read_work_file: invalid base64: {error}") from error


def _add_subsurf(host: ComputeHost, args: AddSubSurfArgs, calls: list[str]) -> Any:
    return _call(host, "AddSubSurf", {
        "geom_id": args.geom_id, "type": args.type, "surfindex": args.surfindex,
    }, calls)


def _set_geom_name(host: ComputeHost, args: SetGeomNameArgs, calls: list[str]) -> Any:
    return _call(host, "SetGeomName", {"geom_id": args.geom_id, "name": args.name}, calls)


def _set_vsp_file_name(host: ComputeHost, args: ModelPathArgs, calls: list[str]) -> Any:
    return _call(host, "SetVSP3FileName", {"file_name": args.path}, calls)


def _set_wing_sections(host: ComputeHost, args: WingSectionsArgs, calls: list[str]) -> Any:
    return _call(host, "set_wing_sections", {
        "geom_id": args.geom_id, "span": args.span, "chord": args.chord,
        "sweep": args.sweep,
    }, calls)


def _set_xsec_size(host: ComputeHost, args: XSecSizeArgs, calls: list[str]) -> Any:
    return _call(host, "set_xsec_size", {
        "geom_id": args.geom_id, "width": args.width, "height": args.height,
    }, calls)


def _set_named_parm(host: ComputeHost, args: NamedParmArgs, calls: list[str]) -> Any:
    return _call(host, "set_named_parm", {
        "container": args.container, "name": args.name, "group": args.group, "value": args.value,
    }, calls)


def _run_python(host: ComputeHost, args: PythonArgs, calls: list[str]) -> Any:
    result = _call(host, "run_python", {"code": args.code}, calls)
    if isinstance(result, dict) and not result.get("ok", False):
        raise ToolError(f"python failed: {result.get('error')}")
    return result


def _model_snapshot(host: ComputeHost, _args: SnapshotArgs, calls: list[str]) -> Any:
    return _call(host, "model_snapshot", {}, calls)


def _parm_index(host: ComputeHost, args: ParmIndexArgs, calls: list[str]) -> Any:
    return _call(host, "parm_index", {"geom_id": args.geom_id}, calls)


def _set_parms_by_id(host: ComputeHost, args: SetParmsArgs, calls: list[str]) -> Any:
    return _call(host, "set_parms_by_id", {"items": [item.model_dump() for item in args.items]}, calls)


def _update(host: ComputeHost, _args: BaseModel, calls: list[str]) -> Any:
    return _call(host, "Update", {}, calls)


def _get_geom_parm_ids(host: ComputeHost, args: GeomIdArgs, calls: list[str]) -> Any:
    return _call(host, "GetGeomParmIDs", {"geom_id": args.geom_id}, calls)


def _get_parm_name(host: ComputeHost, args: ParmIdArgs, calls: list[str]) -> Any:
    return _call(host, "GetParmName", {"parm_id": args.parm_id}, calls)


def _get_parm_group_name(host: ComputeHost, args: ParmIdArgs, calls: list[str]) -> Any:
    return _call(host, "GetParmGroupName", {"parm_id": args.parm_id}, calls)


def _get_parm_value(host: ComputeHost, args: SetParameterArgs, calls: list[str]) -> Any:
    return _call(host, "GetParmVal", {
        "geom_id": args.geom_id, "name": args.name, "group": args.group,
    }, calls)


TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in (
        Tool("create_geom", "Create a geometry through AddGeom", CreateGeomArgs, _create_geom),
        Tool("set_parameter", "Set one parameter and update", SetParameterArgs, _set_parameter),
        Tool("set_parameter_by_id", "Set one parameter by its stable id", SetParameterByIdArgs, _set_parameter_by_id),
        Tool("run_mass_props", "Compute mass properties", MassPropsArgs, _run_mass_props),
        Tool("export_model", "Write the model to /work", ExportModelArgs, _export_model),
        Tool("read_work_file", "Read a /work file through the page bridge", ReadWorkFileArgs, _read_work_file),
        Tool("add_subsurface", "Add a subsurface to a geometry", AddSubSurfArgs, _add_subsurf),
        Tool("set_geom_name", "Set a geometry name", SetGeomNameArgs, _set_geom_name),
        Tool("update_model", "Update OpenVSP after a batch of changes", EmptyArgs, _update),
        Tool("parm_index", "List (id, name, group) for a geometry in one call", ParmIndexArgs, _parm_index),
        Tool("set_wing_sections", "Set every wing section's chord and span", WingSectionsArgs, _set_wing_sections),
        Tool("set_named_parm", "Set one parameter found by name and group", NamedParmArgs, _set_named_parm),
        Tool("set_xsec_size", "Set every cross-section's width and height", XSecSizeArgs, _set_xsec_size),
        Tool("run_python", "Run arbitrary Python in the page session (fallback)", PythonArgs, _run_python),
        Tool("model_snapshot", "List the geoms in the live page model", SnapshotArgs, _model_snapshot),
        Tool("set_parms_by_id", "Set several parameters by id in one call", SetParmsArgs, _set_parms_by_id),
        Tool("set_vsp_file_name", "Point the live model at a /work path", ModelPathArgs, _set_vsp_file_name),
        Tool("get_geom_parm_ids", "List parameter ids for a geometry", GeomIdArgs, _get_geom_parm_ids),
        Tool("get_parm_name", "Read a parameter name", ParmIdArgs, _get_parm_name),
        Tool("get_parm_group_name", "Read a parameter group", ParmIdArgs, _get_parm_group_name),
        Tool("get_parameter", "Read a geometry parameter", SetParameterArgs, _get_parm_value),
    )
}


def call_tool(
    name: str,
    host: ComputeHost,
    arguments: dict[str, Any],
    context: ToolContext | None = None,
) -> ToolExecutionResult:
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError(f"unknown tool: {name}")
    try:
        args = tool.schema.model_validate(arguments)
    except Exception as error:  # noqa: BLE001 - surfaced as a tool error
        raise ToolError(f"{name}: invalid arguments: {error}") from error
    calls: list[str] = []
    # A HostError means the page went away: let it through so the task runner can
    # pause the task instead of reporting a tool bug.
    started = time.perf_counter()
    value = tool.run(host, args, calls)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
    result = ToolExecutionResult(
        execution_id=uuid.uuid4().hex[:12],
        tool_name=name,
        inputs=args.model_dump(mode="json"),
        outputs=value,
        api_calls=calls,
        project_id=context.project_id if context else None,
        revision_id=context.revision_id if context else None,
        task_id=context.task_id if context else None,
        runtime=context.runtime if context else RuntimeVersion(),
        duration_ms=duration_ms,
    )
    if context and context.record:
        context.record(result)
    return result
