"""The model may add semantics, never numbers."""
from __future__ import annotations

from app.domain.schemas import Layout, Propulsion
from app.skills.requirements.analyze import analyze
from app.skills.requirements.llm_extract import parse_semantics


class FakeLLM:
    def __init__(self, payload):
        self.payload = payload
        self.config = type("Config", (), {"configured": True})()

    def json_object(self, messages, max_tokens=400):
        return self.payload


def test_semantics_fill_only_missing_fields():
    payload = {"layout": "flying_wing", "propulsion": "electric",
               "takeoff_mode": "hand_launch", "ambiguities": ["续航是否包含爬升"], "notes": ["手抛起飞"]}
    analysis = analyze("25 kg，5 小时，25 km/h", FakeLLM(payload))
    assert analysis.source == "rules+llm"
    assert analysis.requirements.aircraft.layout is Layout.flying_wing
    assert analysis.requirements.aircraft.takeoff_mode == "hand_launch"
    assert "模型补充语义" in " ".join(analysis.notes)
    assert "续航是否包含爬升" in analysis.ambiguities


def test_rules_win_when_they_already_know_the_field():
    payload = {"layout": "flying_wing", "propulsion": "combustion"}
    analysis = analyze("10 kg，50 km/h，2 小时，常规布局，电动", FakeLLM(payload))
    assert analysis.requirements.aircraft.layout is Layout.conventional
    assert analysis.requirements.propulsion.type is Propulsion.electric
    assert "aircraft.layout" not in analysis.inferred


def test_numbers_from_the_model_are_ignored():
    payload = {"layout": "canard", "mass": "12 kg", "notes": ["Should weigh 12 kg"]}
    semantics = parse_semantics(payload)
    assert semantics.layout is Layout.canard
    assert all("12" not in note for note in semantics.notes)


def test_unknown_enum_falls_back_to_null_but_keeps_notes():
    semantics = parse_semantics({"layout": "triplane", "notes": ["可能有前翼"]})
    assert semantics.layout is None
    assert semantics.notes == ["可能有前翼"]


def test_missing_model_answer_keeps_pure_rules():
    class Broken:
        config = type("Config", (), {"configured": True})()

        def json_object(self, messages, max_tokens=400):
            raise RuntimeError("offline")

    analysis = analyze("10 kg，50 km/h，2 小时，常规布局，电动", Broken())
    assert analysis.source == "rules"


def test_no_llm_is_the_default():
    analysis = analyze("10 kg，50 km/h，2 小时，常规布局，电动")
    assert analysis.source == "rules"
    assert analysis.ready is True
