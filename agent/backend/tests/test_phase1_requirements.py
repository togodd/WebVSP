"""Phase 1 tests: unit parsing, extraction, questions, concerns and the API."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.schemas import Layout, Propulsion, QuantityStatus
from app.skills.requirements.analyze import analyze
from app.skills.requirements.units import find_number, normalize_number


# ------------------------------------------------------------------- units


def test_normalizes_mass_speed_and_duration():
    assert normalize_number("10", "kg").normalized_value == 10
    assert round(normalize_number("22", "lb").normalized_value, 3) == 9.979
    assert round(normalize_number("50", "km/h").normalized_value, 4) == 13.8889
    assert normalize_number("2", "h").normalized_value == 7200
    assert normalize_number("30", "min").normalized_value == 1800


def test_thousands_separators_and_decimal_commas():
    assert normalize_number("1,200", "m").normalized_value == 1200
    assert normalize_number("1,200.5", "m").normalized_value == 1200.5
    assert normalize_number("12,5", "m").normalized_value == 12.5


def test_unknown_unit_is_rejected():
    assert normalize_number("3", "furlong") is None


def test_find_number_prefers_the_requested_family():
    text = "总重 10 kg，翼展 3 m，巡航 50 km/h，续航 2 h"
    assert find_number(text, "kg").value == 10
    assert find_number(text, "m").value == 3
    assert round(find_number(text, "km/h").normalized_value, 3) == 13.889


# --------------------------------------------------------------- extraction


def test_chinese_requirement_sentence():
    analysis = analyze(
        "设计一架 10 kg、巡航速度 50 km/h、续航 2 小时的电动固定翼无人机，"
        "常规布局，载荷 1 kg，最大翼展 3 米。"
    )
    requirements = analysis.requirements
    assert requirements.aircraft.mtow.value == 10
    assert requirements.aircraft.mtow.status is QuantityStatus.hard_constraint
    assert requirements.mission.cruise_speed.normalized_unit == "m/s"
    assert round(requirements.mission.cruise_speed.normalized_value, 3) == 13.889
    assert requirements.mission.endurance.normalized_value == 7200
    assert requirements.mission.payload_mass.value == 1
    assert requirements.aircraft.wingspan_limit.value == 3
    assert requirements.aircraft.layout is Layout.conventional
    assert requirements.propulsion.type is Propulsion.electric
    assert analysis.ready


def test_english_requirement_sentence():
    analysis = analyze(
        "A 25 kg electric flying wing UAV with 5 hours endurance at 25 km/h cruise."
    )
    requirements = analysis.requirements
    assert requirements.aircraft.mtow.value == 25
    assert requirements.mission.endurance.value == 5
    assert requirements.aircraft.layout is Layout.flying_wing
    assert requirements.propulsion.type is Propulsion.electric


def test_ambiguous_values_are_marked_inferred():
    analysis = analyze("固定翼无人机，25 kg，25 km/h，5 小时")
    assert "aircraft.mtow" in analysis.inferred
    assert "mission.cruise_speed" in analysis.inferred
    assert analysis.requirements.aircraft.layout is Layout.conventional
    assert analysis.notes


def test_missing_fields_become_blocking_questions():
    analysis = analyze("帮我设计一架无人机")
    assert not analysis.ready
    fields = {question.field for question in analysis.blocking_questions()}
    assert {"aircraft.mtow", "aircraft.layout", "mission.cruise_speed", "mission.endurance"} <= fields


# ----------------------------------------------------------------- concerns


def test_low_speed_long_endurance_flying_wing_is_flagged():
    analysis = analyze("25 kg，续航 5 小时，巡航 25 km/h，飞翼布局，电动")
    reasons = " ".join(concern.reason for concern in analysis.concerns)
    assert "巡航速度很低" in reasons
    assert "电池质量占比" in reasons
    assert "飞翼" in reasons
    assert any(concern.requires_user_decision for concern in analysis.concerns)


def test_unknown_propulsion_is_a_concern():
    analysis = analyze("10 kg，50 km/h，2 小时，常规布局")
    assert any(concern.field == "propulsion.type" for concern in analysis.concerns)


# ---------------------------------------------------------------------- api


@pytest.fixture()
def client(tmp_path):
    from app.api.main import create_app

    with TestClient(create_app(Settings(tmp_path).ensure())) as test_client:
        yield test_client


def test_analyze_endpoint_does_not_apply_by_default(client):
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    response = client.post(
        f"/api/projects/{project['id']}/requirements/analyze",
        json={"text": "10 kg，50 km/h，2 小时，常规布局，电动"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["applied"] is False
    assert body["ready"] is True
    assert client.get(f"/api/projects/{project['id']}").json()["requirements"] is None


def test_analyze_endpoint_applies_complete_requirements(client):
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    response = client.post(
        f"/api/projects/{project['id']}/requirements/analyze",
        json={"text": "10 kg，50 km/h，2 小时，常规布局，电动", "apply": True},
    )
    assert response.status_code == 200
    assert response.json()["applied"] is True
    stored = client.get(f"/api/projects/{project['id']}").json()["requirements"]
    assert stored["aircraft"]["mtow"]["value"] == 10
    assert stored["_source_text"].startswith("10 kg")


def test_analyze_endpoint_rejects_incomplete_requirements(client):
    project = client.post("/api/projects", json={"name": "UAV"}).json()
    response = client.post(
        f"/api/projects/{project['id']}/requirements/analyze",
        json={"text": "帮我设计一架无人机", "apply": True},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["blocking"]
