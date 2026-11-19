"""Ask/Inspect answers questions from the live model and stored results."""
from __future__ import annotations

from app.agent.queries import answer
from app.compute.host import RecordingHost
from app.tools.registry import ToolContext


def _answer(text, host, latest=None, constraints=None):
    return answer(
        text, host, ToolContext(project_id="p1"),
        latest_artifact=lambda kind: (latest or {}).get(kind),
        constraint_summary=lambda: constraints or {"items": [], "blocking": [], "ready_to_freeze": False},
    )


def test_mass_question_reads_mass_props():
    host = RecordingHost(results={
        "ComputeMassProps": "MassProp_1",
        "FindResultsID": "MassProp_latest",
        "GetDoubleResults": [7.05],
    })
    result = _answer("当前飞机重量是多少？", host)
    assert "7.05" in result.answer
    assert result.trace[0].tool == "run_mass_props"
    assert result.trace[0].api_calls == ["ComputeMassProps"]
    assert result.trace[1].tool == "find_results"
    assert result.trace[1].api_calls == ["FindResultsID"]
    assert result.trace[2].tool == "get_double_results"
    assert result.trace[2].api_calls == ["GetDoubleResults"]


def test_mass_without_a_readable_field_is_reported():
    host = RecordingHost(results={"ComputeMassProps": "MassProp_1", "FindResultsID": "",
                                  "GetDoubleResults": []})
    result = _answer("多重？", host)
    assert result.warnings
    assert result.data["result_id"] == "MassProp_1"


def test_aero_question_uses_the_stored_sweep():
    sweep = {"mode": "sweep", "cases": [
        {"alpha": 0, "ld": 10.0}, {"alpha": 4, "ld": 15.5},
    ], "reference": {"sref": 1.4}}
    result = _answer("当前气动升阻比是多少？", RecordingHost(), latest={"aero_result": sweep})
    assert "15.50" in result.answer
    assert result.data["cases"] == sweep["cases"]


def test_constraint_question_reports_blockers():
    summary = {"items": [], "blocking": [{"name": "endurance"}], "ready_to_freeze": False}
    result = _answer("约束都满足吗？", RecordingHost(), constraints=summary)
    assert "endurance" in result.answer


def test_unknown_question_falls_back_to_the_model_snapshot():
    host = RecordingHost(results={"model_snapshot": {
        "geoms": [{"id": "g1", "name": "Wing", "type": "Wing"}], "count": 1,
    }})
    result = _answer("现在模型里有什么？", host)
    assert "1 个几何" in result.answer
    assert "Wing" in result.answer
