"""Read-only review regressions. Fixtures use temporary storage and synthetic browser replies.

Strict xfails recognize only the documented bad result, never fixture or handler errors.
After fixing a gap, remove its xfail and retain the desired-behavior assertion.
"""
from __future__ import annotations

from copy import deepcopy

import pytest

from app.agent3.isolated_jobs import sweep_record
from app.agent3.sweep_comparison import compare_sweeps
from app.domain.schemas import Task, TaskStatus, TaskType
from tests.test_agent3_design_tools import encoded, fixture, make_candidate, run, tools
from tests.test_agent3_engineering_tools import PROJECT, invoke, registry_for, scope
from tests.test_agent3_isolated_jobs import INPUTS, row, solver


class _KnownAuditGap(AssertionError):
    """The specific reviewed behavior occurred; other failures should fail normally."""


def _gap(reason):
    return pytest.mark.xfail(strict=True, raises=_KnownAuditGap, reason=reason)


@_gap("The comparator collapses distinct geometries with duplicate names.")
def test_compare_does_not_hide_change_to_first_same_named_part(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    a, b = make_candidate(registry), make_candidate(registry)

    def wing(geom_id, area):
        return {"id": geom_id, "type": "WING", "name": "Twin", "drivers": [{
            "id": f"{geom_id}-area", "name": "TotalArea", "group": "WingGeom", "groupName": "WingGeom",
            "container": geom_id, "active": True, "type": 0, "lower": 0, "upper": 10, "value": area,
        }]}

    def inspect(args):
        digest = args["snapshot_sha256"]
        assert digest in {a["snapshot_sha256"], b["snapshot_sha256"]}
        area = 3 if digest == a["snapshot_sha256"] else 5
        return {"snapshot_sha256": digest, "geometries": [wing("first", area), wing("second", 7)],
                "total": 2, "next_offset": None}

    browser.override["engineering_design_candidate_inspect"] = inspect
    result = run(registry, "candidate_compare", candidate_a=a["candidate_ref"], candidate_b=b["candidate_ref"],
                 parameter_names=["TotalArea"])
    if result.ok:
        geometry = result.data["geometry"]
        if geometry == []:
            raise _KnownAuditGap("The known 3→5 TotalArea change was reported as no changes.")
        assert any(change.get("parameters", {}).get("TotalArea", {}).get("delta") == 2
                   or change.get("status") == "ambiguous" for change in geometry)
    else:
        assert "AMBIGUOUS" in result.data["error"]["code"]


def _solver_reply(*, with_effective_config=True):
    cases = [{**row(alpha, -4), "cl": 0.1 * (i + 1), "ld": 10.0 * (i + 1)}
             for i, alpha in enumerate((-2, 1, 4))]
    reply = solver(cases)
    reply["solverBuild"] = "b" * 64
    if with_effective_config:
        reply["reference"].update(xcg=0, ycg=0, zcg=0)
        reply["sweepInputs"] = {"WakeNumIter": 15, "Vinf": 40, "Rho": 1.2}
    else:
        del reply["reference"], reply["sweepInputs"]
    return reply


@_gap("Missing effective settings and reference are incorrectly reported as verified.")
def test_analysis_does_not_verify_absent_effective_configuration(scope):
    state, browser = scope
    inputs = {**INPUTS, "solver_build": "b" * 64}
    try:
        record = sweep_record(_solver_reply(with_effective_config=False), inputs)
    except ValueError as error:
        assert any(word in str(error).lower() for word in ("reference", "settings", "configuration", "inputs"))
        return
    state.database.save_task(Task(id="missing-config", project_id=PROJECT, task_type=TaskType.isolated_vspaero,
                                 status=TaskStatus.succeeded, payload={"mode": "sweep", "inputs": inputs}))
    state.database.save_artifact(state.artifacts.create(
        artifact_id="missing-config-art", project_id=PROJECT, artifact_type="aero_result", json_payload=record,
        metadata={"mode": "sweep", "task_id": "missing-config"},
    ))
    result = invoke(registry_for((state, browser)), "analysis_get_run", run_id="missing-config")
    assert result.ok, result
    data = result.data
    assert data["inputs"]["actual_solver_inputs"] is None
    assert data["metrics"]["recorded_reference"] is None
    grade = data["quality"]["grade"]
    reference_is_verified = data["metrics"]["reference_is_verified_effective_config"]
    if grade == "verified" and reference_is_verified is True:
        raise _KnownAuditGap("The absent effective configuration and reference were marked verified.")
    assert grade != "verified" and reference_is_verified is not True


@_gap("The same-condition comparator ignores control deflection in the recorded solver setup.")
def test_sweep_compare_does_not_rank_different_control_settings():
    inputs = {**INPUTS, "solver_build": "b" * 64}
    left = sweep_record(_solver_reply(), inputs)
    right = deepcopy(left)
    for record, angle in ((left, 0), (right, 15)):
        record["solver"]["setup"] = f"NumberOfControlGroups = 1\nElevator\nElevator\n1\n{angle}\n"
    right["cases"][1].update(cd=0.005, ld=40)
    comparison, note = compare_sweeps(left, right, alpha=1, lift_coefficient=None)
    if comparison and comparison["ld_change_percent"] == 100:
        raise _KnownAuditGap("The comparator ranked different control deflections as a 100% gain.")
    assert comparison is None and any(term in note.lower() for term in ("control", "setup", "settings"))


@_gap("Component-edit receipts omit recorded final write drift.")
def test_component_edit_reports_scoped_sweep_drift(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    section = {"surface_index": 0, "section_index": 1}
    drift = [{"name": "Sweep", "requested": 10.0, "effective": 8.0}]
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"audit-candidate-with-later-drift"), "geometry_count": 1, "changed_after_write": drift,
        "readback": [{"kind": "set_parameter", "geometry_id": "g", "section_id": "station",
                      "resolved_section": section, "section_resolution": "explicit", "parameters": [
                          {"parameter_ref": "sweep", "name": "Sweep", "previous": 6, "requested": 10, "actual": 10},
                      ]}],
    }
    result = run(registry, "component_edit", candidate_ref=candidate["candidate_ref"], operations=[{
        "kind": "set_parameter", "target": {"geometry_id": "g"}, "section": section,
        "parameter": {"name": "Sweep", "group": "XSec"}, "value": 10,
    }])
    assert result.ok, result
    assert result.data["readback"][0]["parameters"][0]["actual"] == 10
    if "changed_after_write" not in result.data:
        raise _KnownAuditGap("Only the immediate 10° readback is exposed; final 8° drift is omitted.")
    assert result.data["changed_after_write"] == drift
