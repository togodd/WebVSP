"""Concept sizing must not dead-end when no legacy requirement record exists."""
from types import SimpleNamespace

from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.domain.schemas import Project
from app.store.sqlite_store import Database

INPUTS = {"mtow_kg": 4.0, "layout": "conventional", "cruise_speed_mps": 50.0,
          "endurance_h": 1.0, "propulsion": "electric", "propeller_efficiency": 0.75}


def _registry(tmp_path):
    db = Database(tmp_path / "sizing.db")
    db.init()
    db.save_project(Project(id="p", name="p"))
    runtime = SimpleNamespace(state=SimpleNamespace(database=db), store=AgentStore(tmp_path / "agent.db"),
                              _browser_session=None)
    return build_registry(runtime, "p")


def _run(registry, **arguments):
    return registry.execute(ToolCall(name="sizing.estimate", arguments=arguments), "thread")


def test_sizing_needs_explicit_inputs_and_says_which(tmp_path):
    result = _run(_registry(tmp_path))
    assert not result.ok
    missing = result.data["missing"]
    # Mass is optional (a weight-range study is returned instead); the design
    # point and propulsion defaults are what still block a single estimate.
    assert "mission.cruise_speed" in missing and "aircraft.mtow" not in missing
    assert "mtow_kg" in result.data["accepted_inputs"]


def test_sizing_studies_a_weight_range_when_mass_is_unknown(tmp_path):
    result = _run(_registry(tmp_path), cruise_speed_mps=50.0, endurance_h=1.0)
    assert result.ok, result
    rows = result.data["weight_study"]
    assert [row["mtow_kg"] for row in rows] == [2.5, 4.0, 6.0]
    assert all(row["wing_area_m2"] > 0 for row in rows)
    assert any("propulsion" in item for item in result.data["assumed_inputs"])


def test_sizing_accepts_explicit_inputs_without_a_stored_requirement(tmp_path):
    result = _run(_registry(tmp_path), **INPUTS)
    assert result.ok, result
    assert result.data["span_m"] > 0 and result.data["wing_area_m2"] > 0
    assert result.data["layout"] == "conventional"
