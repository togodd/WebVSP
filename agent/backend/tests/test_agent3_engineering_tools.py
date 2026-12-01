"""Project and model binding, truthful legacy readback, and explicit reports."""
from __future__ import annotations

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.agent3.engineering_tools import BrowserIdentity, _bind_model, register_engineering_tools
from app.agent3.models import ToolCall
from app.agent3.tools import Registry, ToolError
from app.artifacts.store import ArtifactStore
from app.compute.host import HostError
from app.domain.schemas import Project, Task, TaskEvent, TaskStatus, TaskType
from app.store.sqlite_store import Database


PROJECT, OTHER = "project", "other"
IDENTITY = {"sessionId": "browser-engine", "modelEpoch": "17"}
CONTEXT = {"sessionId": "browser-engine", "engineRevision": 21, "engineVersion": "3.55.0"}
WING = {"id": "wing", "name": "Twin", "type": "WING", "parentId": None, "childIds": ["child"], "shown": True}
CHILD = {"id": "child", "name": "Twin", "type": "WING", "parentId": "wing", "childIds": [], "shown": False}
PARM = {"id": "span", "value": 6.0, "type": 0, "name": "TotalSpan", "group": "WingGeom",
        "container": "nested-owner", "lowerLimit": 0.1, "upperLimit": 100.0, "active": True}


class Browser:
    def __init__(self):
        self.calls = []
        self.model = {"identity": deepcopy(IDENTITY), "context": deepcopy(CONTEXT), "fileName": "demo.vsp3",
                      "geometries": deepcopy([WING, CHILD]), "selectedGeometryIds": ["child"]}
        self.geometry = {"identity": deepcopy(IDENTITY), "context": deepcopy(CONTEXT), "geometry": deepcopy(WING),
                         "parameters": [deepcopy(PARM)], "sections": [{"id": "surf", "xsecs": [{"id": "xsec", "shape": 1}]}],
                         "dimensions": [{"name": "TotalSpan", "parameter_ref": "span", "value": 6.0}]}

    def __call__(self, api, args):
        self.calls.append((api, args))
        if api == "engineering_model_inspect":
            return deepcopy(self.model)
        if api == "engineering_geometry_inspect_v1":
            return {"ok": False, "code": "UNSUPPORTED_BRIDGE"}
        assert api == "engineering_geometry_inspect"
        return deepcopy(self.geometry)


class Runner:
    def __init__(self, database):
        self.database = database
        self.cancelled = []

    def cancel(self, run_id):
        self.cancelled.append(run_id)
        task = self.database.get_task(run_id)
        task.cancellation_requested = True
        return self.database.save_task(task)

    def submit(self, **kwargs):
        pytest.fail("legacy submit must not be called")


@pytest.fixture
def scope(tmp_path):
    db = Database(tmp_path / "test.db")
    db.init()
    for project_id in (PROJECT, OTHER):
        db.save_project(Project(id=project_id, name=project_id))
    state = SimpleNamespace(database=db, runner=Runner(db), artifacts=ArtifactStore(tmp_path / "artifacts"))
    return state, Browser()


def registry_for(scope, project=PROJECT, browser_call=None):
    state, browser = scope
    registry = Registry()
    register_engineering_tools(registry, SimpleNamespace(state=state), project, browser_call or browser)
    return registry


def invoke(registry, tool, **args):
    return registry.execute(ToolCall(name=tool, arguments=args), "thread")


def check_error(result, code):
    assert not result.ok
    assert result.data["error"]["code"] == code
    assert result.error.startswith(code + ":")


def make_task(state, run_id, *, project=PROJECT, status=TaskStatus.succeeded, mode="sweep", kind=TaskType.vspaero):
    return state.database.save_task(Task(id=run_id, project_id=project, status=status, task_type=kind,
                                         payload={"mode": mode, "alpha_start": -2, "alpha_end": 10, "alpha_npts": 7}))


def make_sweep(state, artifact_id, run_id, cases, *, project=PROJECT, stored_mode="sweep"):
    return state.database.save_artifact(state.artifacts.create(
        artifact_id=artifact_id, project_id=project, artifact_type="aero_result",
        metadata={"mode": "sweep", "task_id": run_id},
        json_payload={"mode": stored_mode, "cases": cases, "reference": {"sref": 2.0}},
    ))


def test_pitch_lookup_requires_current_snapshot_and_complete_moment_data(scope):
    from app.agent3.isolated_jobs import PROVENANCE

    state, browser = scope

    def call(api, args):
        if api == "engineering_analysis_snapshot":
            assert args["identity"] == IDENTITY
            return {"snapshot_sha256": "a" * 64, "solver_build": "c" * 64}
        return browser(api, args)

    registry = registry_for(scope, browser_call=call)
    model_ref = invoke(registry, "model_inspect").data["model_ref"]
    samples = [{"alpha": alpha, "cmy": -.02 * alpha, "mach": .1, "beta": 0,
                "reynolds": 1e6, "converged": True} for alpha in (-4, 0, 4)]
    for run_id, digest, build, cases in (("old", "a", "c", []), ("different", "b", "c", samples),
                                         ("other-build", "a", "d", samples), ("matched", "a", "c", samples)):
        inputs = {"snapshot_sha256": digest * 64, "solver_build": build * 64}
        state.database.save_task(Task(id=run_id, project_id=PROJECT, status=TaskStatus.succeeded,
                                     task_type=TaskType.isolated_vspaero, payload={"mode": "sweep", "inputs": inputs}))
        state.database.save_artifact(state.artifacts.create(
            artifact_id=run_id, project_id=PROJECT, artifact_type="aero_result",
            metadata={"mode": "sweep", "task_id": run_id},
            json_payload={"mode": "sweep", "inputs": inputs, "provenance": PROVENANCE, "cases": cases,
                          "reference": {"sref": 2, "cref": 1, "xcg": 0, "ycg": 0, "zcg": 0}},
        ))
    result = invoke(registry, "analysis_list", model_ref=model_ref, required_metric="pitch_slope")
    assert [row["run_id"] for row in result.data["runs"]] == ["matched"]
    assert result.data["runs"][0]["effective_config_verified"] is False
    assert result.data["runs"][0]["quality"] in {"unverified", "insufficient", None}
    fit = invoke(registry, "analysis_get_run", run_id="matched", include=["metrics"])
    assert fit.data["metrics"]["pitch_slope"]["slope_per_deg"] == pytest.approx(-.02)


def test_model_filters_preserve_hierarchy_duplicate_names_and_selection(scope):
    registry = registry_for(scope)
    both = invoke(registry, "model_inspect", geometry_filter={"name": "twin"}, limit=2)
    assert both.ok
    assert both.data["selected_geometry_ids"] == ["child"]
    assert both.data["matching_count"] == 2
    assert both.data["geometries"][0]["child_ids"] == ["child"]
    assert both.data["geometries"][1]["parent_id"] == "wing"
    selected = invoke(registry, "model_inspect", geometry_filter={"selected_only": True})
    assert [geom["id"] for geom in selected.data["geometries"]] == ["child"]
    assert selected.data["model_ref"] == both.data["model_ref"]
    assert invoke(registry_for(scope, OTHER), "model_inspect").data["model_ref"] != both.data["model_ref"]


@pytest.mark.parametrize("selector", [{}, {"section": {"surface_index": 0, "section_index": 0}}, {"section_id": "xsec"}])
def test_geometry_fast_path_is_one_rpc_and_does_not_treat_result_cap_as_a_miss(scope, selector):
    browser = scope[1]
    receipt = {**browser.geometry, "section_id": "xsec" if selector else None, "dimensions": None,
               "unmatched_parameters": ["unknown"], "missing": ["parameter_results_truncated"]}
    calls = []

    def call(api, args):
        calls.append((api, args))
        assert api == "engineering_geometry_inspect_v1"
        return receipt

    registry = registry_for(scope, browser_call=call)
    ref = _bind_model(PROJECT, BrowserIdentity.model_validate(IDENTITY))
    arguments = {"model_ref": ref, "geometry_id": "wing", "include": ["sections", "parameters"],
                 "parameter_names": ["TotalSpan", "Sweep", "Unknown"], **selector}
    result = invoke(registry, "geometry_inspect", **arguments)
    assert result.ok, result
    assert calls == [("engineering_geometry_inspect_v1", arguments)]
    assert result.data["section_id"] == receipt["section_id"]
    assert result.data["unmatched_parameters"] == ["Unknown"]
    assert result.data["parameters"][0]["value"] == 6.0


@pytest.mark.parametrize("mode,code", [("epoch", "STALE_MODEL"), ("duplicate", "INVALID_HOST_RESPONSE"),
                                        ("wrong_station", "INVALID_HOST_RESPONSE"), ("native_error", "ENGINE_ERROR")])
def test_geometry_fast_path_fails_closed_without_legacy_retry(scope, mode, code):
    read = {**deepcopy(scope[1].geometry), "section_id": "xsec", "dimensions": None}
    if mode == "epoch":
        read["identity"]["modelEpoch"] = "18"
    elif mode == "duplicate":
        read["parameters"] *= 2
    elif mode == "wrong_station":
        read["section_id"] = "foreign-station"
    else:
        read = {"ok": False, "code": "ENGINE_ERROR"}

    def call(api, args):
        assert api == "engineering_geometry_inspect_v1"
        return read

    registry = registry_for(scope, browser_call=call)
    ref = _bind_model(PROJECT, BrowserIdentity.model_validate(IDENTITY))
    check_error(invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing",
                       include=["parameters", "sections"], section={"surface_index": 0, "section_index": 0}), code)


def test_geometry_scopes_rpc_does_not_infer_units_or_driver_constraints(scope):
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    data = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", section_id="xsec",
                  parameter_names=["TotalSpan"], include=["sections", "dimensions", "parameters", "constraints"]).data
    assert scope[1].calls[-1] == ("engineering_geometry_inspect", {
        "identity": IDENTITY, "geometry_id": "wing", "section_id": "xsec", "parameter_names": ["TotalSpan"],
        "include": ["sections", "dimensions", "parameters", "constraints"],
    })
    assert data["parameters"][0]["parameter_ref"] == "span"
    assert data["parameters"][0]["container"] == "nested-owner"
    assert data["dimensions"][0]["value"] == 6.0
    assert data["unit"] is None and "unknown" in data["unit_source"]
    assert data["constraints"] is None and "not driver constraints" in data["missing"][-1]


def test_geometry_inspect_defaults_to_the_current_live_model(scope):
    registry = registry_for(scope)
    result = invoke(registry, "geometry_inspect", geometry_id="wing", include=["dimensions"])
    assert result.ok, result
    assert result.data["model_ref"] == _bind_model(
        PROJECT, BrowserIdentity.model_validate(IDENTITY)
    )


def test_wing_topology_distinguishes_surface_and_outer_panel_ids(scope):
    browser = scope[1]
    browser.geometry["sections"] = [{"id": "surface", "xsecs": ["root", "inner", {"id": "outer", "index": 2}]},
                                    {"id": "empty", "xsecs": []},
                                    {"id": "long", "xsecs": [f"station-{i}" for i in range(65)]}]
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", include=["sections"])
    assert result.ok
    surface, empty, truncated = result.data["sections"]
    assert surface["xsecs"][:2] == ["root", "inner"]
    assert surface["xsecs"][2]["id"] == "outer"
    assert (surface["surface_index"], surface["root_station_index"], surface["outer_section_index"]) == (0, 0, 2)
    assert surface["id"] == "surface" and surface["outer_section_id"] == "outer"
    assert "outer_section_id" not in empty and "outer_section_id" not in truncated
    assert len(truncated["xsecs"]) == 64 and truncated["section_count"] == 65
    semantics = result.data["section_semantics"]
    assert semantics["root_station_index"] == 0 and semantics["physical_panel_count"] == 2
    assert semantics["panels"] == [
        {"panel_index": 1, "root_section_index": 0, "tip_section_index": 1,
         "root_station_id": "root", "tip_station_id": "inner"},
        {"panel_index": 2, "root_section_index": 1, "tip_section_index": 2,
         "root_station_id": "inner", "tip_station_id": "outer"},
    ]


def test_geometry_requested_names_report_only_what_was_not_found(scope):
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    data = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", include=["parameters"],
                  parameter_names=["TotalSpan", "NoSuchParameter"]).data
    assert data["requested_parameters"] == ["TotalSpan", "NoSuchParameter"]
    assert data["unmatched_parameters"] == ["NoSuchParameter"]


def test_geometry_timeout_is_actionable_and_retryable(scope):
    browser = scope[1]

    def timed_out(api, args):
        if api == "engineering_geometry_inspect":
            raise ToolError("browser read timed out", code="HOST_TIMEOUT")
        return browser(api, args)

    registry = registry_for(scope, browser_call=timed_out)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", include=["parameters"],
                    parameter_names=["TotalSpan"])
    check_error(result, "HOST_TIMEOUT")
    assert result.data["error"]["retryable"] is True
    assert "retry once" in result.data["error"]["next_action"]
    assert result.data["error"]["code"] != "ENGINE_ERROR"


@pytest.mark.parametrize("selector", [
    {"section": {"surface_index": 0, "section_index": 2}},
    {"section_id": '{"surface_index": 0, "section_index": 2}'},
])
def test_geometry_resolves_explicit_coordinates_to_the_guarded_station(scope, selector):
    browser = scope[1]
    browser.geometry["sections"] = [{"id": "surface", "xsecs": ["root", "inner", {"id": "outer", "index": 2}]}]
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", include=["parameters"], **selector)
    assert result.ok and result.data["section_id"] == "outer"
    assert result.data["section"] == {"surface_index": 0, "section_index": 2}
    assert browser.calls[-2][1] == {"identity": IDENTITY, "geometry_id": "wing", "include": ["sections"]}
    assert browser.calls[-1][1] == {"identity": IDENTITY, "geometry_id": "wing", "include": ["parameters"], "section_id": "outer"}


def test_geometry_coordinate_selection_fails_closed_on_revision_change_or_invalid_input(scope):
    browser = scope[1]

    def call(api, args):
        reply = browser(api, args)
        if args.get("section_id"):
            reply["context"]["engineRevision"] += 1
        return reply

    registry = registry_for(scope, browser_call=call)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    args = {"model_ref": ref, "geometry_id": "wing", "include": ["parameters"]}
    check_error(invoke(registry, "geometry_inspect", **args, section={"surface_index": 0, "section_index": 0}), "STALE_MODEL")
    check_error(invoke(registry, "geometry_inspect", **args, section={"surface_index": 0, "section_index": 4}), "CROSS_SECTION_NOT_FOUND")
    assert browser.calls[-1][1]["include"] == ["sections"]  # no parameter read for the invalid address
    refused = invoke(registry, "geometry_inspect", **args, section_id="xsec", section={"surface_index": 0, "section_index": 0})
    assert not refused.ok and "not both" in refused.error


def test_geometry_reports_known_panel_angle_units_but_not_length_units(scope):
    browser = scope[1]
    browser.geometry["parameters"] = [dict(PARM, id=name, name=name, group=group, value=value)
        for name, group, value in (("Sweep", "XSec", 15.0), ("Sweep_Location", "XSec", 0.0),
                                   ("Sec_Sweep", "XSec", 9.9), ("Sec_Sweep_Location", "XSec", 1.0),
                                   ("Span", "XSec", 5.0))]
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", section_id="xsec",
                    include=["parameters"])
    assert result.ok and result.data["unit"] is None
    fields = {row["name"]: row for row in result.data["parameters"]}
    for name in ("Sweep", "Sec_Sweep"):
        assert fields[name]["unit"] == "deg"
        assert fields[name]["chord_reference_parameter"] == name + "_Location"
        assert fields[name + "_Location"]["unit"] == "chord_fraction"
    assert "unit" not in fields["Span"]


def test_geometry_accepts_a_parameter_query_for_discovery(scope):
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", include=["parameters"],
                    parameter_query="Sweep")
    assert result.ok, result
    assert result.data["parameter_query"] == "Sweep"
    assert result.data["parameters"][0]["name"] == "TotalSpan"  # fixture returns its catalogue


def test_geometry_reports_duplicate_parameter_names_without_hiding_matches(scope):
    scope[1].geometry["parameters"] = [
        {"id": "s0", "value": 0.0, "type": 0, "name": "Sweep", "group": "XSec_0",
         "container": "root", "lowerLimit": -89, "upperLimit": 89, "active": True},
        {"id": "s1", "value": 5.0, "type": 0, "name": "Sweep", "group": "XSec_1",
         "container": "inner", "lowerLimit": -89, "upperLimit": 89, "active": True},
        {"id": "s2", "value": 15.0, "type": 0, "name": "Sweep", "group": "XSec_2",
         "container": "outer", "lowerLimit": -89, "upperLimit": 89, "active": True},
    ]
    scope[1].geometry["ambiguous_parameter_names"] = ["Sweep"]
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", include=["parameters"],
                    parameter_names=["Sweep"])
    assert result.ok, result
    assert result.data["ambiguous_parameter_names"] == ["Sweep"]
    assert [item["parameter_ref"] for item in result.data["parameters"]] == ["s0", "s1", "s2"]


def test_geometry_wrong_surface_selector_returns_actionable_nonretryable_error(scope):
    browser = scope[1]

    def call(api, args):
        if api == "engineering_geometry_inspect":
            assert args["section_id"] == "surface"
            return {"ok": False, "code": "CROSS_SECTION_NOT_FOUND"}
        return browser(api, args)

    registry = registry_for(scope, browser_call=call)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "geometry_inspect", model_ref=ref, geometry_id="wing", include=["parameters"], section_id="surface")
    check_error(result, "CROSS_SECTION_NOT_FOUND")
    assert result.data["error"]["retryable"] is False
    assert "not the surface id" in result.data["error"]["next_action"]


def test_replaced_and_cross_project_model_refs_are_rejected(scope):
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    params = dict(model_ref=ref, geometry_id="wing", include=["parameters"])
    check_error(invoke(registry_for(scope, OTHER), "geometry_inspect", **params), "STALE_MODEL")
    scope[1].geometry["identity"]["modelEpoch"] = "18"  # identity changed during guarded read
    check_error(invoke(registry, "geometry_inspect", **params), "STALE_MODEL")
    scope[1].model["identity"]["modelEpoch"] = "18"      # stale before read; no geometry RPC
    check_error(invoke(registry, "geometry_inspect", **params), "STALE_MODEL")
    assert scope[1].calls[-1][0] == "engineering_model_inspect"


def test_browser_faults_and_malformed_responses_are_structured(scope):
    def offline(api, args):
        raise HostError("connection closed")

    error = invoke(registry_for(scope, browser_call=offline), "model_inspect")
    check_error(error, "HOST_OFFLINE")
    assert error.data["error"]["retryable"] is True
    check_error(invoke(registry_for(scope, browser_call=lambda api, args: {"geoms": []}),
                       "model_inspect"), "INVALID_HOST_RESPONSE")
    check_error(invoke(registry_for(scope, browser_call=lambda api, args: {"ok": False, "code": "STALE_MODEL"}),
                       "model_inspect"), "STALE_MODEL")
    check_error(invoke(registry_for(scope, ""), "model_inspect"), "PROJECT_REQUIRED")


def test_model_open_requires_a_vsp3_and_reports_the_new_model(scope):
    state, browser = scope
    opened = []
    original = browser.__call__

    def call(api, args):
        if api == "engineering_model_open":
            opened.append(args["path"])
            return {"file_name": "demo.vsp3"}
        return original(api, args)

    registry = registry_for(scope, browser_call=call)
    check_error(invoke(registry, "model_open", path="notes.txt"), "INVALID_ARGUMENT")
    assert opened == []
    result = invoke(registry, "model_open", path="demo.vsp3")
    assert result.ok and result.data["geometry_count"] == 2
    assert opened == ["demo.vsp3"]
    spec = registry.get("model_open")
    assert spec is not None and spec.approval == "once" and spec.effect == "write"


@pytest.mark.parametrize("during_open", [True, False])
def test_open_after_possible_model_replacement_is_not_a_safe_retry(scope, during_open):
    calls = []

    def call(api, args):
        calls.append(api)
        if api == "engineering_model_open":
            return {"ok": False, "code": "OUTCOME_UNKNOWN", "effect_state": "unknown"} if during_open else {}
        return {"ok": False, "code": "HOST_TIMEOUT"}

    result = invoke(registry_for(scope, browser_call=call), "model_open", path="demo.vsp3")
    check_error(result, "OUTCOME_UNKNOWN")
    assert result.data["effect_state"] == "unknown" and not result.data["error"]["retryable"]
    assert calls == (["engineering_model_open"] if during_open else ["engineering_model_open", "engineering_model_inspect"])


def test_schema_is_nested_and_analysis_does_not_submit_without_frozen_config(scope):
    registry = registry_for(scope)
    spec = registry.get("analysis_submit")
    assert spec.parameters["additionalProperties"] is False
    assert spec.parameters["$defs"]["AlphaSweep"]["properties"]["alpha_points"]["maximum"] == 41
    ref = invoke(registry, "model_inspect").data["model_ref"]
    conditions = dict(alpha_start_deg=-2, alpha_end_deg=10, alpha_points=7)
    args = dict(model_ref=ref, kind="alpha_sweep", conditions=conditions)
    result = invoke(registry, "analysis_submit", **args)
    check_error(result, "AVAILABLE_INPUT_REQUIRED")
    assert result.data["effect_state"] == "no_change"
    assert result.data["requested_conditions"] == conditions
    assert not scope[0].database.list_tasks(PROJECT)
    for malformed in (dict(conditions, alpha_points=True), dict(conditions, alpha_start_deg="-2"),
                      dict(conditions, alpha_end_deg=float("inf")), dict(conditions, alpha_points=1),
                      dict(conditions, alpha_points=42), dict(conditions, pretend_mach=0.1)):
        check_error(invoke(registry, "analysis_submit", **dict(args, conditions=malformed)), "INVALID_ARGUMENT")


def test_submit_reuses_only_matching_snapshot_build_grid_and_usable_job(scope):
    state, browser = scope
    frozen = {"snapshot_sha256": "a" * 64, "solver_build": "b" * 64}
    starts = []

    def call(api, args):
        if api == "engineering_analysis_snapshot":
            return dict(frozen)
        if api == "engineering_analysis_start":
            assert {key: args[key] for key in frozen} == frozen
            starts.append(args)
            return {**frozen, "job_ref": "d24dbac7-a362-4abc-b2fc-0d2f8648b26c", "status": "running"}
        return browser(api, args)

    def submit(**kwargs):
        return state.database.save_task(Task(id=f"job-{len(starts)}", **kwargs))

    state.runner.submit = submit
    registry = Registry()
    owner = SimpleNamespace(state=state, _browser_session=IDENTITY["sessionId"], _browser_run="agent-run")
    register_engineering_tools(registry, owner, PROJECT, call)
    registry.apply_run_guard(owner)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    grid = dict(alpha_start_deg=0, alpha_end_deg=2, alpha_points=3)

    def scan():
        result = invoke(registry, "analysis_submit", model_ref=ref, kind="alpha_sweep", conditions=grid)
        assert result.ok, result
        return result.data

    first = scan()
    assert scan()["run_id"] == first["run_id"] and len(starts) == 1
    browser.model["context"]["engineRevision"] += 1  # in-place edit: no new epoch
    frozen["snapshot_sha256"] = "c" * 64
    second = scan()
    assert second["run_id"] != first["run_id"] and len(starts) == 2
    failed = state.database.get_task(second["run_id"])
    failed.status = TaskStatus.failed
    state.database.save_task(failed)
    third = scan()
    assert third["run_id"] != second["run_id"] and len(starts) == 3
    frozen["solver_build"] = "d" * 64
    assert scan()["run_id"] != third["run_id"] and len(starts) == 4
    grid["alpha_end_deg"] = 3
    assert scan()["run_id"] == "job-5" and len(starts) == 5


def test_submit_can_override_overlapping_geometry_sets(scope):
    state, browser = scope
    browser.geometry["parameters"] = [
        {"id": "area", "value": 78.0, "type": 0, "name": "TotalArea", "group": "WingGeom",
         "container": "wing", "lowerLimit": 0.0, "upperLimit": 1000.0, "active": True},
        {"id": "span2", "value": 40.0, "type": 0, "name": "TotalSpan", "group": "WingGeom",
         "container": "wing", "lowerLimit": 0.0, "upperLimit": 1000.0, "active": True},
        {"id": "chord", "value": 2.2, "type": 0, "name": "TotalChord", "group": "WingGeom",
         "container": "wing", "lowerLimit": 0.0, "upperLimit": 1000.0, "active": True},
    ]
    frozen = {"snapshot_sha256": "a" * 64, "solver_build": "b" * 64}
    starts = []

    def call(api, args):
        if api == "engineering_analysis_snapshot":
            return dict(frozen)
        if api == "engineering_analysis_start":
            starts.append(args)
            return {**frozen, "job_ref": "d24dbac7-a362-4abc-b2fc-0d2f8648b26c", "status": "running"}
        return browser(api, args)

    state.runner.submit = lambda **kwargs: state.database.save_task(Task(id="job-override", **kwargs))
    registry = Registry()
    owner = SimpleNamespace(state=state, _browser_session=IDENTITY["sessionId"], _browser_run="agent-run")
    register_engineering_tools(registry, owner, PROJECT, call)
    registry.apply_run_guard(owner)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    result = invoke(registry, "analysis_submit", model_ref=ref, kind="alpha_sweep",
                    conditions={"alpha_start_deg": 0, "alpha_end_deg": 0, "alpha_points": 1},
                    geom_set=1, thin_geom_set=-1, solver_settings={"Sref": 78})
    assert result.ok, result
    assert starts[0]["settings"] == {"GeomSet": 1, "ThinGeomSet": -1, "Sref": 78}
    assert result.data["inputs"]["solver_overrides"] == {"GeomSet": 1, "ThinGeomSet": -1, "Sref": 78}
    assert result.data["reference_check"]["matches"] is True
    assert result.data["reference_check"]["matched_geometry"]["geometry_id"] == "wing"


def test_get_run_reports_which_candidate_or_live_model_it_belongs_to(scope):
    from app.agent3.isolated_jobs import PROVENANCE

    state, _ = scope
    candidate = state.artifacts.create(
        artifact_id="cand-v2", project_id=PROJECT, artifact_type="design_candidate_vsp3",
        data=b"candidate bytes", metadata={"label": "v2", "derived_from": "cand-v1"},
    )
    state.database.save_artifact(candidate)
    inputs = {"snapshot_sha256": candidate.content_hash, "candidate_ref": candidate.id}
    state.database.save_task(Task(id="bound-run", project_id=PROJECT, task_type=TaskType.isolated_vspaero,
                                 status=TaskStatus.succeeded, payload={"mode": "sweep", "inputs": inputs}))
    cases = [{"alpha": alpha, "cl": .1 * alpha, "cd": .02, "ld": 5.0, "converged": True, "residual": -4}
             for alpha in (0, 1, 2)]
    state.database.save_artifact(state.artifacts.create(
        artifact_id="bound-evidence", project_id=PROJECT, artifact_type="aero_result",
        metadata={"mode": "sweep", "task_id": "bound-run"},
        json_payload={"mode": "sweep", "provenance": PROVENANCE, "inputs": inputs, "cases": cases,
                      "sweep_inputs": {"AlphaStart": 0, "AlphaEnd": 2},
                      "geometry_inputs": {"snapshot_sha256": candidate.content_hash},
                      "reference": {"sref": 1.0, "bref": 1.0, "cref": 1.0,
                                    "xcg": 0.0, "ycg": 0.0, "zcg": 0.0}},
    ))
    result = invoke(registry_for(scope), "analysis_get_run", run_id="bound-run")
    assert result.ok, result
    assert result.data["design_binding"] == {
        "candidate_ref": candidate.id, "live_model": False, "candidate_label": "v2",
        "derived_from": "cand-v1", "role": "improvement", "kind": "candidate",
        "lineage_root_ref": "cand-v2",
        "candidate_snapshot_sha256": candidate.content_hash, "snapshot_matches": True,
    }


def test_live_analysis_run_remains_a_live_model_not_a_candidate_baseline(scope):
    from app.agent3.isolated_jobs import PROVENANCE

    state, _ = scope
    inputs = {"snapshot_sha256": "e" * 64, "model_name": "demo.vsp3"}
    state.database.save_task(Task(id="live-run", project_id=PROJECT, task_type=TaskType.isolated_vspaero,
                                 status=TaskStatus.succeeded, payload={"mode": "sweep", "inputs": inputs}))
    cases = [{"alpha": alpha, "cl": .1 * alpha, "cd": .02, "ld": 5.0, "converged": True, "residual": -4}
             for alpha in (0, 1, 2)]
    state.database.save_artifact(state.artifacts.create(
        artifact_id="live-evidence", project_id=PROJECT, artifact_type="aero_result",
        metadata={"mode": "sweep", "task_id": "live-run"},
        json_payload={"mode": "sweep", "provenance": PROVENANCE, "inputs": inputs, "cases": cases,
                      "sweep_inputs": {"AlphaStart": 0, "AlphaEnd": 2},
                      "geometry_inputs": {"snapshot_sha256": inputs["snapshot_sha256"]},
                      "reference": {"sref": 1.0, "bref": 1.0, "cref": 1.0,
                                    "xcg": 0.0, "ycg": 0.0, "zcg": 0.0}},
    ))
    result = invoke(registry_for(scope), "analysis_get_run", run_id="live-run")
    assert result.ok, result
    assert result.data["design_binding"] == {
        "candidate_ref": None, "live_model": True, "role": "live_model",
        "kind": "live_model", "model_name": "demo.vsp3",
    }
    assert result.data["inputs"]["actual_solver_inputs"] == {"AlphaStart": 0, "AlphaEnd": 2}
    assert result.data["inputs"]["actual_solver_input_count"] == 2
    assert result.data["inputs"]["actual_solver_inputs_omitted"] == []


def test_evidence_verify_refuses_unverified_effective_configuration(scope):
    from app.agent3.isolated_jobs import PROVENANCE

    state, _ = scope
    registry = registry_for(scope)
    inputs = {"snapshot_sha256": "c" * 64}
    state.database.save_task(Task(id="unconfigured", project_id=PROJECT, status=TaskStatus.succeeded,
                                 task_type=TaskType.isolated_vspaero, payload={"mode": "sweep", "inputs": inputs}))
    cases = [{"alpha": alpha, "cl": .1 * alpha, "cd": .02, "ld": 5.0, "converged": True, "residual": -4}
             for alpha in (0, 1, 2)]
    state.database.save_artifact(state.artifacts.create(
        artifact_id="unconfigured-artifact", project_id=PROJECT, artifact_type="aero_result",
        metadata={"mode": "sweep", "task_id": "unconfigured"},
        json_payload={"mode": "sweep", "provenance": PROVENANCE, "inputs": inputs, "cases": cases},
    ))
    result = invoke(registry, "evidence_verify", subject={"kind": "analysis_run", "run_id": "unconfigured"},
                    checks=[{"kind": "frozen_inputs"}, {"kind": "best_ld"}])
    assert result.ok, result
    assert [check["verdict"] for check in result.data["checks"]] == ["insufficient", "insufficient"]
    assert result.data["all_checks_pass"] is False
    assert all("reference" in check["basis"].lower() or "settings" in check["basis"].lower()
               for check in result.data["checks"])


@pytest.mark.parametrize(("angles", "drag", "grade", "coherent"), [
    ([0, 1, 2], -.02, "unusable", False), ([8, 9, 10], .02, "verified", True), ([2], .02, "sampled", None),
])
def test_quality_requires_physical_evidence_independently_of_residual(scope, angles, drag, grade, coherent):
    from app.agent3.isolated_jobs import PROVENANCE

    state, _ = scope
    registry = registry_for(scope)
    inputs = {"snapshot_sha256": "a" * 64}
    state.database.save_task(Task(id="screen", project_id=PROJECT, status=TaskStatus.succeeded,
                                 task_type=TaskType.isolated_vspaero, payload={"mode": "sweep", "inputs": inputs}))
    cases = [{"alpha": alpha, "cl": .1 * alpha, "cd": drag, "ld": .1 * alpha / drag,
              "converged": True, "residual": -4} for alpha in angles]
    state.database.save_artifact(state.artifacts.create(
        artifact_id="screen-artifact", project_id=PROJECT, artifact_type="aero_result",
        metadata={"mode": "sweep", "task_id": "screen"},
        json_payload={"mode": "sweep", "provenance": PROVENANCE, "inputs": inputs, "cases": cases,
                      "sweep_inputs": {"AlphaStart": angles[0], "AlphaEnd": angles[-1]},
                      "geometry_inputs": {"snapshot_sha256": inputs["snapshot_sha256"]},
                      "reference": {"sref": 1.0, "bref": 1.0, "cref": 1.0,
                                    "xcg": 0.0, "ycg": 0.0, "zcg": 0.0}},
    ))
    data = invoke(registry, "analysis_get_run", run_id="screen").data
    assert data["quality"]["grade"] == grade
    assert data["quality"]["physically_consistent"] is coherent
    assert data["quality"]["residual_screen_passed"] is True
    assert (data["metrics"]["verified_best_ld"] is not None) == (grade == "verified")
    checked = invoke(registry, "evidence_verify", subject={"kind": "analysis_run", "run_id": "screen"}, checks=[{"kind": "best_ld"}])
    assert checked.data["checks"][0]["verdict"] == {"verified": "pass", "unusable": "fail", "sampled": "insufficient"}[grade]


def test_run_scope_rejects_wrong_project_and_type_and_never_uses_latest(scope):
    state, _ = scope
    registry = registry_for(scope)
    make_task(state, "r-empty")
    make_task(state, "r-newer")
    make_task(state, "r-pending", status=TaskStatus.running)
    make_task(state, "foreign", project=OTHER)
    make_task(state, "unrelated", kind=TaskType.performance)
    make_task(state, "compute", mode="compute")
    make_sweep(state, "a-newer", "r-newer", [{"alpha": 10, "ld": 8, "converged": True}])
    make_sweep(state, "a-pending", "r-pending", [{"alpha": 20, "ld": 17, "converged": True}])
    make_sweep(state, "a-other", "r-empty", [{"alpha": 1}], project=OTHER)
    for run_id in ("foreign", "unrelated", "compute"):
        check_error(invoke(registry, "analysis_get_run", run_id=run_id), "RUN_NOT_FOUND")
        check_error(invoke(registry, "analysis_cancel", run_id=run_id), "RUN_NOT_FOUND")
    for run_id in ("r-empty", "r-pending"):
        assert invoke(registry, "analysis_get_run", run_id=run_id,
                      include=["inputs", "metrics", "artifacts"]).data["artifacts"] == []
    run = invoke(registry, "analysis_get_run", run_id="r-newer", include=["inputs", "metrics", "artifacts", "cases"])
    assert run.ok and run.data["artifacts"][0]["artifact_ref"] == "a-newer"
    assert run.data["metrics"]["verified_best_ld"] is None
    assert run.data["inputs"]["actual_conditions"] is None
    assert run.data["cases"][0]["ld"] == 8
    assert state.runner.cancelled == []


def test_cases_cursor_is_bound_to_exact_artifact_and_authoritative_receipt(scope):
    state, _ = scope
    registry = registry_for(scope)
    for run_id in ("r-one", "r-two"):
        make_task(state, run_id)
    make_sweep(state, "old", "r-one", [{"ld": 10000}])
    make_sweep(state, "authoritative", "r-one", [{"alpha": i, "converged": True} for i in range(27)])
    make_sweep(state, "different", "r-two", [{"alpha": 100 + i} for i in range(27)])
    check_error(invoke(registry, "analysis_get_run", run_id="r-one"), "AMBIGUOUS_EVIDENCE")
    state.database.add_task_event(TaskEvent(id="receipt", task_id="r-one", event_type="succeeded",
                                            payload={"artifact_id": "authoritative"}))
    first = invoke(registry, "analysis_get_run", run_id="r-one", include=["cases"])
    assert first.ok and len(first.data["cases"]) == 20
    page = dict(include=["cases"], cursor=first.data["next_cursor"])
    assert invoke(registry, "analysis_get_run", run_id="r-one", **page).data["cases"][0]["alpha"] == 20
    check_error(invoke(registry, "analysis_get_run", run_id="r-two", **page), "INVALID_CURSOR")


def test_cancel_is_a_request_for_an_active_task_not_a_solver_stop(scope):
    state, _ = scope
    registry = registry_for(scope)
    make_task(state, "r-run", status=TaskStatus.running)
    make_task(state, "r-done")
    assert invoke(registry, "analysis_cancel", run_id="r-done").data["effect_state"] == "no_change"
    cancelled = invoke(registry, "analysis_cancel", run_id="r-run")
    assert cancelled.data["effect_state"] == "queued"
    assert cancelled.data["solver_stopped"] is None
    assert cancelled.data["solver_stop"] == "requested"
    assert cancelled.data["run_status"] == "running"
    assert invoke(registry, "analysis_get_run", run_id="r-run").data["cancellation_requested"] is True
    assert invoke(registry, "analysis_cancel", run_id="r-run").data["effect_state"] == "no_change"
    assert state.runner.cancelled == ["r-run"]


def test_evidence_distinguishes_native_values_and_recorded_solver_flags(scope):
    state, _ = scope
    registry = registry_for(scope)
    ref = invoke(registry, "model_inspect").data["model_ref"]
    param = dict(kind="parameter_value", parameter_ref="span", expected=6)
    live = invoke(registry, "evidence_verify", subject=dict(kind="geometry", model_ref=ref, geometry_id="wing"),
                  checks=[dict(param, unit="m"), dict(param, unit="native"), dict(param, expected=5, unit="native")])
    assert [check["verdict"] for check in live.data["checks"]] == ["insufficient", "pass", "fail"]
    make_task(state, "r")
    make_sweep(state, "a", "r", [{"converged": True, "ld": 11}, {"converged": False, "ld": 99}, {"converged": "true"}])
    history = invoke(registry, "evidence_verify", subject=dict(kind="analysis_run", run_id="r"),
                     checks=[{"kind": "results_present"}, {"kind": "minimum_recorded_converged_cases", "minimum": 2},
                             {"kind": "minimum_recorded_converged_cases", "minimum": 3},
                             {"kind": "frozen_inputs"}, {"kind": "best_ld"}])
    assert history.data["evidence_refs"] == ["a"]
    assert [check["verdict"] for check in history.data["checks"]] == ["pass", "insufficient", "fail", "insufficient", "insufficient"]
    assert history.data["all_checks_pass"] is False


def test_native_analysis_artifact_is_indexed_and_readable(scope):
    state, _ = scope
    registry = registry_for(scope)
    artifact = state.artifacts.create(
        artifact_id="native-run", project_id=PROJECT, artifact_type="native_analysis_json",
        json_payload={"analysis": "vspaero_stability", "data": {"stability": []}},
        metadata={"analysis": "vspaero_stability", "snapshot_sha256": "a" * 64},
    )
    state.database.save_artifact(artifact)
    listing = invoke(registry, "analysis_list", limit=5)
    row = next(item for item in listing.data["runs"] if item["kind"] == "native_analysis")
    assert row["artifact_ref"] == "native-run"
    assert row["analysis"] == "vspaero_stability"
    read = invoke(registry, "analysis_get_run", run_id="native-run")
    assert read.data["kind"] == "native_analysis"
    assert read.data["artifact_ref"] == "native-run"


def test_json_artifact_supports_a_bounded_path_query(scope):
    state, _ = scope
    registry = registry_for(scope)
    artifact = state.artifacts.create(
        artifact_id="native-json", project_id=PROJECT, artifact_type="native_analysis_json",
        json_payload={"data": {"stability": [{"fields": {"CL_Total": [0.42], "X_np": [0.7]}}]}},
    )
    state.database.save_artifact(artifact)
    read = invoke(registry, "artifact_get", artifact_ref="native-json",
                  query="data.stability[0].fields.CL_Total")
    assert read.ok and read.data["query_type"] == "list"
    assert json.loads(read.data["content"]) == [0.42]
    dotted = invoke(registry, "artifact_get", artifact_ref="native-json",
                    query="data.stability.0.fields.X_np")
    assert dotted.ok and json.loads(dotted.data["content"]) == [0.7]
    missing = invoke(registry, "artifact_get", artifact_ref="native-json",
                     query="data.stability[9]")
    assert missing.ok and missing.data["query_available"] is False
    assert missing.data["available_top_level_keys"] == ["data"]
    assert missing.data["query_error"] == "INVALID_QUERY"


def test_binary_artifact_preview_returns_metadata_instead_of_a_failure_loop(scope):
    state, _ = scope
    registry = registry_for(scope)
    artifact = state.artifacts.create(
        artifact_id="native-image", project_id=PROJECT, artifact_type="native_analysis_product",
        data=b"\x89PNG\r\n\x1a\nbinary", metadata={"name": "views.png"},
    )
    state.database.save_artifact(artifact)
    read = invoke(
        registry, "artifact_get", artifact_ref="native-image",
        query="data.evidence", range={"length": 3000},
    )
    assert read.ok and read.data["preview_available"] is False
    assert read.data["ignored_preview_request"] == {"query": "data.evidence", "range": {"start": 0, "length": 3000}}
    assert "Binary, oversized or non-text artifacts" in read.data["warnings"][0]


def test_scoped_report_previews_and_lists_missing_evidence_without_substitution(scope):
    state, _ = scope
    registry = registry_for(scope)
    make_task(state, "selected-run")
    make_task(state, "other-run")
    make_task(state, "foreign-run", project=OTHER)
    make_sweep(state, "selected", "selected-run", [{"converged": False, "cl": 0.6}])
    make_sweep(state, "untargeted", "other-run", [{"ld": 99.0}])
    make_sweep(state, "foreign", "foreign-run", [{"ld": 100.0}], project=OTHER)
    check_error(invoke(registry, "artifact_get", artifact_ref="foreign"), "ARTIFACT_NOT_FOUND")
    missing = invoke(registry, "artifact_build_report", evidence_refs=["foreign"], format="html")
    check_error(missing, "AVAILABLE_EVIDENCE_REQUIRED")
    report = invoke(registry, "artifact_build_report", evidence_refs=["selected", "foreign", "<script>"], format="html")
    assert report.ok and report.data["effect_state"] == "committed" and report.data["verified"] is False
    assert [ref["artifact_ref"] for ref in report.data["included"]] == ["selected"]
    assert [item["code"] for item in report.data["missing"]] == ["ARTIFACT_NOT_FOUND", "ARTIFACT_NOT_FOUND"]
    report_ref = report.data["artifact_ref"]
    read = invoke(registry, "artifact_get", artifact_ref=report_ref, range={"length": 8000})
    assert "selected-run" in read.data["content"] and "untargeted" not in read.data["content"]
    assert "<script>" not in read.data["content"] and "&lt;script&gt;" in read.data["content"]
    assert "download_url" not in read.data
    assert read.data["next_start"] is None
    assert read.data["range"] == {"start": 0, "length": 8000, "returned_chars": len(read.data["content"])}
    check_error(invoke(registry_for(scope, OTHER), "artifact_get", artifact_ref=report_ref), "ARTIFACT_NOT_FOUND")
    check_error(invoke(registry, "artifact_get", artifact_ref=report_ref, range={"start": 10_000}), "INVALID_RANGE")


def test_unusable_sweep_record_cannot_serve_as_evidence(scope):
    state, _ = scope
    registry = registry_for(scope)
    make_task(state, "r")
    make_sweep(state, "a", "r", [], stored_mode="compute")
    check_error(invoke(registry, "analysis_get_run", run_id="r"), "INVALID_EVIDENCE")
    report = invoke(registry, "artifact_build_report", evidence_refs=["a"], format="html")
    check_error(report, "AVAILABLE_EVIDENCE_REQUIRED")
    assert report.data["missing"][0]["code"] == "INVALID_EVIDENCE"



def test_geometry_not_found_reports_what_the_model_now_contains(scope):
    """After a tab replaces or clears its model, one call must show the real state."""
    state, browser = scope
    registry = registry_for(scope)
    inspected = invoke(registry, "model_inspect")
    assert inspected.ok
    model_ref = inspected.data["model_ref"]
    missing = invoke(registry, "geometry_inspect", model_ref=model_ref, geometry_id="removed-geometry", include=["parameters"])
    check_error(missing, "GEOMETRY_NOT_FOUND")
    assert missing.data["current_geometry_count"] == 2
    assert {item["id"] for item in missing.data["current_geometries"]} == {"wing", "child"}
    assert "model_inspect" in missing.data["error"]["next_action"]


def test_python_receipt_artifact_can_be_queried_with_project_scope(scope):
    state, _ = scope
    artifact = state.artifacts.create(artifact_id='python-receipt', project_id=PROJECT,
        artifact_type='native_python_json', data=json.dumps({'stdout':'完整输出','model_summary':{'vspaero':{'Sref':1.5}}}).encode())
    state.database.save_artifact(artifact)
    registry = registry_for(scope)
    result = invoke(registry, 'artifact_get', artifact_ref=artifact.id, query='model_summary.vspaero.Sref')
    assert result.ok
    assert result.data['content'] == '1.5'
    check_error(invoke(registry_for(scope, OTHER), 'artifact_get', artifact_ref=artifact.id), 'ARTIFACT_NOT_FOUND')
