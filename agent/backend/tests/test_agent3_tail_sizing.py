"""Tail sizing: the algebra must round-trip, and missing inputs must never be invented."""
import math

import pytest

from app.agent3.tail_sizing import SizingError, size_tail

WING = {"wing_area": 0.72, "mac": 0.249, "span": 3.0}


def test_horizontal_area_from_volume_and_arm():
    result = size_tail(solve="horizontal_area", **WING, target_v_h=0.6, tail_arm=1.0)
    # V_H = S_h*l_h/(S_w*MAC) => S_h = V_H*S_w*MAC/l_h
    assert result.values["horizontal_area"] == pytest.approx(0.6 * 0.72 * 0.249 / 1.0, abs=1e-6)


def test_tail_arm_from_volume_and_area():
    result = size_tail(solve="tail_arm", **WING, target_v_h=0.6, horizontal_area=0.107568)
    assert result.values["tail_arm"] == pytest.approx(1.0, abs=1e-6)


def test_vertical_area_uses_span_not_mac():
    result = size_tail(solve="vertical_area", **WING, target_v_v=0.04, tail_arm=1.2)
    assert result.values["vertical_area"] == pytest.approx(0.04 * 0.72 * 3.0 / 1.2, abs=1e-6)


def test_both_areas_at_one_arm():
    result = size_tail(solve="both_areas", **WING, target_v_h=0.6, target_v_v=0.04, tail_arm=1.2)
    assert result.values["horizontal_area"] == pytest.approx(0.6 * 0.72 * 0.249 / 1.2, abs=1e-6)
    assert result.values["vertical_area"] == pytest.approx(0.04 * 0.72 * 3.0 / 1.2, abs=1e-6)
    assert result.values["tail_arm"] == result.values["vertical_tail_arm"] == pytest.approx(1.2)


def test_independent_arms_in_joint_solution_match_individual_solvers():
    wing = {"wing_area": 20, "mac": 2, "span": 10}
    joint = size_tail(solve="both_areas", **wing, target_v_h=.6, target_v_v=.05, tail_arm=4, vertical_tail_arm=2).values
    horizontal = size_tail(solve="horizontal_area", **wing, target_v_h=.6, tail_arm=4).values
    vertical = size_tail(solve="vertical_area", **wing, target_v_v=.05, vertical_tail_arm=2).values
    assert joint["horizontal_area"] == horizontal["horizontal_area"] == pytest.approx(6.0)
    assert joint["vertical_area"] == vertical["vertical_area"] == pytest.approx(5.0)
    assert joint["vertical_tail_arm"] == 2


def test_solved_area_round_trips_through_evaluate():
    solved = size_tail(solve="horizontal_area", **WING, target_v_h=0.75, tail_arm=0.9)
    check = size_tail(solve="evaluate", **WING, horizontal_area=solved.values["horizontal_area"], tail_arm=0.9)
    assert check.values["volume_h"] == pytest.approx(0.75, abs=1e-6)


def test_evaluate_reports_an_actual_layout_and_flags_an_out_of_range_volume():
    small = size_tail(solve="evaluate", **WING, horizontal_area=0.03, tail_arm=0.5)
    assert small.values["volume_h"] == pytest.approx(0.03 * 0.5 / (0.72 * 0.249), abs=1e-6)
    assert any(w["code"] == "H_VOLUME" for w in small.warnings)


def test_arm_can_come_from_a_fuselage_length_and_a_stated_fraction():
    result = size_tail(solve="horizontal_area", **WING, target_v_h=0.6, fuselage_length=1.6, tail_arm_fraction=0.65)
    assert result.values["tail_arm"] == pytest.approx(1.04)
    assert result.values["horizontal_area"] == pytest.approx(0.6 * 0.72 * 0.249 / 1.04, abs=1e-6)


def test_tail_geometry_from_aspect_ratio_and_taper():
    result = size_tail(solve="horizontal_area", **WING, target_v_h=0.6, tail_arm=1.0,
                       horizontal_aspect_ratio=4.5, horizontal_taper=0.5)
    tail = result.geometry["horizontal_tail"]
    assert tail["span"] == pytest.approx(math.sqrt(4.5 * result.values["horizontal_area"]), abs=1e-6)
    assert tail["mean_chord"] == pytest.approx(result.values["horizontal_area"] / tail["span"], abs=1e-6)
    assert tail["tip_chord"] == pytest.approx(tail["root_chord"] * 0.5, abs=1e-6)


def test_suggests_a_fuselage_long_enough_for_the_arm():
    result = size_tail(solve="tail_arm", **WING, target_v_h=0.6, horizontal_area=0.1)
    assert result.values["suggested_fuselage_length"] == pytest.approx(result.values["tail_arm"] / 0.65, abs=1e-6)


@pytest.mark.parametrize("missing", ["target_v_h", "tail_arm"])
def test_missing_inputs_are_named_not_invented(missing):
    kwargs = {"solve": "horizontal_area", **WING, "target_v_h": 0.6, "tail_arm": 1.0}
    kwargs.pop(missing)
    with pytest.raises(SizingError) as error:
        size_tail(**kwargs)
    assert missing in error.value.details.get("missing", []) or missing in str(error.value)


@pytest.mark.parametrize("bad", [{"wing_area": 0}, {"mac": -1}, {"span": float("nan")}, {"span": True}])
def test_invalid_wing_inputs_are_rejected(bad):
    kwargs = {**WING, **bad}
    with pytest.raises(SizingError):
        size_tail(solve="horizontal_area", target_v_h=0.6, tail_arm=1.0, **kwargs)


def test_warnings_are_advisory_not_failures():
    # A deliberately short arm: still solved, but flagged.
    result = size_tail(solve="horizontal_area", **WING, target_v_h=0.6, tail_arm=0.2)
    codes = {warning["code"] for warning in result.warnings}
    assert "ARM_TO_MAC" in codes
    assert result.values["horizontal_area"] > 0


# ---------------------------------------------------------------- tool surface

def _registry(tmp_path):
    from types import SimpleNamespace

    from app.agent3.store import AgentStore
    from app.agent3.tools_impl import build_registry
    from app.domain.schemas import Project
    from app.store.sqlite_store import Database

    db = Database(tmp_path / "tail.db")
    db.init()
    db.save_project(Project(id="p", name="p"))
    runtime = SimpleNamespace(state=SimpleNamespace(database=db),
                              store=AgentStore(tmp_path / "agent.db"), _browser_session=None)
    return build_registry(runtime, "p")


def _call(tmp_path, **arguments):
    from app.agent3.models import ToolCall

    return _registry(tmp_path).execute(ToolCall(name="tail_sizing", arguments=arguments), "thread")


def test_tool_returns_numbers_and_advisories(tmp_path):
    result = _call(tmp_path, solve="horizontal_area", wing_area=0.72, mac=0.249, span=3.0,
                   target_v_h=0.6, tail_arm=1.2, horizontal_aspect_ratio=4.5, horizontal_taper=0.5)
    assert result.ok, result
    values = result.data["values"]
    assert values["horizontal_area"] == pytest.approx(0.6 * 0.72 * 0.249 / 1.2, abs=1e-6)
    assert result.data["geometry"]["horizontal_tail"]["span"] > 0
    assert isinstance(result.data["warnings"], list)


def test_tool_rejects_a_missing_required_input_with_the_field_named(tmp_path):
    result = _call(tmp_path, solve="horizontal_area", wing_area=0.72, mac=0.249, span=3.0, target_v_h=0.6)
    assert not result.ok
    assert "tail_arm" in str(result.error)
    assert result.data["missing"] == ["tail_arm"]


def test_tool_rejects_impossible_values(tmp_path):
    for bad in ({"wing_area": 0}, {"mac": -2}, {"target_v_h": 99}):
        kwargs = {"solve": "horizontal_area", "wing_area": 0.72, "mac": 0.249, "span": 3.0,
                  "target_v_h": 0.6, "tail_arm": 1.0, **bad}
        result = _call(tmp_path, **kwargs)
        assert not result.ok, bad


def test_tool_evaluate_mode_closes_the_loop(tmp_path):
    solved = _call(tmp_path, solve="vertical_area", wing_area=0.72, mac=0.249, span=3.0,
                   target_v_v=0.04, tail_arm=1.2)
    area = solved.data["values"]["vertical_area"]
    check = _call(tmp_path, solve="evaluate", wing_area=0.72, mac=0.249, span=3.0,
                  vertical_area=area, tail_arm=1.2)
    assert check.data["values"]["volume_v"] == pytest.approx(0.04, abs=1e-6)


def test_evaluate_does_not_suggest_a_fuselage():
    """Evaluating an existing layout must not quietly propose a new fuselage length."""
    result = size_tail(solve="evaluate", **WING, horizontal_area=0.09, tail_arm=1.2)
    assert result.values["volume_h"] == pytest.approx(0.09 * 1.2 / (0.72 * 0.249), abs=1e-6)
    assert "suggested_fuselage_length" not in result.values
