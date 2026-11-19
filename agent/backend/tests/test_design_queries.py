"""Simple questions are answered from the design, not from an empty page model."""
from __future__ import annotations

from app.agent.queries import answer
from app.compute.host import RecordingHost
from app.tools.registry import ToolContext

SIZING = {
    "span_m": 3.74, "wing_area_m2": 1.4, "aspect_ratio": 10.0,
    "stall_speed_mps": 9.2, "lift_to_drag": 27.1, "cruise_power_w": 40.0,
    "endurance_h": 5.2, "range_km": 260.0,
    "mass": {"total_kg": 5.79, "structure_kg": 3.2, "energy_storage_kg": 1.44},
}
PERFORMANCE = {"lift_to_drag": 27.1, "cruise_power_w": 40.0, "endurance_h": 5.2, "range_km": 260.0}


def _answer(text, design=None):
    host = RecordingHost(results={"model_snapshot": {"geoms": []}})
    return answer(text, host, ToolContext(project_id="p1"),
                  latest_artifact=lambda kind: None,
                  constraint_summary=lambda: {"blocking": [], "items": []},
                  design=design)


def test_span_comes_from_the_design_even_when_the_page_is_empty():
    result = _answer("翼展是多少？", {"sizing": SIZING, "performance": PERFORMANCE})
    assert "3.74" in result.answer
    assert "设计" in result.answer
    assert result.trace[0].tool == "design_doc"


def test_weight_is_the_design_mass_not_an_empty_model():
    result = _answer("当前飞机的重量是多少？", {"sizing": SIZING})
    assert "5.79" in result.answer
    assert "结构" in result.answer
    assert result.warnings


def test_endurance_reads_performance_then_sizing():
    result = _answer("续航多少？", {"sizing": SIZING, "performance": PERFORMANCE})
    assert "5.2" in result.answer
    assert "h" in result.answer


def test_question_about_geometry_still_uses_the_page_model():
    result = _answer("当前模型有几个几何？", {"sizing": SIZING})
    assert "0 个几何" in result.answer
    assert "design_doc" not in {item.tool for item in result.trace}


def test_without_a_design_it_falls_back_to_the_page():
    result = _answer("翼展是多少？", None)
    assert "0 个几何" in result.answer
