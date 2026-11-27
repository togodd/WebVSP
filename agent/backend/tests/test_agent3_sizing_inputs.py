"""Concept sizing must not dead-end when no legacy requirement record exists."""
from types import SimpleNamespace

from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.domain.schemas import Project
from app.store.sqlite_store import Database

INPUTS = {"mtow_kg": 4.0, "layout": "conventional", "cruise_speed_mps": 50.0,
          "endurance_h": 1.0, "propulsion": "electric", "sizing_profile": "small_prop_fixed_wing_v1", "propeller_efficiency": 0.75}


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
    assert {"mission.cruise_speed", "aircraft.mtow", "aircraft.sizing_profile", "propulsion.type"} <= set(missing)
    assert "mtow_kg" in result.data["accepted_inputs"]


def test_sizing_only_studies_explicit_masses(tmp_path):
    inputs = {key: value for key, value in INPUTS.items() if key != "mtow_kg"}
    result = _run(_registry(tmp_path), **inputs, study_masses_kg=[3, 5])
    assert result.ok, result
    rows = result.data["weight_study"]
    assert [row["mtow_kg"] for row in rows] == [3, 5]
    assert all(row["wing_area_m2"] > 0 and row["constraints"] and row["profile"] for row in rows)


def test_sizing_accepts_explicit_inputs_without_a_stored_requirement(tmp_path):
    result = _run(_registry(tmp_path), **INPUTS)
    assert result.ok, result
    assert result.data["span_m"] > 0 and result.data["wing_area_m2"] > 0
    assert result.data["layout"] == "conventional"


def test_contradictory_speed_rejected_and_low_cruise_fails_screen(tmp_path):
    registry = _registry(tmp_path)
    resp = _run(registry, **{**INPUTS, "cruise_speed_mps": 5, "max_speed_mps": 3})
    assert not resp.ok and resp.data["code"] == "SIZING_CONFLICT"
    low = _run(registry, **{**INPUTS, "cruise_speed_mps": 5})
    assert low.ok and next(row for row in low.data["constraints"] if row["name"] == "cruise_above_stall")["status"] == "violated"


def test_range_only_uses_explicit_single_leg_assumption(tmp_path):
    registry = _registry(tmp_path)
    inputs = {key: value for key, value in INPUTS.items() if key != "endurance_h"}
    inputs.update(cruise_speed_mps=20, range_km=72)
    required = _run(registry, **inputs)
    assert not required.ok and required.data["missing"] == ["mission.model"]
    estimated = _run(registry, **inputs, mission_model="steady_cruise_no_wind")
    assert estimated.ok and estimated.data["endurance_h"] == 1
    assert estimated.data["requirements"]["mission"]["endurance"] is None
    assert next(row for row in estimated.data["constraints"] if row["name"] == "range")["status"] == "inconclusive"
    longer = _run(registry, **{**inputs, "range_km": 144, "endurance_h": 1}, mission_model="steady_cruise_no_wind")
    assert longer.ok and longer.data["endurance_h"] == 2


def test_unsupported_profile_or_propulsion_never_defaults(tmp_path):
    registry = _registry(tmp_path)
    assert _run(registry, **{**INPUTS, "mtow_kg": 9000}).data["code"] == "SIZING_PROFILE_UNSUPPORTED"
    assert _run(registry, **{**INPUTS, "propulsion": "turboprop"}).data["code"] == "SIZING_INVALID_INPUT"
