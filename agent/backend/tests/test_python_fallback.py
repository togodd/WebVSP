"""Ad-hoc questions and the Python fallback.

The design pipeline answers "design me an aircraft". These tools answer "what is
the current aircraft?" and "run this script": they read or execute against the live
page model without starting a design run.
"""
from __future__ import annotations

import pytest

from app.compute.host import RecordingHost
from app.domain.schemas import Project
from app.store.sqlite_store import Database
from app.tools.registry import ToolContext, ToolError, call_tool


def test_model_snapshot_reads_the_live_geoms():
    host = RecordingHost(results={"model_snapshot": {
        "geoms": [{"id": "g1", "name": "Wing", "type": "Wing"}], "count": 1,
    }})
    result = call_tool("model_snapshot", host, {})
    assert result.outputs["count"] == 1
    assert host.calls == [("model_snapshot", {})]


def test_run_python_returns_stdout_and_value():
    host = RecordingHost(results={"run_python": {"ok": True, "stdout": "hello\n", "value": 42}})
    result = call_tool("run_python", host, {"code": "print('hello'); 42"})
    assert result.outputs["value"] == 42
    assert result.outputs["stdout"] == "hello\n"
    assert host.calls[0][1]["code"].startswith("print")


def test_run_python_failure_is_a_tool_error():
    host = RecordingHost(results={"run_python": {"ok": False, "stdout": "", "error": "boom"}})
    with pytest.raises(ToolError, match="boom"):
        call_tool("run_python", host, {"code": "raise RuntimeError('boom')"})


def test_run_python_evidence_is_recorded(tmp_path):
    db = Database(tmp_path / "agent.db")
    db.init()
    db.save_project(Project(id="p1", name="x"))
    host = RecordingHost(results={"run_python": {"ok": True, "stdout": "", "value": "ok"}})
    call_tool("run_python", host, {"code": "1"}, ToolContext(project_id="p1", record=db.save_tool_execution))
    stored = db.list_tool_executions("p1")
    assert stored[0]["tool_name"] == "run_python"
    assert stored[0]["inputs"]["code"] == "1"
