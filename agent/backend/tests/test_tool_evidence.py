"""Unified tool envelope and geometry evidence persistence."""
from __future__ import annotations

from app.compute.host import RecordingHost
from app.domain.schemas import Project, RuntimeVersion
from app.store.sqlite_store import Database
from app.tools.registry import ToolContext, call_tool


def test_tool_envelope_has_inputs_outputs_calls_and_context():
    host = RecordingHost(results={"AddGeom": "wing-1"})
    result = call_tool(
        "create_geom",
        host,
        {"type": "WING"},
        ToolContext(project_id="p1", revision_id="r1", task_id="t1", runtime=RuntimeVersion(openvsp_version="3.55.0")),
    )
    assert result.execution_id
    assert result.tool_name == "create_geom"
    assert result.inputs == {"type": "WING", "parent": ""}
    assert result.outputs == "wing-1"
    assert result.api_calls == ["AddGeom"]
    assert result.project_id == "p1"
    assert result.revision_id == "r1"
    assert result.task_id == "t1"
    assert result.runtime.openvsp_version == "3.55.0"


def test_tool_execution_round_trips_in_sqlite(tmp_path):
    db = Database(tmp_path / "agent.db")
    db.init()
    db.save_project(Project(id="p1", name="test"))
    result = call_tool("create_geom", RecordingHost(results={"AddGeom": "g1"}), {"type": "WING"},
                       ToolContext(project_id="p1", record=db.save_tool_execution))
    assert db.list_tool_executions("p1") == [result.model_dump(mode="json")]
