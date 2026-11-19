"""The tools are calls into the WebVSP API bridge, not a second OpenVSP."""
from __future__ import annotations

import json

import pytest

from app.compute.host import BridgeHost, HostError, RecordingHost
from app.tools.registry import ToolError, TOOLS, call_tool


def test_create_geom_calls_add_geom():
    host = RecordingHost(results={"AddGeom": "WingGeom"})
    result = call_tool("create_geom", host, {"type": "WING"})
    assert host.calls == [("AddGeom", {"type": "WING", "parent": ""})]
    assert result.value == "WingGeom"
    assert result.api_calls == ["AddGeom"]


def test_set_parameter_sets_then_updates():
    host = RecordingHost(results={"SetParmVal": 12.0})
    call_tool("set_parameter", host, {"geom_id": "g", "name": "TotalSpan", "group": "WingGeom", "value": 12.0})
    assert [api for api, _ in host.calls] == ["SetParmVal", "Update"]
    assert host.calls[0][1] == {"geom_id": "g", "name": "TotalSpan", "group": "WingGeom", "value": 12.0}


def test_mass_props_passes_the_set():
    host = RecordingHost(results={"ComputeMassProps": "MassProp_1"})
    result = call_tool("run_mass_props", host, {"set_index": -1, "num_slices": 10})
    assert host.calls[0][0] == "ComputeMassProps"
    assert host.calls[0][1]["set"] == -1
    assert result.value == "MassProp_1"


def test_invalid_arguments_are_rejected_before_the_host():
    host = RecordingHost()
    with pytest.raises(ToolError):
        call_tool("create_geom", host, {"type": ""})
    with pytest.raises(ToolError):
        call_tool("set_parameter", host, {"geom_id": "g", "name": "x", "group": "y", "value": "fast"})
    assert host.calls == []


def test_unknown_tool_is_an_error():
    with pytest.raises(ToolError):
        call_tool("launch_native_vsp", RecordingHost(), {})


def test_host_failure_propagates_so_the_task_can_pause():
    host = RecordingHost()

    def failing(api: str, arguments: dict):
        raise HostError("bridge is not connected")

    host.call = failing  # type: ignore[method-assign]
    with pytest.raises(HostError, match="bridge is not connected"):
        call_tool("create_geom", host, {"type": "WING"})


def test_bridge_host_round_trips_json():
    seen: list[dict] = []

    def send(line: str) -> str:
        request = json.loads(line)
        seen.append(request)
        return json.dumps({"id": request["id"], "ok": True, "value": {"id": "WingGeom"}})

    host = BridgeHost(send)
    assert host.call("AddGeom", {"type": "WING"}) == {"id": "WingGeom"}
    assert seen[0]["api"] == "AddGeom"
    assert seen[0]["args"] == {"type": "WING"}


def test_bridge_host_reports_host_errors():
    def send(line: str) -> str:
        request = json.loads(line)
        return json.dumps({"id": request["id"], "ok": False, "error": "unknown api"})

    with pytest.raises(HostError, match="unknown api"):
        BridgeHost(send).call("NoSuchApi", {})


def test_every_tool_declares_an_api_surface():
    for name, tool in TOOLS.items():
        assert tool.description
        assert issubclass(tool.schema, object)
        assert callable(tool.run), name
