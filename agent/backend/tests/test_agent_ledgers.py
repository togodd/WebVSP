"""Plan approval, progress and memory are derived from domain state."""
from __future__ import annotations

from app.agent.ledger import build_design_ledger, build_progress
from app.agent.memory import build_memory
from app.domain.schemas import Concept, Layout, Propulsion, Requirements
from app.skills.requirements.analyze import analyze


def test_plan_has_ordered_tasks_with_dependencies():
    requirements = analyze("10 kg，50 km/h，2 小时，常规布局，电动").requirements
    ledger = build_design_ledger("p1", "设计一架无人机", requirements)
    assert ledger.status == "proposed"
    assert [task.id for task in ledger.tasks][0] == "task-requirements"
    assert ledger.tasks[1].depends_on == ["task-requirements"]
    assert all(task.status == "pending" for task in ledger.tasks)


def test_plan_blocks_on_missing_requirements():
    requirements = Requirements()
    ledger = build_design_ledger("p1", "设计一架无人机", requirements)
    assert ledger.tasks[0].status == "blocked"
    assert "缺少" in ledger.tasks[0].note


def test_progress_separates_facts_verified_and_risks():
    requirements = analyze("10 kg，50 km/h，2 小时，常规布局，电动").requirements.model_dump(mode="json")
    progress = build_progress(
        "p1", requirements,
        sizing={"wing_area_m2": 1.4, "span_m": 3.0, "stall_speed_mps": 9.2, "constraints": []},
        geometry={"metadata": {"checks": {"wing.span": True}}},
        sweep={"cases": [{"converged": True}, {"converged": False}], "reference": {"sref": 1.4}},
        performance={"lift_to_drag": 14.2, "endurance_h": 5.2, "range_km": 260, "warnings": []},
        constraints={"blocking": [], "ready_to_freeze": False},
    )
    assert any("最大起飞重量" in fact for fact in progress.facts)
    names = {item.name for item in progress.verified}
    assert {"初步尺寸", "几何", "VSPAERO 扫描", "巡航性能"} <= names
    assert any("1/2" in risk for risk in progress.risks)
    assert progress.next_steps == ["设计可以冻结，生成报告"]


def test_progress_points_at_the_next_missing_step():
    progress = build_progress("p1", None, None, None, None, None,
                              {"blocking": [], "ready_to_freeze": False})
    assert "确认需求并运行初步尺寸" in progress.next_steps
    assert progress.verified == []
    assert progress.ready_to_freeze is False


def test_progress_skips_stages_without_data():
    progress = build_progress(
        "p1", None,
        sizing={"wing_area_m2": 1.4, "span_m": 3.0, "stall_speed_mps": 9.2, "constraints": []},
        geometry=None, sweep=None, performance=None,
        constraints={"blocking": [], "ready_to_freeze": False},
    )
    assert [item.name for item in progress.verified] == ["初步尺寸"]
    assert "构建 OpenVSP 几何" in progress.next_steps


def test_memory_separates_decisions_and_rejections():
    concept = Concept(id="concept-conventional", name="常规布局",
                      layout=Layout.conventional, propulsion=Propulsion.electric)
    memory = build_memory(
        {"aircraft": {"mtow": {"normalized_value": 10, "normalized_unit": "kg", "source": "user"}}},
        [
            {"status": "approved", "summary": "选择概念", "payload": {"concept_id": concept.id}},
            {"status": "rejected", "summary": "拒绝飞翼", "payload": {"concept_id": "concept-flying_wing"}},
        ],
        [concept.model_dump(mode="json")],
        {"assumptions": {"eta_prop": 0.78}},
        ["1 个工况未收敛"],
    )
    assert memory.facts and "10" in memory.facts[0].text
    assert memory.decisions[0].text.startswith("选择概念")
    assert memory.rejected[0].text.startswith("拒绝飞翼")
    assert memory.assumptions[0].text == "eta_prop = 0.78"
    assert memory.risks[0].text == "1 个工况未收敛"
