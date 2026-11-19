"""VSPAERO and analysis tools: configuration, execution and result reads.

These are the same kind of thin wrapper as the geometry tools: every call is an
`openvsp` API function executed in the page. The agent never starts a solver of
its own; `ExecAnalysis('VSPAEROComputeGeometry')` runs the analysis the page has.

Analysis is long-running and page-bound, so these tools are meant to be called
from a host-dependent task: the task pauses when the page closes.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.domain.schemas import RuntimeVersion
from app.tools.registry import EmptyArgs, ToolContext, ToolError, ToolExecutionResult


class AnalysisToolResult(ToolExecutionResult):
    analysis: str | None = None
    result_id: str | None = None
    result_name: str | None = None
    data_name: str | None = None


class AnalysisNameArgs(BaseModel):
    analysis: str = Field(min_length=1)


class AnalysisIntInputArgs(AnalysisNameArgs):
    name: str = Field(min_length=1)
    values: list[int]
    index: int = 0


class AnalysisDoubleInputArgs(AnalysisNameArgs):
    name: str = Field(min_length=1)
    values: list[float]
    index: int = 0


class AnalysisStringInputArgs(AnalysisNameArgs):
    name: str = Field(min_length=1)
    values: list[str]
    index: int = 0


class FindResultsArgs(BaseModel):
    name: str = Field(min_length=1)
    index: int = 0


class ResultIdArgs(BaseModel):
    result_id: str = Field(min_length=1)


class ResultFieldArgs(BaseModel):
    result_id: str = Field(min_length=1)
    data_name: str = Field(min_length=1)
    index: int = 0


class AnalysisTool:
    def __init__(self, name: str, description: str, schema: type[BaseModel],
                 run: Callable[..., tuple[Any, list[str], dict[str, Any]]]):
        self.name = name
        self.description = description
        self.schema = schema
        self.run = run


def _defaults(host, args: AnalysisNameArgs) -> tuple[Any, list[str], dict[str, Any]]:
    return host.call("SetAnalysisInputDefaults", {"analysis": args.analysis}), ["SetAnalysisInputDefaults"], {}


def _set_int(host, args: AnalysisIntInputArgs) -> tuple[Any, list[str], dict[str, Any]]:
    value = host.call("SetIntAnalysisInput", {
        "analysis": args.analysis, "name": args.name, "values": args.values, "index": args.index,
    })
    return value, ["SetIntAnalysisInput"], {}


def _set_double(host, args: AnalysisDoubleInputArgs) -> tuple[Any, list[str], dict[str, Any]]:
    value = host.call("SetDoubleAnalysisInput", {
        "analysis": args.analysis, "name": args.name, "values": args.values, "index": args.index,
    })
    return value, ["SetDoubleAnalysisInput"], {}


def _set_string(host, args: AnalysisStringInputArgs) -> tuple[Any, list[str], dict[str, Any]]:
    value = host.call("SetStringAnalysisInput", {
        "analysis": args.analysis, "name": args.name, "values": args.values, "index": args.index,
    })
    return value, ["SetStringAnalysisInput"], {}


def _execute(host, args: AnalysisNameArgs) -> tuple[Any, list[str], dict[str, Any]]:
    return host.call("ExecAnalysis", {"analysis": args.analysis}), ["ExecAnalysis"], {}


def _find_results(host, args: FindResultsArgs) -> tuple[Any, list[str], dict[str, Any]]:
    value = host.call("FindResultsID", {"name": args.name, "index": args.index})
    return value, ["FindResultsID"], {"result_id": str(value) if value else None, "result_name": args.name}


def _data_names(host, args: ResultIdArgs) -> tuple[Any, list[str], dict[str, Any]]:
    return host.call("GetAllDataNames", {"result_id": args.result_id}), ["GetAllDataNames"], {}


def _results_names(host, _args: Any) -> tuple[Any, list[str], dict[str, Any]]:
    return host.call("GetAllResultsNames", {}), ["GetAllResultsNames"], {}


def _num_results(host, args: FindResultsArgs) -> tuple[Any, list[str], dict[str, Any]]:
    return host.call("GetNumResults", {"name": args.name}), ["GetNumResults"], {}


def _vspaero_output(host, _args: Any) -> tuple[Any, list[str], dict[str, Any]]:
    return host.call("GetVSPAEROOutput", {}), ["GetVSPAEROOutput"], {}


def _double_results(host, args: ResultFieldArgs) -> tuple[Any, list[str], dict[str, Any]]:
    value = host.call("GetDoubleResults", {
        "result_id": args.result_id, "data_name": args.data_name, "index": args.index,
    })
    return value, ["GetDoubleResults"], {"result_id": args.result_id, "data_name": args.data_name}


def _string_results(host, args: ResultFieldArgs) -> tuple[Any, list[str], dict[str, Any]]:
    value = host.call("GetStringResults", {
        "result_id": args.result_id, "data_name": args.data_name, "index": args.index,
    })
    return value, ["GetStringResults"], {"result_id": args.result_id, "data_name": args.data_name}


ANALYSIS_TOOLS: dict[str, AnalysisTool] = {
    tool.name: tool
    for tool in (
        AnalysisTool("analysis_defaults", "Reset analysis inputs to defaults", AnalysisNameArgs, _defaults),
        AnalysisTool("analysis_set_int", "Set an integer analysis input", AnalysisIntInputArgs, _set_int),
        AnalysisTool("analysis_set_double", "Set a double analysis input", AnalysisDoubleInputArgs, _set_double),
        AnalysisTool("analysis_set_string", "Set a string analysis input", AnalysisStringInputArgs, _set_string),
        AnalysisTool("execute_analysis", "Run an analysis (VSPAERO included)", AnalysisNameArgs, _execute),
        AnalysisTool("find_results", "Find a result id by name", FindResultsArgs, _find_results),
        AnalysisTool("get_double_results", "Read a numeric result field", ResultFieldArgs, _double_results),
        AnalysisTool("get_string_results", "Read a string result field", ResultFieldArgs, _string_results),
        AnalysisTool("get_data_names", "List the fields of a result", ResultIdArgs, _data_names),
        AnalysisTool("get_results_names", "List result names in the manager", EmptyArgs, _results_names),
        AnalysisTool("get_num_results", "Count results with a name", FindResultsArgs, _num_results),
        AnalysisTool("get_vspaero_output", "Tail of the VSPAERO solver output", EmptyArgs, _vspaero_output),
    )
}


def call_analysis_tool(
    name: str,
    host: Any,
    arguments: dict[str, Any],
    context: ToolContext | None = None,
) -> AnalysisToolResult:
    tool = ANALYSIS_TOOLS.get(name)
    if tool is None:
        raise ToolError(f"unknown analysis tool: {name}")
    try:
        args = tool.schema.model_validate(arguments)
    except Exception as error:  # noqa: BLE001 - surfaced as a tool error
        raise ToolError(f"{name}: invalid arguments: {error}") from error
    # HostError is a lost host, not a bad call: let the task runner pause on it.
    started = time.perf_counter()
    value, calls, extra = tool.run(host, args)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
    result = AnalysisToolResult(
        execution_id=uuid.uuid4().hex[:12],
        tool_name=name,
        inputs=args.model_dump(mode="json"),
        outputs=value,
        api_calls=calls,
        analysis=getattr(args, "analysis", None),
        project_id=context.project_id if context else None,
        revision_id=context.revision_id if context else None,
        task_id=context.task_id if context else None,
        runtime=context.runtime if context else RuntimeVersion(),
        duration_ms=duration_ms,
        **extra,
    )
    if context and context.record:
        context.record(result)
    return result
