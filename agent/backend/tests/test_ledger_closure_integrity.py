from __future__ import annotations

from copy import deepcopy

from app.agent3.ledger.closure_checklist import build_closure_checklist
from app.agent3.ledger.closure_provenance import (
    mission_closure_input_fingerprint,
    mission_profile_computation_inputs,
)
from app.agent3.ledger.service import LedgerService
from app.agent3.review_report import render_markdown_report
from app.engineering.domain.mission import MissionSpec

_BASELINE = {"snapshot_ref": "candidate-current", "snapshot_sha256": "snapshot-current", "length_unit": "m"}
_MISSION = MissionSpec.model_validate({
    "name": "Training",
    "segments": [{"name": "cruise", "altitude_m": 300.0, "speed_m_s": 30.0, "duration_s": 1800.0}],
    "assumption_source": "user-provided mission",
}).model_dump(mode="json")
_LOAD_CASES = [{"name": "two occupants", "items": [{"mass_kg": 170.0, "position_m": [0.2, 0.0, 0.0]}]}]
_BUILDUP = {
    "snapshot_sha256": "snapshot-current",
    "length_unit": "m",
    "mass": {"mass_kg": 800.0, "cg": [0.1, 0.0, 0.0], "length_unit": "m"},
    "drag": {"parasite": 0.03, "induced": 0.02, "wave": 0.0, "total": 0.05},
    "lift": 0.6,
    "reference": {"sref": 12.0, "bref": 10.0, "cref": 1.2},
    "condition": {"mach": 0.1, "vinf": 30.0, "rho": 1.225},
}
_CL_MAX = 1.4


class MemoryLedgerRepo:
    def __init__(self, ledger):
        self.ledger = deepcopy(ledger)

    def read(self, _project_id):
        return deepcopy(self.ledger)

    def change(self, _project_id, edit, *, expected_version=None):
        if expected_version is not None and expected_version != self.ledger["version"]:
            raise ValueError("version conflict")
        updated = deepcopy(self.ledger)
        edit(updated)
        if updated != self.ledger:
            updated["version"] += 1
            self.ledger = updated
        return deepcopy(self.ledger)


def _valid_closure() -> dict:
    return {
        "status": "pass",
        "snapshot_sha256": _BASELINE["snapshot_sha256"],
        "cl_max_used": _CL_MAX,
        "input_fingerprint_sha256": mission_closure_input_fingerprint(
            baseline=_BASELINE,
            mission=_MISSION,
            load_cases=_LOAD_CASES,
            buildup=_BUILDUP,
            cl_max=_CL_MAX,
        ),
        "segments": [{"segment": "cruise", "energy_wh": 1200}],
        "assumption_source": _MISSION["assumption_source"],
        "fidelity": {"method": "mission closure"},
    }


def _mission_state(
    closure: dict,
    *,
    mission: dict | None = None,
    load_cases: list[dict] | None = None,
    buildup: dict | None = None,
) -> str:
    ledger = {
        "baseline": _BASELINE,
        "buildup": buildup if buildup is not None else _BUILDUP,
        "mission": mission if mission is not None else _MISSION,
        "load_cases": load_cases if load_cases is not None else _LOAD_CASES,
        "mission_closure": closure,
    }
    items = build_closure_checklist(ledger, {"applicable": True, "reasons": []})
    return next(item["status"] for item in items if item["domain"] == "mission")


def test_empty_mission_closure_is_not_reported_verified():
    assert _mission_state({}) == "unverified"


def test_mission_pass_requires_current_snapshot_inputs_and_method_evidence():
    assert _mission_state({"status": "pass", "snapshot_sha256": _BASELINE["snapshot_sha256"]}) == "unverified"
    assert _mission_state(_valid_closure()) == "verified"

    missing_method = _valid_closure()
    missing_method["fidelity"] = {}
    assert _mission_state(missing_method) == "unverified"

    unproven_failure = {**_valid_closure(), "status": "fail", "segments": []}
    assert _mission_state(unproven_failure) == "unverified"


def test_mission_result_from_another_snapshot_is_stale():
    closure = _valid_closure()
    closure["snapshot_sha256"] = "snapshot-previous"
    assert _mission_state(closure) == "stale"


def test_mission_result_is_stale_when_mission_loading_or_condition_changes():
    closure = _valid_closure()
    mission = deepcopy(_MISSION)
    mission["segments"][0]["duration_s"] = 2700.0
    assert _mission_state(closure, mission=mission) == "stale"

    load_cases = deepcopy(_LOAD_CASES)
    load_cases[0]["items"][0]["mass_kg"] = 190.0
    assert _mission_state(closure, load_cases=load_cases) == "stale"

    buildup = deepcopy(_BUILDUP)
    buildup["condition"]["vinf"] = 32.0
    assert _mission_state(closure, buildup=buildup) == "stale"

    failed_closure = {**closure, "status": "fail", "reason": "Insufficient mission energy"}
    assert _mission_state(failed_closure, buildup=buildup) == "stale"


def test_descriptive_mission_edits_do_not_change_computation_fingerprint():
    descriptive_edit = {**_MISSION, "name": "Updated display name", "assumption_source": "updated source note"}
    before = mission_closure_input_fingerprint(
        baseline=_BASELINE, mission=_MISSION, load_cases=_LOAD_CASES, buildup=_BUILDUP, cl_max=_CL_MAX,
    )
    after = mission_closure_input_fingerprint(
        baseline=_BASELINE, mission=descriptive_edit, load_cases=_LOAD_CASES, buildup=_BUILDUP, cl_max=_CL_MAX,
    )
    assert before == after
    assert _mission_state(_valid_closure(), mission=descriptive_edit) == "verified"
    assert mission_profile_computation_inputs({"aircraft_class": "ga", "notes": "old"}) == (
        mission_profile_computation_inputs({"aircraft_class": "ga", "notes": "new"})
    )


def test_ledger_update_preserves_closure_for_description_only_edits():
    repo = MemoryLedgerRepo({
        "version": 0,
        "baseline": _BASELINE,
        "buildup": _BUILDUP,
        "mission": _MISSION,
        "load_cases": _LOAD_CASES,
        "mission_closure": _valid_closure(),
        "design_tree": [{"candidate_ref": "candidate-current", "metrics": {}}],
    })
    result = LedgerService(repo, state=None).update("project", {
        "version": 0,
        "mission": {**_MISSION, "name": "Updated display name", "assumption_source": "updated source note"},
    })

    assert result["changed_domains"] == []
    assert result["mission_closure"]["status"] == "pass"
    assert result["mission_closure"]["assumption_source"] == "updated source note"
    assert result["design_tree"][0]["metrics"]["mission_status"] == "pass"


def test_ledger_update_invalidates_closure_for_computation_or_loading_edits():
    base_ledger = {
        "version": 0,
        "baseline": _BASELINE,
        "buildup": _BUILDUP,
        "mission": _MISSION,
        "load_cases": _LOAD_CASES,
        "mission_closure": _valid_closure(),
        "design_tree": [{"candidate_ref": "candidate-current", "metrics": {}}],
    }
    changed_mission = {
        **_MISSION,
        "segments": [dict(_MISSION["segments"][0], duration_s=2700.0)],
    }
    mission_result = LedgerService(MemoryLedgerRepo(base_ledger), state=None).update("project", {
        "version": 0,
        "mission": changed_mission,
    })
    assert mission_result["changed_domains"] == ["mission"]
    assert next(
        item for item in mission_result["closure_checklist"] if item["domain"] == "mission"
    )["status"] == "stale"
    assert mission_result["design_tree"][0]["metrics"]["mission_status"] == "stale"

    changed_load_cases = deepcopy(_LOAD_CASES)
    changed_load_cases[0]["items"][0]["mass_kg"] = 190.0
    load_result = LedgerService(MemoryLedgerRepo(base_ledger), state=None).update("project", {
        "version": 0,
        "load_cases": changed_load_cases,
    })
    assert load_result["changed_domains"] == ["loading"]
    assert next(
        item for item in load_result["closure_checklist"] if item["domain"] == "mission"
    )["status"] == "stale"
    assert load_result["design_tree"][0]["metrics"]["mission_status"] == "stale"


def test_report_does_not_call_an_unblocked_gate_ready():
    report = render_markdown_report(
        "Test", "project-test", {
            "recommendation_blocked": False,
            "closure_checklist": [{"domain": "mission", "status": "unverified", "reason": "No mission evidence"}],
        }, [],
    )
    assert "NO HARD-SPEC BLOCKS" in report
    assert "READY" not in report
    assert "No mission evidence" in report

_SPEC = {
    "id": "hangar_width",
    "name": "Maximum flight attitude width",
    "source_text": "净宽 17 米，两边各留至少半米",
    "source_ref": "r1",
    "source_revision": 1,
    "source_tag": "user_input",
    "quantity": "span",
    "unit": "m",
    "lower": None,
    "upper": 16.0,
    "tolerance": 0.0,
    "hard": True,
    "verification_method": "Read the full model width in flight attitude",
    "required_evidence": ["same-candidate model measurement"],
    "prohibited": ["Do not substitute nominal wing span"],
    "condition": {},
    "geometry_id": "main_wing",
}


def _spec_checklist(spec: dict, evidence: dict | None, ledger_inputs: dict | None = None) -> dict:
    ledger = {
        **(ledger_inputs or {}),
        "baseline": _BASELINE,
        "specs": {spec["id"]: spec},
        "evidence": {spec["id"]: evidence} if evidence is not None else {},
    }
    return next(
        item for item in build_closure_checklist(ledger, {"applicable": True, "reasons": []})
        if item["domain"] == "specs"
    )


def _bound_spec_result(spec: dict, value: float = 16.0) -> dict:
    from app.agent3.ledger.closure_provenance import bind_spec_evidence_provenance
    from app.agent3.ledger.dependencies import evaluate

    row = evaluate(
        spec,
        value,
        "m",
        spec_id=spec["id"],
        snapshot_sha256=_BASELINE["snapshot_sha256"],
        method="openvsp-native-parameter-readback",
        source="native:candidate-current:TotalSpan",
        sources={"comp_mass": "artifact-current"},
    )
    return bind_spec_evidence_provenance(row, spec, {"baseline": _BASELINE})


def test_spec_pass_without_current_hash_requirement_source_or_method_is_not_verified():
    incomplete = {
        "status": "pass",
        "snapshot_sha256": _BASELINE["snapshot_sha256"],
        "value": 15.9,
        "unit": "m",
    }
    assert _spec_checklist(_SPEC, incomplete)["status"] == "unverified"

    no_source = _bound_spec_result(_SPEC)
    no_source.pop("source")
    no_source.pop("sources")
    assert _spec_checklist(_SPEC, no_source)["status"] == "unverified"

    no_method = _bound_spec_result(_SPEC)
    no_method.pop("method")
    assert _spec_checklist(_SPEC, no_method)["status"] == "unverified"


def test_spec_evidence_rejects_wrong_snapshot_and_requirement_revision():
    wrong_snapshot = _bound_spec_result(_SPEC)
    wrong_snapshot["snapshot_sha256"] = "snapshot-previous"
    assert _spec_checklist(_SPEC, wrong_snapshot)["status"] == "stale"

    previous_spec = _bound_spec_result(_SPEC)
    changed_spec = {**_SPEC, "source_text": "更正：按飞行姿态测量，最大宽度不得超过 16 米"}
    assert _spec_checklist(changed_spec, previous_spec)["status"] == "stale"


def test_spec_checklist_exposes_traceable_verified_measurement():
    row = _bound_spec_result(_SPEC)
    checklist = _spec_checklist(_SPEC, row)
    assert checklist["status"] == "verified"
    item, = checklist["items"]
    assert item["source_text"] == _SPEC["source_text"]
    assert item["value"] == 16.0
    assert item["method"] == "openvsp-native-parameter-readback"
    assert item["source"] == "native:candidate-current:TotalSpan"


def test_spec_evaluator_records_requirement_and_analysis_source_provenance():
    from app.agent3.ledger.spec_evaluator import evaluate_spec

    row = evaluate_spec(
        state=None,
        runtime=None,
        project_id=None,
        ledger={"baseline": _BASELINE, "buildup": _BUILDUP},
        spec=_SPEC,
        evidence_ref=None,
    )
    assert row["snapshot_sha256"] == _BASELINE["snapshot_sha256"]
    assert row["requirement_provenance"]["source_text"] == _SPEC["source_text"]
    assert row["method"] == "native-buildup-reference"
    assert row["source"] == "buildup:bref"
    assert row["requirement_fingerprint_sha256"]


def test_spec_bound_uses_unrounded_measurement_at_the_limit():
    from app.agent3.ledger.dependencies import evaluate

    at_limit = evaluate(_SPEC, 16.000, "m")
    over_limit = evaluate(_SPEC, 16.004, "m")
    assert at_limit["status"] == "pass"
    assert over_limit["status"] == "fail"
    assert over_limit["value"] == 16.004


def test_each_supported_spec_metric_carries_snapshot_requirement_method_and_source():
    from app.agent3.ledger.spec_evaluator import evaluate_spec

    buildup = {
        **_BUILDUP,
        "status": "verified",
        "sources": {"comp_mass": "mass-artifact", "parasite_drag": "parasite-artifact", "vspaero_sweep": "sweep-artifact"},
    }
    ledger = {
        "baseline": _BASELINE,
        "buildup": buildup,
        "weight_balance": {
            "snapshot_sha256": _BASELINE["snapshot_sha256"],
            "status": "pass",
            "cases": [{"mass_kg": 800.0, "cg_m": [0.1, 0.0, 0.0]}],
            "min_static_margin": 0.08,
            "condition": buildup["condition"],
        },
        "load_cases": _LOAD_CASES,
        "mission_closure": {
            "status": "pass",
            "energy_wh": 1200.0,
            "fuel_required_kg": 12.0,
            "range_km": 140.0,
        },
    }
    specs = [
        ("span", "m", None, 12.0),
        ("area", "m²", None, 15.0),
        ("drag", "1", None, 0.1),
        ("l_d", "1", 10.0, None),
        ("mass", "kg", None, 1000.0),
        ("xcg", "m", 0.0, 1.0),
        ("ycg", "m", -1.0, 1.0),
        ("zcg", "m", -1.0, 1.0),
        ("static_margin", "1", 0.0, 0.3),
        ("mission_energy", "Wh", None, 2000.0),
        ("mission_fuel", "kg", None, 20.0),
        ("range", "km", 100.0, None),
    ]
    for quantity, unit, lower, upper in specs:
        spec = {
            **_SPEC,
            "id": f"metric_{quantity}",
            "name": f"{quantity} check",
            "quantity": quantity,
            "unit": unit,
            "lower": lower,
            "upper": upper,
            "condition": {},
        }
        result = evaluate_spec(None, None, None, ledger, spec, None)
        assert result["snapshot_sha256"] == _BASELINE["snapshot_sha256"]
        assert result["requirement_fingerprint_sha256"]
        assert result["input_fingerprint_sha256"]
        assert result["requirement_provenance"]["source_text"] == _SPEC["source_text"]
        assert result["method"]
        assert result["source"] or result["sources"]


def test_spec_evidence_expires_when_its_condition_or_loading_inputs_change():
    from app.agent3.ledger.spec_evaluator import evaluate_spec

    drag_spec = {
        **_SPEC,
        "id": "drag_at_condition",
        "quantity": "drag",
        "unit": "1",
        "upper": 0.1,
        "geometry_id": None,
    }
    drag_ledger = {
        "baseline": _BASELINE,
        "buildup": {
            **_BUILDUP,
            "status": "verified",
            "sources": {"parasite_drag": "parasite-artifact", "vspaero_sweep": "sweep-artifact"},
        },
    }
    drag_result = evaluate_spec(None, None, None, drag_ledger, drag_spec, None)
    assert _spec_checklist(drag_spec, drag_result, drag_ledger)["status"] == "verified"
    changed_condition = deepcopy(drag_ledger)
    changed_condition["buildup"]["condition"]["vinf"] += 1.0
    assert _spec_checklist(drag_spec, drag_result, changed_condition)["status"] == "stale"

    mass_spec = {
        **_SPEC,
        "id": "loaded_mass",
        "quantity": "mass",
        "unit": "kg",
        "lower": None,
        "upper": 1000.0,
        "geometry_id": None,
    }
    mass_ledger = {
        "baseline": _BASELINE,
        "buildup": {**_BUILDUP, "sources": {"comp_mass": "mass-artifact"}},
        "load_cases": deepcopy(_LOAD_CASES),
        "weight_balance": {
            "snapshot_sha256": _BASELINE["snapshot_sha256"],
            "status": "pass",
            "cases": [{"mass_kg": 800.0, "cg_m": [0.1, 0.0, 0.0]}],
        },
    }
    mass_result = evaluate_spec(None, None, None, mass_ledger, mass_spec, None)
    assert _spec_checklist(mass_spec, mass_result, mass_ledger)["status"] == "verified"
    changed_loading = deepcopy(mass_ledger)
    changed_loading["load_cases"][0]["items"][0]["mass_kg"] += 20.0
    assert _spec_checklist(mass_spec, mass_result, changed_loading)["status"] == "stale"


def test_review_report_uses_provenance_check_instead_of_raw_pass_flag():
    from app.agent3.ledger.closure_checklist import build_ledger_report

    ledger = build_ledger_report({
        "baseline": _BASELINE,
        "specs": {_SPEC["id"]: _SPEC},
        "evidence": {
            _SPEC["id"]: {
                "status": "pass",
                "snapshot_sha256": _BASELINE["snapshot_sha256"],
                "value": 15.9,
                "unit": "m",
                "method": "openvsp-native-parameter-readback",
                "source": "native:candidate-current:TotalSpan",
            },
        },
    })
    report = render_markdown_report("Test", "project-test", ledger, [])
    assert "净宽 17 米，两边各留至少半米" in report
    assert "`unverified`" in report
    assert "method not recorded" not in report
    assert ledger["closure_checklist"][0]["status"] == "unverified"


def test_requirement_provenance_fields_are_additive_to_existing_spec_contract():
    from app.agent3.ledger.contracts import DesignSpec, HttpDesignSpec

    legacy = DesignSpec.model_validate({
        "id": "span_limit",
        "name": "Maximum span",
        "quantity": "span",
        "unit": "m",
        "upper": 16.0,
    })
    assert legacy.source_text is None
    assert legacy.required_evidence == []

    sourced = HttpDesignSpec.model_validate({
        **legacy.model_dump(mode="json"),
        "source_text": "净宽 17 米，两边各留至少半米",
        "source_ref": "r1",
        "source_revision": 2,
        "verification_method": "Measure the full candidate in flight attitude",
        "required_evidence": ["same-candidate native geometry readback"],
        "prohibited": ["Do not substitute nominal wing span"],
        "source_tag": "user_input",
    })
    assert sourced.source_text == "净宽 17 米，两边各留至少半米"
    assert sourced.source_ref == "r1"
    assert sourced.source_revision == 2
    assert sourced.source_tag == "user_input"
