"""The agent's tools: thin, schema-checked wrappers over the WebVSP API bridge.

Each tool names the API function it calls and passes its arguments through. No
tool reimplements OpenVSP logic: if the bridge cannot do something, the agent
cannot either, and that is the point.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.compute.host import ComputeHost, HostError


class ToolError(RuntimeError):
    pass


class ToolResult(BaseModel):
    tool: str
    api_calls: list[str] = Field(default_factory=list)
    value: Any = None
    artifact_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CreateGeomArgs(BaseModel):
    type: str = Field(min_length=1)
    parent: str = ""


class SetParameterArgs(BaseModel):
    geom_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    group: str = Field(min_length=1)
    value: float


class MassPropsArgs(BaseModel):
    set_index: int = 0
    num_slices: int = 20
    idir: int = 0


class ExportModelArgs(BaseModel):
    path: str = Field(min_length=1)


@dataclass
class Tool:
    name: str
    description: str
    schema: type[BaseModel]
    run: Callable[[ComputeHost, BaseModel], ToolResult]


def _create_geom(host: ComputeHost, args: CreateGeomArgs) -> ToolResult:
    geom_id = host.call("AddGeom", {"type": args.type, "parent": args.parent})
    return ToolResult(tool="create_geom", api_calls=["AddGeom"], value=geom_id)


def _set_parameter(host: ComputeHost, args: SetParameterArgs) -> ToolResult:
    value = host.call("SetParmVal", {
        "geom_id": args.geom_id, "name": args.name, "group": args.group, "value": args.value,
    })
    host.call("Update", {})
    return ToolResult(tool="set_parameter", api_calls=["SetParmVal", "Update"], value=value)


def _run_mass_props(host: ComputeHost, args: MassPropsArgs) -> ToolResult:
    result_id = host.call("ComputeMassProps", {
        "set": args.set_index, "num_slices": args.num_slices, "idir": args.idir,
    })
    return ToolResult(tool="run_mass_props", api_calls=["ComputeMassProps"], value=result_id)


def _export_model(host: ComputeHost, args: ExportModelArgs) -> ToolResult:
    host.call("WriteVSPFile", {"file_name": args.path})
    return ToolResult(tool="export_model", api_calls=["WriteVSPFile"], value=args.path)


TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in (
        Tool("create_geom", "Create a geometry through AddGeom", CreateGeomArgs, _create_geom),
        Tool("set_parameter", "Set one parameter and update", SetParameterArgs, _set_parameter),
        Tool("run_mass_props", "Compute mass properties", MassPropsArgs, _run_mass_props),
        Tool("export_model", "Write the model to /work", ExportModelArgs, _export_model),
    )
}


def call_tool(name: str, host: ComputeHost, arguments: dict[str, Any]) -> ToolResult:
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError(f"unknown tool: {name}")
    try:
        args = tool.schema.model_validate(arguments)
    except Exception as error:  # noqa: BLE001 - surfaced as a tool error
        raise ToolError(f"{name}: invalid arguments: {error}") from error
    try:
        return tool.run(host, args)
    except HostError as error:
        raise ToolError(f"{name}: {error}") from error
