"""Design Doc, planner and policy: one sentence, one undoable action."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.design_doc import build_doc, diff
from app.agent.planner import PlanAction, plan_turn, route_rules
from app.agent.policy import classify
from app.api.main import create_app
from app.config import Settings
from app.skills.requirements.analyze import analyze


def _requirements(text="10 kg，50 km/h，2 小时，常规布局，电动"):
    return analyze(text).requirements


def test_doc_uses_display_units():
    doc = build_doc(_requirements(), None, None, project_id="p1")
    values = {param.name: param.value for param in doc.params}
    assert values["mtow"] == 10
    assert abs(values["cruise_speed"] - 50) < 1e-3
    assert abs(values["endurance"] - 2) < 1e-6


def test_planner_reads_a_patch_from_a_sentence():
    action = route_rules("把巡航速度降到 45")
    assert action.intent == "patch"
    assert action.changes[0].name == "cruise_speed"
    assert action.changes[0].new == 45


def test_planner_separates_whatif_from_patch():
    assert route_rules("如果续航 4 小时呢").intent == "whatif"
    assert route_rules("冻结这个设计").intent == "freeze"
    assert route_rules("设计一架 25 kg 的飞翼").intent == "design"
    assert route_rules("当前重量是多少").intent == "answer"


def test_policy_auto_for_single_change_and_modal_for_freeze():
    doc = build_doc(_requirements(), None, None)
    auto = PlanAction(intent="patch", changes=[{"name": "cruise_speed", "new": 45}])
    assert classify(auto, doc)[0] == "auto"
    assert classify(PlanAction(intent="freeze"), doc)[0] == "modal"
    assert classify(PlanAction(intent="whatif"), doc)[0] == "auto"


def test_policy_inline_for_locked_parameters():
    doc = build_doc(_requirements("10 kg，50 km/h，2 小时，常规布局，电动，最大翼展 3 m"), None, None)
    action = PlanAction(intent="patch", changes=[{"name": "wingspan_limit", "new": 2.8}])
    risk, reason = classify(action, doc)
    assert risk == "inline"
    assert "锁定" in reason


def test_llm_patch_with_unknown_parameter_is_ignored():
    class Fake:
        config = type("Config", (), {"configured": True})()

        def json_object(self, messages, max_tokens=900):
            return {"intent": "patch", "changes": [{"name": "warp_drive", "new": 9}],
                    "reason": "x", "confidence": 0.9}

    action = plan_turn("随便改一下", build_doc(_requirements(), None, None), Fake())
    assert action.intent == "answer"
    assert action.changes == []


def test_diff_marks_direction():
    rows = diff({"total_mass": 6.0, "endurance_h": 4.0},
                {"total_mass": 7.0, "endurance_h": 5.0})
    by_metric = {row.metric: row for row in rows}
    assert by_metric["total_mass"].direction == "worse"
    assert by_metric["endurance_h"].direction == "better"


def test_patch_applies_recomputes_and_undoes():
    with TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure())) as client:
        project = client.post("/api/projects", json={"name": "vibe"}).json()
        pid = project["id"]
        client.post(f"/api/projects/{pid}/requirements/analyze",
                    json={"text": "10 kg，50 km/h，2 小时，常规布局，电动", "apply": True})
        turn = client.post(f"/api/projects/{pid}/agent/turn",
                           json={"text": "把巡航速度降到 45"}).json()
        assert turn["action"]["intent"] == "patch"
        assert turn["action"]["risk"] == "auto"
        assert turn["delta"]
        requirements = client.get(f"/api/projects/{pid}").json()["requirements"]
        assert abs(requirements["mission"]["cruise_speed"]["normalized_value"] - 12.5) < 1e-6
        undo = client.post(f"/api/projects/{pid}/agent/undo").json()
        assert "撤销" in undo["summary"]
        restored = client.get(f"/api/projects/{pid}").json()["requirements"]
        assert abs(restored["mission"]["cruise_speed"]["normalized_value"] - 13.888889) < 1e-6


def test_whatif_does_not_change_the_project():
    with TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure())) as client:
        pid = client.post("/api/projects", json={"name": "vibe"}).json()["id"]
        client.post(f"/api/projects/{pid}/requirements/analyze",
                    json={"text": "10 kg，50 km/h，2 小时，常规布局，电动", "apply": True})
        result = client.post(f"/api/projects/{pid}/agent/whatif",
                             json={"overrides": {"endurance": 4}}).json()
        assert result["delta"]
        requirements = client.get(f"/api/projects/{pid}").json()["requirements"]
        assert abs(requirements["mission"]["endurance"]["normalized_value"] - 7200) < 1e-6


def test_freeze_refuses_without_passing_constraints():
    with TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure())) as client:
        pid = client.post("/api/projects", json={"name": "empty"}).json()["id"]
        result = client.post(f"/api/projects/{pid}/agent/freeze").json()
        assert result["frozen"] is False
        assert "约束" in result["summary"]
