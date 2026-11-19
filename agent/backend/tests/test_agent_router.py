"""Router, Ask/Inspect queries and Script Lab policy."""
from __future__ import annotations

import pytest

from app.agent.router import classify_script, route


def test_questions_route_to_ask_inspect():
    decision = route("当前飞机的重量是多少？")
    assert decision.mode == "ask_inspect"
    assert "run_mass_props" in decision.suggested_tools
    assert decision.requires_approval is False


def test_design_request_routes_to_design_and_needs_approval():
    decision = route("设计一架 10 kg、巡航 50 km/h、续航 2 小时的电动固定翼无人机")
    assert decision.mode == "design"
    assert decision.requires_approval is True


def test_analysis_request_routes_to_analysis():
    decision = route("跑一次 VSPAERO 扫描，攻角 -2 到 6 度")
    assert decision.mode == "analysis"


def test_code_routes_to_script():
    decision = route("执行这段 Python：print(len(vsp.FindGeoms()))")
    assert decision.mode == "script"
    assert decision.requires_approval is True


def test_script_classification_separates_read_write_and_analysis():
    assert classify_script("print(len(vsp.FindGeoms()))").kind == "read"
    assert classify_script("vsp.ExecAnalysis('VSPAEROComputeGeometry')").kind == "analysis"
    write = classify_script("vsp.SetParmVal(geom, 'TotalSpan', 'WingGeom', 3.0); vsp.Update()")
    assert write.kind == "write"
    assert "SetParmVal" in write.apis
    assert write.reason
