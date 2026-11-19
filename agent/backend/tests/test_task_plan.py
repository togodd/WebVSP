"""Plans are generated per task and executed step by step."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def test_optimization_plan_and_run():
    with TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure())) as client:
        pid = client.post("/api/projects", json={"name": "opt"}).json()["id"]
        client.post(f"/api/projects/{pid}/requirements/analyze",
                    json={"text": "10 kg，50 km/h，2 小时，常规布局，电动", "apply": True})
        plan = client.post(f"/api/projects/{pid}/agent/plan",
                           json={"text": "优化巡航速度，让续航最长"}).json()
        assert [step["tool"] for step in plan["steps"]] == ["optimize", "apply_best"]
        run = client.post(f"/api/projects/{pid}/agent/plan/run",
                          json={"plan": plan, "confirm": False}).json()
        steps = run["plan"]["steps"]
        assert steps[0]["status"] == "done"
        best = steps[0]["result"]["best"]
        assert best["param"] == "cruise_speed"
        assert len(steps[0]["result"]["candidates"]) == 9
        assert steps[1]["status"] == "blocked"


def test_applying_the_best_value_writes_a_patch():
    with TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure())) as client:
        pid = client.post("/api/projects", json={"name": "opt"}).json()["id"]
        client.post(f"/api/projects/{pid}/requirements/analyze",
                    json={"text": "10 kg，50 km/h，2 小时，常规布局，电动", "apply": True})
        plan = client.post(f"/api/projects/{pid}/agent/plan",
                           json={"text": "优化巡航速度，让续航最长"}).json()
        run = client.post(f"/api/projects/{pid}/agent/plan/run",
                          json={"plan": plan, "confirm": True}).json()
        assert run["plan"]["steps"][1]["status"] == "done"
        requirements = client.get(f"/api/projects/{pid}").json()["requirements"]
        speed = requirements["mission"]["cruise_speed"]["normalized_value"]
        assert speed < 13.888889


def test_inspect_needs_the_page():
    with TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure())) as client:
        pid = client.post("/api/projects", json={"name": "page"}).json()["id"]
        plan = client.post(f"/api/projects/{pid}/agent/plan",
                           json={"text": "看看导入模型的参数"}).json()
        run = client.post(f"/api/projects/{pid}/agent/plan/run",
                          json={"plan": plan, "confirm": False}).json()
        assert run["failed"] == "s1"
        assert "页面" in run["error"]


def test_analysis_plan_submits_a_task():
    with TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure())) as client:
        pid = client.post("/api/projects", json={"name": "aero"}).json()["id"]
        plan = client.post(f"/api/projects/{pid}/agent/plan",
                           json={"text": "跑一次 VSPAERO 气动分析"}).json()
        assert plan["steps"][0]["tool"] == "analysis"
        run = client.post(f"/api/projects/{pid}/agent/plan/run",
                          json={"plan": plan, "confirm": False}).json()
        assert run.get("waiting_task") or run["plan"]["steps"][0]["status"] in ("done", "failed")
