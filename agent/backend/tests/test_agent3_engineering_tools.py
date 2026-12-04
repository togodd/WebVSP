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
from app.domain.schemas import Project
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
    assert "vsp_inspect(action=live)" in missing.data["error"]["next_action"]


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
