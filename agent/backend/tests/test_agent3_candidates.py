"""Candidates: isolated changes, evidence-gated comparison and guarded promotion."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent3 import candidates as candidates_module
from app.agent3.runtime import Runtime
from app.agent3.models import ToolCall
from app.agent3.tools_impl import build_registry
from app.api.main import create_app
from app.config import Settings
from app.compute.host import RecordingHost
from app.models.client import ChatClient, LLMConfig


def _setup():
    client = TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))
    client.app.state.agent.llm = ChatClient(LLMConfig(base_url="http://127.0.0.1:9", api_key="",
                                                      model="test", session="t"))
    project = client.post("/api/projects", json={"name": "cand"}).json()
    state = client.app.state.agent
    runtime = Runtime(state, state.a3store)
    runtime.registry = build_registry(runtime, project["id"])
    return client, project["id"], state, runtime


def test_candidate_creation_does_not_touch_the_model():
    client, pid, state, runtime = _setup()
    result = runtime.registry.execute(ToolCall(name="candidate.create", arguments={
        "changes": [{"geom_id": "w1", "key": "XSec.Sweep#1", "from_value": 0, "to_value": 10}],
        "objective": "maximise L/D",
    }), "th")
    assert result.ok
    assert result.data["status"] == "open"
    assert result.data["changes"][0]["to_value"] == 10


def test_promotion_is_refused_when_the_base_moved():
    client, pid, state, runtime = _setup()
    created = runtime.registry.execute(ToolCall(name="candidate.create", arguments={
        "changes": [{"geom_id": "w1", "key": "XSec.Sweep#1", "to_value": 10}]}), "th")
    stale = created.data["id"]
    project = state.database.get_project(pid)
    project.current_revision_id = "r19"
    state.database.save_project(project)
    state.hosts.connect(RecordingHost(results={"query_params": {"XSec.Sweep#1": {"value": 0}}}))
    promoted = runtime.registry.execute(ToolCall(name="candidate.promote",
                                                 arguments={"candidate_id": stale}), "th")
    assert not promoted.ok
    assert "STALE_BASE" in (promoted.error or "")


def test_promotion_writes_reads_back_and_marks_the_candidate():
    client, pid, state, runtime = _setup()
    created = runtime.registry.execute(ToolCall(name="candidate.create", arguments={
        "changes": [{"geom_id": "w1", "key": "XSec.Sweep#1", "to_value": 10}]}), "th")
    candidate_id = created.data["id"]
    state.hosts.connect(RecordingHost(results={
        "query_params": {"XSec.Sweep#1": {"value": 10}},
        "set_geom_parm": 10,
    }))
    promoted = runtime.registry.execute(ToolCall(name="candidate.promote",
                                                 arguments={"candidate_id": candidate_id}), "th")
    assert promoted.ok, promoted.error
    assert promoted.data["applied"][0]["value"] == 10
    again = runtime.registry.execute(ToolCall(name="candidate.promote",
                                              arguments={"candidate_id": candidate_id}), "th")
    assert not again.ok
    assert "ALREADY_FINAL" in (again.error or "")


def test_compare_does_not_rank_candidates_without_evidence():
    candidates = [
        candidates_module.create("p", "r1", [{"geom_id": "w", "key": "k", "to_value": 1}], "ld"),
        candidates_module.create("p", "r1", [{"geom_id": "w", "key": "k", "to_value": 2}], "ld"),
    ]
    compared = candidates_module.compare(candidates, {candidates[0].id: {"score": 14.0}})
    assert compared["ranking"] == [candidates[0].id]
    assert compared["unranked"] == [candidates[1].id]


def test_readback_mismatch_reports_unknown_effect():
    client, pid, state, runtime = _setup()
    created = runtime.registry.execute(ToolCall(name="candidate.create", arguments={
        "changes": [{"geom_id": "w1", "key": "k", "to_value": 10}]}), "th")
    state.hosts.connect(RecordingHost(results={
        "query_params": {"k": {"value": 3}},
        "set_geom_parm": 10,
    }))
    promoted = runtime.registry.execute(ToolCall(name="candidate.promote",
                                                 arguments={"candidate_id": created.data["id"]}), "th")
    assert not promoted.ok
    assert "UNKNOWN_EFFECT" in (promoted.error or "")
