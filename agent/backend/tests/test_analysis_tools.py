"""Analysis tools are thin wrappers over the page's openvsp analysis API."""
from __future__ import annotations

import pytest

from app.compute.host import HostError, RecordingHost
from app.domain.schemas import RuntimeVersion
from app.store.sqlite_store import Database
from app.domain.schemas import Project
from app.tools.analysis import ANALYSIS_TOOLS, call_analysis_tool
from app.tools.registry import ToolContext, ToolError


def test_defaults_and_inputs_call_the_matching_api():
    host = RecordingHost()
    call_analysis_tool("analysis_defaults", host, {"analysis": "VSPAEROComputeGeometry"})
    call_analysis_tool("analysis_set_int", host, {
        "analysis": "VSPAEROSweep", "name": "AlphaNpts", "values": [3],
    })
    call_analysis_tool("analysis_set_double", host, {
        "analysis": "VSPAEROSweep", "name": "MachStart", "values": [0.05],
    })
    call_analysis_tool("analysis_set_string", host, {
        "analysis": "VSPAEROSweep", "name": "Label", "values": ["case-a"],
    })
    assert [api for api, _ in host.calls] == [
        "SetAnalysisInputDefaults",
        "SetIntAnalysisInput",
        "SetDoubleAnalysisInput",
        "SetStringAnalysisInput",
    ]
    assert host.calls[1][1] == {"analysis": "VSPAEROSweep", "name": "AlphaNpts", "values": [3], "index": 0}


def test_execute_and_read_results():
    host = RecordingHost(results={
        "ExecAnalysis": "VSPAEROComputeGeometry_1",
        "FindResultsID": "result-1",
        "GetDoubleResults": [0.52],
        "GetStringResults": ["ok"],
    })
    executed = call_analysis_tool("execute_analysis", host, {"analysis": "VSPAEROComputeGeometry"})
    assert executed.analysis == "VSPAEROComputeGeometry"
    assert executed.api_calls == ["ExecAnalysis"]

    found = call_analysis_tool("find_results", host, {"name": "VSPAERO_History"})
    assert found.result_id == "result-1"

    value = call_analysis_tool("get_double_results", host, {
        "result_id": "result-1", "data_name": "CLtot",
    })
    assert value.outputs == [0.52]
    assert value.data_name == "CLtot"


def test_invalid_arguments_and_unknown_tools():
    host = RecordingHost()
    with pytest.raises(ToolError):
        call_analysis_tool("analysis_set_int", host, {"analysis": "", "name": "x", "values": [1]})
    with pytest.raises(ToolError):
        call_analysis_tool("analysis_set_int", host, {"analysis": "A", "name": "x", "values": ["no"]})
    with pytest.raises(ToolError):
        call_analysis_tool("launch_native_vspaero", host, {})
    assert host.calls == []


def test_host_failure_propagates_so_the_task_can_pause():
    class Failing(RecordingHost):
        def call(self, api, arguments):
            raise HostError("page closed")

    with pytest.raises(HostError, match="page closed"):
        call_analysis_tool("execute_analysis", Failing(), {"analysis": "VSPAEROSweep"})


def test_every_analysis_tool_declares_its_schema():
    for name, tool in ANALYSIS_TOOLS.items():
        assert tool.description, name
        assert tool.schema.model_json_schema(), name


def test_analysis_evidence_is_recorded(tmp_path):
    db = Database(tmp_path / "agent.db")
    db.init()
    db.save_project(Project(id="p1", name="x"))
    context = ToolContext(project_id="p1", runtime=RuntimeVersion(openvsp_version="3.55.0"),
                          record=db.save_tool_execution)
    call_analysis_tool("execute_analysis", RecordingHost(results={"ExecAnalysis": "ok"}),
                       {"analysis": "VSPAEROComputeGeometry"}, context)
    stored = db.list_tool_executions("p1")
    assert stored[0]["tool_name"] == "execute_analysis"
    assert stored[0]["api_calls"] == ["ExecAnalysis"]
    assert stored[0]["runtime"]["openvsp_version"] == "3.55.0"
