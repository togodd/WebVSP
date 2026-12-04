from __future__ import annotations

import base64
import hashlib
from types import SimpleNamespace

import pytest

from app.agent3.design_tools import InspectCandidate, InspectionReceipt, SetParameter, reference_check, register_design_tools
from app.agent3.engineering_tools import BrowserIdentity, _bind_model
from app.agent3.models import ToolCall
from app.agent3.tools import Registry
from app.artifacts.store import ArtifactStore
from app.domain.schemas import Project, TaskStatus, TaskType
from app.store.sqlite_store import Database

IDENTITY = {"sessionId": "browser", "modelEpoch": "17"}
CONTEXT = {"sessionId": "browser", "engineRevision": 21, "engineVersion": "3.55.0"}
GRID = {"alpha_start_deg": -2, "alpha_end_deg": 4, "alpha_points": 3}
OPS = [
    {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Test wing"},
    {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": "TotalSpan", "group": "WingGeom"}, "value": 9},
]


def encoded(data):
    return {"snapshot_base64": base64.b64encode(data).decode(), "snapshot_sha256": hashlib.sha256(data).hexdigest()}


class Browser:
    def __init__(self):
        self.calls = []
        self.override = {}
        self.archived = []
        self.chunked = b""
        # Distinct bytes per build: the real page never returns the same snapshot twice,
        # and an identical snapshot is now refused as a duplicate candidate.
        self.builds = 0

    def __call__(self, api, args):
        self.calls.append((api, args))
        if api in self.override:
            value = self.override[api]
            return value(args) if callable(value) else value
        if api == "engineering_model_inspect":
            return {"identity": IDENTITY, "context": CONTEXT, "fileName": "demo.vsp3", "geometries": [], "selectedGeometryIds": []}
        if api == "engineering_design_snapshot":
            return {**encoded(b"base"), "identity": IDENTITY, "context": CONTEXT, "model_name": "",
                    "geometry_count": 0, "geometry_types": ["WING", "FUSELAGE"]}
        if api == "engineering_design_snapshot_read":
            offset, length = args["offset"], args["length"]
            chunk = self.chunked[offset:offset + length]
            return {"data_base64": base64.b64encode(chunk).decode(),
                    "eof": offset + len(chunk) >= len(self.chunked),
                    "size": len(self.chunked)}
        if api == "engineering_design_candidate_create":
            assert args["snapshot_sha256"] in {encoded(b"base")["snapshot_sha256"],
                                               encoded(b"blank-base")["snapshot_sha256"],
                                               encoded(b"candidate")["snapshot_sha256"]}
            self.builds += 1
            payload = b"candidate" if self.builds == 1 else f"candidate-{self.builds}".encode()
            return {**encoded(payload), "geometry_count": 1, "readback": [
                {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Test wing", "geometry_id": "g"},
                {"kind": "set_parameter", "geometry_id": "g", "parameters": [
                    {"parameter_ref": "span", "name": "TotalSpan", "previous": 8.0, "actual": 9.0}]},
            ]}
        if api == "engineering_design_solver_build":
            return {"solver_build": "b" * 64}
        if api == "engineering_design_candidate_analyze":
            return {"job_ref": "d24dbac7-a362-4abc-b2fc-0d2f8648b26c", "status": "running",
                    "model_name": args["model_name"], "snapshot_sha256": args["snapshot_sha256"],
                    "solver_build": args["solver_build"]}
        if api == "agent_workspace_write_bytes":
            self.archived.append((args["path"], args["snapshot_sha256"] if "snapshot_sha256" in args else args.get("sha256")))
            digest = args["sha256"]
            return {"ok": True, "effect_state": "committed", "durability_status": "verified", "path": args["path"],
                    "expected_sha256": digest, "durable_sha256": digest, "sha256": digest, "file_version": digest,
                    "byte_count": len(base64.b64decode(args["base64"])), "summary": "Saved"}
        if api == "engineering_design_blank_base":
            return {**encoded(b"blank-base"), "geometry_count": 0, "geometry_types": ["WING", "FUSELAGE", "POD"]}
        if api == "engineering_design_candidate_apply_new_model":
            assert args["snapshot_sha256"] == encoded(b"candidate")["snapshot_sha256"]
            assert "identity" not in args and "base" not in args
            return {"identity": {**IDENTITY, "modelEpoch": "19"}, "context": {**CONTEXT, "engineRevision": 22},
                    "geometry_count": 1, "model_name": args["model_name"], "replaced_live_model": True}
        if api == "engineering_design_candidate_apply":
            assert args["identity"] == IDENTITY and args["base_revision"] == CONTEXT["engineRevision"]
            assert args["base"] == encoded(b"base")
            assert args["snapshot_sha256"] == encoded(b"candidate")["snapshot_sha256"]
            return {"identity": {**IDENTITY, "modelEpoch": "19"}, "context": {**CONTEXT, "engineRevision": 22}, "geometry_count": 1}
        if api == "engineering_analysis_cancel":
            return {"status": "cancelled"}
        raise AssertionError(api)


@pytest.fixture
def fixture(tmp_path):
    db = Database(tmp_path / "design.db")
    db.init()
    for name in ("p", "other"):
        db.save_project(Project(id=name, name=name))
    tasks = []

    def submit(**kwargs):
        tasks.append(kwargs)
        return SimpleNamespace(id="solver", status=TaskStatus.queued)

    state = SimpleNamespace(database=db, artifacts=ArtifactStore(tmp_path / "artifacts"), runner=SimpleNamespace(submit=submit))
    browser = Browser()
    runtime = SimpleNamespace(state=state, browser_call=browser, _browser_session=IDENTITY["sessionId"], _browser_run="run")
    return runtime, browser, tasks


def tools(runtime, project="p"):
    registry = Registry()
    register_design_tools(registry, runtime, project)
    return registry


def run(registry, tool, **args):
    return registry.execute(ToolCall(name="design_" + tool, arguments=args), "thread")


def checked(result):
    assert result.ok, result
    return result.data


def base_capture(registry):
    return checked(run(registry, "snapshot", model_ref=_bind_model("p", BrowserIdentity.model_validate(IDENTITY))))


def test_isolated_python_candidate_preserves_native_lineage_and_never_applies(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    browser.override["engineering_design_python"] = {
        **encoded(b"python-candidate"), "geometry_count": 1, "geometry_types": ["WING"],
        "geometries": [{"id": "g", "name": "Script wing", "type": "WING"}],
        "stdout": "native result", "value": "", "profile": {"calls": 2},
    }
    result = registry.execute(ToolCall(name="vsp_python", arguments={
        "snapshot_ref": base["base_ref"], "code": "import openvsp; openvsp.AddGeom('WING')",
    }), "thread")
    data = checked(result)
    stored = runtime.state.database.get_artifact(data["candidate_ref"])
    assert stored.metadata["base_ref"] == base["base_ref"]
    assert stored.metadata["derived_from"] == base["base_ref"]
    assert data["geometry_count"] == 1
    assert data["stdout"] == "native result"
    assert not any("apply" in api or api.startswith("agent_workspace") for api, _ in browser.calls)
    spec = registry.get("vsp_python")
    assert spec.approval == "auto"


def test_isolated_python_rejects_cross_project_and_corrupt_native_snapshot(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    other = tools(runtime, "other")
    invalid = other.execute(ToolCall(name="vsp_python", arguments={"snapshot_ref": base["base_ref"], "code": "pass"}), "thread")
    assert not invalid.ok
    assert not any(api == "engineering_design_python" for api, _ in browser.calls)
    browser.override["engineering_design_python"] = {
        **encoded(b"python-candidate"), "snapshot_sha256": "a" * 64,
        "geometry_count": 0, "geometry_types": [], "geometries": [], "stdout": "", "value": "",
    }
    invalid = registry.execute(ToolCall(name="vsp_python", arguments={"snapshot_ref": base["base_ref"], "code": "pass"}), "thread")
    assert not invalid.ok


def make_candidate(registry):
    base = base_capture(registry)
    return checked(run(registry, "candidate_create", base_ref=base["base_ref"], operations=OPS, label="Trial"))


def test_set_parameter_expands_xsec_group_to_section():
    operation = SetParameter.model_validate({
        "kind": "set_parameter",
        "target": {"ref": "wing"},
        "parameter": {"name": "Taper", "group": "XSec_1"},
        "value": 0.06,
    })
    assert operation.section is not None
    assert operation.section.surface_index == 0
    assert operation.section.section_index == 1
    assert operation.parameter.group == "XSec"


def test_large_snapshot_is_fetched_in_bounded_chunks(fixture):
    runtime, browser, _ = fixture
    data = b"x" * (4 * 1024 * 1024)
    digest = hashlib.sha256(data).hexdigest()
    browser.chunked = data
    browser.override["engineering_design_snapshot"] = lambda _args: {
        "identity": IDENTITY, "context": CONTEXT, "model_name": "large.vsp3",
        "geometry_count": 0, "geometry_types": ["WING"], "snapshot_sha256": digest,
        "snapshot_size": len(data),
    }
    result = base_capture(tools(runtime))
    assert result["snapshot_sha256"] == digest
    artifact = runtime.state.database.get_artifact(result["base_ref"])
    assert artifact.size_bytes == len(data)
    reads = [args for api, args in browser.calls if api == "engineering_design_snapshot_read"]
    assert len(reads) == 4
    assert all(args["length"] <= 1024 * 1024 for args in reads)




def test_a_base_snapshot_is_readable_by_candidate_inspect(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": base["snapshot_sha256"], "geometries": [], "total": 0, "next_offset": None,
    }
    result = run(registry, "candidate_inspect", candidate_ref=base["base_ref"])
    assert result.ok, result
    assert result.data["candidate_ref"] == base["base_ref"]
    assert result.data["snapshot_sha256"] == base["snapshot_sha256"]
    assert result.data["geometries"] == []


def test_snapshot_and_native_candidate_stay_project_bound_and_durable(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    # A snapshot also records the verified model hierarchy in the same transaction so
    # later name edits can be rejected without a second live read.
    assert [api for api, _ in browser.calls] == ["engineering_design_snapshot", "engineering_model_inspect",
                                                 "engineering_design_candidate_create",
                                                 "agent_workspace_write_bytes"]
    assert candidate["analysis_status"] == "not_run" and "score" not in candidate
    assert "snapshot_base64" not in candidate
    assert runtime.state.artifacts.read_bytes(candidate["snapshot_sha256"]) == b"candidate"
    assert checked(run(tools(runtime), "candidate_list"))["candidates"][0]["candidate_ref"] == candidate["candidate_ref"]
    assert checked(run(tools(runtime, "other"), "candidate_list"))["total"] == 0
    before = len(browser.calls)
    foreign = run(tools(runtime, "other"), "candidate_apply", candidate_ref=candidate["candidate_ref"])
    assert foreign.data["error"]["code"] == "DESIGN_NOT_FOUND"
    assert len(browser.calls) == before


def test_live_reference_is_rejected_before_candidate_dispatch(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    live = _bind_model("p", BrowserIdentity.model_validate(IDENTITY))
    rejected = run(registry, "candidate_create", base_ref=live, operations=OPS)
    assert rejected.data["error"]["code"] == "BASE_REF_REQUIRED"
    assert "vsp_base(action='live', model_ref=...)" in rejected.data["error"]["next_action"]
    assert browser.calls == []
    frozen = base_capture(registry)
    assert frozen["base_ref"].startswith("base_")
    assert run(registry, "candidate_create", base_ref=frozen["base_ref"], operations=OPS).ok


def _snapshot_with(fixture, geometries):
    _, browser, _ = fixture
    browser.override["engineering_model_inspect"] = {
        "identity": IDENTITY, "context": CONTEXT, "fileName": "demo.vsp3",
        "geometries": geometries, "selectedGeometryIds": [],
    }
    return base_capture(tools(fixture[0]))


def test_two_parts_with_the_same_name_cannot_be_edited_by_name(fixture):
    wing = lambda geometry_id, parent: {"id": geometry_id, "name": "Wing", "type": "WING",
                                        "parentId": parent, "childIds": [], "shown": True}
    base = _snapshot_with(fixture, [wing("red", None), wing("blue", None)])
    assert base["geometries"][0]["name"] == "Wing" and base["geometry_ids"] == ["red", "blue"]
    registry = tools(fixture[0])
    _, browser, _ = fixture
    before = list(browser.calls)
    result = run(registry, "candidate_create", base_ref=base["base_ref"],
                 operations=[{"kind": "set_parameter", "target": {"name": "Wing"},
                              "parameter": {"name": "Sweep", "group": "XSec"}, "value": 25}])
    assert result.data["error"]["code"] == "AMBIGUOUS_TARGET"
    assert "geometry_id" in result.data["error"]["next_action"]
    assert browser.calls == before, "ambiguous target must be rejected before a candidate is built"


def test_a_parameter_ref_cannot_target_a_part_this_build_creates(fixture):
    base = _snapshot_with(fixture, [{"id": "g1", "name": "Wing", "type": "WING",
                                     "parentId": None, "childIds": [], "shown": True}])
    registry = tools(fixture[0])
    result = run(registry, "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "new-wing", "type": "WING"},
        {"kind": "set_parameter", "target": {"ref": "new-wing"}, "parameter": {"parameter_ref": "p1"}, "value": 3}])
    assert result.data["error"]["code"] == "PARAMETER_REF_OUT_OF_SCOPE"
    assert "by name and group" in result.data["error"]["next_action"]


def test_legacy_hex_base_reference_still_resolves_to_a_project_owned_artifact(fixture):
    runtime, _, _ = fixture
    registry = tools(runtime)
    ref = "b" * 32
    item = runtime.state.artifacts.create(artifact_id=ref, project_id="p", artifact_type="design_base_vsp3",
        data=b"base", metadata={"model_name": "", "geometry_count": 0, "base_revision": 21, "model_ref": "legacy"})
    runtime.state.database.save_artifact(item)
    assert run(registry, "candidate_create", base_ref=ref, operations=OPS).ok
    assert run(tools(runtime, "other"), "candidate_create", base_ref=ref, operations=OPS).data["error"]["code"] == "DESIGN_NOT_FOUND"


def test_schema_rejects_invalid_references_and_nonfinite_values(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    for operations in ([OPS[1]], [{**OPS[1], "value": float("nan")}], [OPS[0], {**OPS[1], "value": "9"}],
                       [OPS[0], OPS[0]], [{"kind": "run_python"}]):
        result = run(registry, "candidate_create", base_ref=base["base_ref"], operations=operations)
        assert result.data["error"]["code"] == "INVALID_ARGUMENT"
    # Only the base capture touched the browser; no invalid candidate was dispatched.
    assert [api for api, _ in browser.calls] == ["engineering_design_snapshot", "engineering_model_inspect"]


@pytest.mark.parametrize("count", [37, 128])
def test_candidate_accepts_large_operation_and_readback_batches(fixture, count):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    operations = [{"kind": "add_geometry", "ref": f"g{i}", "type": "WING"} for i in range(count)]
    readback = [{**op, "geometry_id": op["ref"]} for op in operations]
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate"), "geometry_count": count, "readback": readback,
    }
    result = checked(run(registry, "candidate_create", base_ref=base["base_ref"], operations=operations))
    assert result["readback"] == readback
    assert next(args for api, args in browser.calls if api == "engineering_design_candidate_create")["operations"] == operations
    if count == 128:
        calls = len(browser.calls)
        over = run(registry, "candidate_create", base_ref=base["base_ref"], operations=[*operations, {**operations[0], "ref": "overflow"}])
        assert over.data["error"]["code"] == "INVALID_ARGUMENT"
        assert len(browser.calls) == calls




def test_candidate_catalog_returns_native_values_for_the_exact_snapshot(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    geom = {"id": "g", "name": "Test wing", "type": "WING", "parent": None}
    span = {"id": "span", "name": "TotalSpan", "group": "WingGeom", "groupName": "WingGeom", "container": "g",
            "active": True, "type": 0, "lower": .01, "upper": 100.0, "value": 9.0}
    location = {"id": "xloc", "name": "X_Rel_Location", "group": "XForm", "groupName": "XForm", "container": "g",
                "active": True, "type": 0, "lower": -1e12, "upper": 1e12, "value": 0.0}
    url = "engineering_design_candidate_inspect"
    browser.override[url] = {"snapshot_sha256": candidate["snapshot_sha256"], "geometry": geom,
                             "parameters": [span], "surfaces": [{"id": "surf", "xsecs": ["root", "tip"]}],
                             "total": 1, "next_offset": None}
    args = {"candidate_ref": candidate["candidate_ref"], "geometry_id": "g", "parameter_query": "Span"}
    data = checked(run(registry, "candidate_inspect", **args))
    assert data["parameters"][0] == {**span, "parameter_ref": "span"}
    assert data["surfaces"][0]["xsecs"] == ["root", "tip"]
    assert browser.calls[-1][1]["query"] == {"geometry_id": "g", "parameter_query": "Span", "include_analysis_settings": False,
                                             "offset": 0, "limit": 20}
    browser.override[url].update(parameters=[span, location], total=2)
    names = checked(run(registry, "candidate_inspect", candidate_ref=candidate["candidate_ref"], geometry_id="g",
                        parameter_names=["TotalSpan", "X_Rel_Location"]))
    assert [row["name"] for row in names["parameters"]] == ["TotalSpan", "X_Rel_Location"]
    assert browser.calls[-1][1]["query"]["parameter_names"] == ["TotalSpan", "X_Rel_Location"]
    combined = checked(run(
        registry,
        "candidate_inspect",
        candidate_ref=candidate["candidate_ref"],
        geometry_id="g",
        parameter_names=["TotalSpan"],
        parameter_query="Span",
    ))
    assert [row["name"] for row in combined["parameters"]] == ["TotalSpan", "X_Rel_Location"]
    assert browser.calls[-1][1]["query"]["parameter_names"] == ["TotalSpan"]
    assert browser.calls[-1][1]["query"]["parameter_query"] == "Span"
    bad = run(
        registry,
        "candidate_inspect",
        candidate_ref=candidate["candidate_ref"],
        geometry_id="g",
        parameter_names=[f"Parm{index}" for index in range(33)],
    )
    assert bad.data["error"]["code"] == "INVALID_ARGUMENT"
    browser.override[url]["snapshot_sha256"] = "0" * 64
    assert run(registry, "candidate_inspect", **args).data["error"]["code"] == "INVALID_HOST_RESPONSE"






def test_apply_requires_fresh_approval_and_reports_stale_no_effect(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    spec = registry.get("design_candidate_apply")
    assert registry.needs_approval(spec) and spec.approval == "once"
    browser.override["engineering_design_candidate_apply"] = {"ok": False, "code": "STALE_BASE", "effect_state": "no_change"}
    args = {"candidate_ref": candidate["candidate_ref"]}
    stale = run(registry, "candidate_apply", **args)
    assert not stale.ok and stale.data["error"]["code"] == "STALE_BASE" and stale.data["effect_state"] == "no_change"
    browser.override.pop("engineering_design_candidate_apply")
    applied = checked(run(registry, "candidate_apply", **args))
    assert applied["engine_context"]["engineRevision"] == 22
    assert applied["design_identity"]["role"] == "improvement"
    runtime._browser_session = "another-tab"
    count = len(browser.calls)
    assert run(registry, "candidate_apply", **args).data["error"]["code"] == "STALE_MODEL"
    assert len(browser.calls) == count


def test_corrupt_snapshot_never_stored_or_analyzed(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    valid = browser("engineering_design_snapshot", {})
    browser.override["engineering_design_snapshot"] = {**valid, "snapshot_sha256": "a" * 64}
    result = run(registry, "snapshot", model_ref=_bind_model("p", BrowserIdentity.model_validate(IDENTITY)))
    assert result.data["error"]["code"] == "INVALID_HOST_RESPONSE"
    assert not runtime.state.database.list_artifacts("p")


def test_forward_design_starts_from_an_empty_base_and_creates_a_new_model(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    new_base = checked(run(registry, "new_base", name="Concept UAV"))
    assert new_base["source"] == "blank" and new_base["geometry_count"] == 0
    assert new_base["geometry_types"] == ["WING", "FUSELAGE", "POD"]
    # The tab's live model is never read on this path.
    assert [api for api, _ in browser.calls] == ["engineering_design_blank_base"]
    candidate = checked(run(registry, "candidate_create", base_ref=new_base["base_ref"], operations=OPS, label="Concept v1"))
    assert candidate["geometry_count"] == 1
    applied = checked(run(registry, "candidate_apply", candidate_ref=candidate["candidate_ref"]))
    assert applied["replaced_live_model"] is True and applied["source"] == "blank"
    assert browser.calls[-1][0] == "engineering_design_candidate_apply_new_model"


def test_new_base_rejects_a_host_that_returns_geometry(fixture):
    runtime, browser, _ = fixture
    browser.override["engineering_design_blank_base"] = {
        **encoded(b"blank-base"), "geometry_count": 1, "geometry_types": ["WING"]}
    result = run(tools(runtime), "new_base", name="Not empty")
    assert result.data["error"]["code"] == "INVALID_HOST_RESPONSE"


def test_every_candidate_is_archived_in_the_workspace(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    assert browser.archived, "creating a candidate must also write it to the workspace"
    path, digest = browser.archived[-1]
    assert path.startswith("candidates/") and path.endswith(".vsp3")
    assert digest == candidate["snapshot_sha256"]
    assert candidate["archived_path"] == path


@pytest.mark.parametrize("reply,code,effect", [
    ({"ok": False, "code": "FILE_EXISTS", "message": "exists", "effect_state": "no_change"},
     "FILE_EXISTS", "no_change"),
    ({"ok": False, "code": "DURABLE_DIGEST_MISMATCH", "effect_state": "unknown", "durability_status": "mismatch",
      "durable_sha256": "a" * 64, "message": "Wrong bytes"}, "DURABLE_DIGEST_MISMATCH", "unknown"),
    ({"ok": True, "effect_state": "committed"}, "BROWSER_PROTOCOL_ERROR", "unknown"),
    (None, "BROWSER_PROTOCOL_ERROR", "unknown"),
])
def test_unverified_archive_is_not_reported_as_saved_and_does_not_lose_the_candidate(fixture, reply, code, effect):
    runtime, browser, _ = fixture
    browser.override["agent_workspace_write_bytes"] = reply
    candidate = make_candidate(tools(runtime))
    assert candidate["candidate_ref"] and runtime.state.artifacts.read_bytes(candidate["snapshot_sha256"]) == b"candidate"
    assert candidate["archive_error"] and "archived_path" not in candidate
    assert candidate["archive_failure"]["code"] == code
    assert candidate["archive_failure"]["effect_state"] == effect
    if code == "FILE_EXISTS":
        assert "different path" in candidate["archive_hint"] and "identical" not in str(candidate)
    else:
        assert "Reload" in candidate["archive_hint"]


def test_component_edit_builds_a_new_version_with_lineage(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-v2"), "geometry_count": 1, "readback": [
            {"kind": "set_parameter", "geometry_id": "g", "parameters": [
                {"parameter_ref": "span", "name": "TotalSpan", "previous": 9.0, "actual": 10.0}]}]}
    edited = checked(run(registry, "component_edit", candidate_ref=candidate["candidate_ref"],
                         label="v2", operations=[{
                             "kind": "set_parameter", "target": {"geometry_id": "g"},
                             "parameter": {"name": "TotalSpan", "group": "WingGeom"}, "value": 10}]))
    assert edited["derived_from"] == candidate["candidate_ref"]
    assert edited["base_ref"] == candidate["base_ref"]
    assert edited["candidate_ref"] != candidate["candidate_ref"]
    assert edited["readback"][0]["parameters"][0]["actual"] == 10.0
    assert edited["archived_path"].startswith("candidates/")
    # The edit used the candidate's own bytes as the base, not the original base snapshot.
    call = [args for api, args in browser.calls if api == "engineering_design_candidate_create"][-1]
    assert call["snapshot_sha256"] == candidate["snapshot_sha256"]


def test_component_edit_refuses_a_no_op(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate"), "geometry_count": 1, "readback": [
            {"kind": "set_parameter", "geometry_id": "g", "parameters": [
                {"parameter_ref": "span", "name": "TotalSpan", "previous": 9.0, "actual": 9.0}]}]}
    result = run(registry, "component_edit", candidate_ref=candidate["candidate_ref"],
                 operations=[{"kind": "set_parameter", "target": {"geometry_id": "g"},
                              "parameter": {"name": "TotalSpan"}, "value": 9}])
    assert result.ok and result.data["no_change"] is True
    assert result.data["no_new_version"] is True and result.data["changed"] is False
    assert result.data["candidate_ref"] == candidate["candidate_ref"]
    assert "no new version" in result.summary


def test_component_edit_reports_final_drift_like_create(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-v2-drift"), "geometry_count": 1,
        "totals": [{"id": "g", "name": "Wing", "totals": {"TotalSpan": 9.0}}],
        "changed_after_write": [{"name": "Sweep", "requested": 10.0, "effective": 8.0}],
        "readback": [{"kind": "set_parameter", "geometry_id": "g", "section_id": "station",
                      "resolved_section": {"surface_index": 0, "section_index": 1},
                      "section_resolution": "explicit", "parameters": [
                          {"parameter_ref": "sweep", "name": "Sweep", "previous": 6.0,
                           "requested": 10.0, "actual": 10.0}]}],
    }
    edited = checked(run(registry, "component_edit", candidate_ref=candidate["candidate_ref"],
                         operations=[{"kind": "set_parameter", "target": {"geometry_id": "g"},
                                      "section": {"surface_index": 0, "section_index": 1},
                                      "parameter": {"name": "Sweep", "group": "XSec"}, "value": 10}]))
    assert edited["changed"] is True
    assert edited["totals"] == [{"id": "g", "name": "Wing", "totals": {"TotalSpan": 9.0}}]
    assert edited["changed_after_write"] == [{"name": "Sweep", "requested": 10.0, "effective": 8.0}]
    assert "rewrote these" in edited["changed_hint"]


def test_section_operations_are_accepted_and_verified(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-sections"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"},
            {"kind": "add_section", "geometry_id": "g", "section_id": "x2"},
            {"kind": "delete_section", "geometry_id": "g", "section_id": "x2"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "add_section", "target": {"geometry_id": "g"}},
        {"kind": "delete_section", "target": {"geometry_id": "g"}, "section": {"surface_index": 0, "section_index": 1}},
    ])
    assert result.ok, result
    kinds = [item["kind"] for item in result.data["readback"]]
    assert kinds == ["add_geometry", "add_section", "delete_section"]


def test_section_operation_readback_must_not_carry_parameters(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-bad"), "geometry_count": 1, "readback": [
            {"kind": "add_section", "geometry_id": "g", "section_id": "x2",
             "parameters": [{"parameter_ref": "span", "name": "TotalSpan", "previous": 1, "actual": 2}]}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"],
                 operations=[{"kind": "add_section", "target": {"geometry_id": "g"}}])
    assert not result.ok and result.data["error"]["code"] == "INVALID_HOST_RESPONSE"


def test_topology_operations_change_names_and_count(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-topology"), "geometry_count": 0, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"},
            {"kind": "rename_geometry", "geometry_id": "g", "name": "WingMain"},
            {"kind": "delete_geometry", "geometry_id": "old"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "rename_geometry", "target": {"geometry_id": "g"}, "name": "WingMain"},
        {"kind": "delete_geometry", "target": {"geometry_id": "old"}},
    ])
    assert result.ok, result
    assert result.data["geometry_count"] == 0
    assert [item["kind"] for item in result.data["readback"]][-2:] == ["rename_geometry", "delete_geometry"]


def test_rename_readback_must_match_the_requested_name(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-rename"), "geometry_count": 0, "readback": [
            {"kind": "rename_geometry", "geometry_id": "g", "name": "SomethingElse"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"],
                 operations=[{"kind": "rename_geometry", "target": {"geometry_id": "g"}, "name": "WingMain"}])
    assert not result.ok and result.data["error"]["code"] == "INVALID_HOST_RESPONSE"


def test_control_surface_operations_are_verified(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-cs"), "geometry_count": 0, "readback": [
            {"kind": "vspaero_auto_group"},
            {"kind": "vspaero_group_name"},
            {"kind": "vspaero_add_all"},
            {"kind": "vspaero_ref_wing", "geometry_id": "wing"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "vspaero_auto_group"},
        {"kind": "vspaero_group_name", "index": 0, "name": "elevator"},
        {"kind": "vspaero_add_all", "index": 0},
        {"kind": "vspaero_ref_wing", "target": {"geometry_id": "wing"}}])
    assert result.ok, result
    assert [item["kind"] for item in result.data["readback"]] == [
        "vspaero_auto_group", "vspaero_group_name", "vspaero_add_all", "vspaero_ref_wing"]


def test_ref_wing_readback_must_name_the_requested_geometry(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-cs2"), "geometry_count": 0, "readback": [
            {"kind": "vspaero_ref_wing", "geometry_id": "other"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "vspaero_ref_wing", "target": {"geometry_id": "wing"}}])
    assert not result.ok and result.data["error"]["code"] == "INVALID_HOST_RESPONSE"


def test_analysis_settings_accept_the_native_bref_cref_spelling():
    from app.agent3.design.analysis_tool import NativeOptions
    mapped = NativeOptions(analysis='vspaero_sweep', settings={"Sref": 27.9, "bref": 9.96, "cref": 3.0}).settings
    assert mapped == {"Sref": 27.9, "bref": 9.96, "cref": 3.0, "RefFlag": 0}


def test_targets_may_be_addressed_by_name(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-by-name"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g1"},
            {"kind": "set_parameter", "geometry_id": "g1", "parameters": [
                {"parameter_ref": "span", "name": "TotalSpan", "previous": 9.0, "actual": 10.0}]}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "set_parameter", "target": {"name": "Wing"}, "parameter": {"name": "TotalSpan"}, "value": 10}])
    assert result.ok, result
    sent = [args for api, args in browser.calls if api == "engineering_design_candidate_create"][-1]
    assert sent["operations"][1]["target"] == {"name": "Wing"}


def test_tree_listing_can_carry_per_part_drivers(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"], "geometries": [
            {"id": "g", "type": "WING", "name": "Wing", "parent": None, "origin": [0, 0, 0],
             "drivers": [{"id": "p", "name": "Root_Chord", "group": "XSec", "groupName": "XSec",
                          "container": "x", "active": True, "type": 0, "lower": 0.1, "upper": 20, "value": 3}]}],
        "analysis_settings": None, "total": 1, "next_offset": None}
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"], geometry_id=None,
                 section=None, parameter_query=None, parameter_names=None, offset=0, limit=20)
    assert result.ok, result
    assert result.data["geometries"][0]["drivers"][0]["name"] == "Root_Chord"


def test_a_stray_artifact_ref_is_ignored():
    from app.agent3.design_tools import InspectCandidate
    parsed = InspectCandidate.model_validate({"candidate_ref": "c", "artifact_ref": "c"})
    assert parsed.candidate_ref == "c" and parsed.artifact_ref == "c"


def test_a_detached_part_is_flagged_in_the_tree(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"], "geometries": [
            {"id": "w", "type": "WING", "name": "Wing", "parent": None, "origin": [9, 0, 0], "detached": True}],
        "analysis_settings": None, "total": 1, "next_offset": None}
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"],
                 geometry_id=None, section=None, parameter_query=None, parameter_names=None, offset=0, limit=20)
    assert result.ok, result
    assert result.data["geometries"][0]["detached"] is True


def test_build_does_not_accept_a_live_model_write_receipt(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-live"), "geometry_count": 1, "live_model": True,
        "live_path": "/work/F16_Concept/v1.vsp3", "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"],
                 operations=[{"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"}])
    assert not result.ok, result
    assert result.data["error"]["code"] == "INVALID_HOST_RESPONSE"
    assert not browser.archived
    sent = next(args for api, args in browser.calls if api == "engineering_design_candidate_create")
    assert "model_ref" not in sent


def test_a_batch_read_returns_every_part_in_one_call(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    part = {"geometry": {"id": "w", "type": "WING", "name": "Wing", "parent": None, "origin": [0.7, 0, 0]},
            "surfaces": [{"id": "s0", "xsecs": ["x1"]}],
            "drivers": [{"id": "p", "name": "TotalSpan", "group": "WingGeom", "groupName": "WingGeom",
                         "container": "w", "active": True, "type": 0, "lower": 0, "upper": 100, "value": 2.5}],
            "bbox": {"min": [0, -1.25, 0], "max": [2.2, 1.25, 0.1]}}
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"], "parts": [part], "total": 1, "next_offset": None}
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"], geometry_ids=["w"])
    assert result.ok, result
    assert result.data["parts"][0]["geometry"]["name"] == "Wing"
    assert result.data["parts"][0]["drivers"][0]["value"] == 2.5
    assert result.data["parts"][0]["bbox"]["max"][1] == 1.25


def test_candidate_list_paginates_without_hiding_older_candidates(fixture):
    runtime, _, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    first = checked(run(registry, "candidate_list", limit=1, offset=0))
    assert first["returned_count"] == 1 and first["candidates"][0]["candidate_ref"] == candidate["candidate_ref"]
    assert first["next_offset"] is None and first["total"] >= 1
    empty = checked(run(registry, "candidate_list", limit=1, offset=99))
    assert empty["returned_count"] == 0 and empty["candidates"] == [] and empty["next_offset"] is None


def test_candidate_list_and_compare_mark_baseline_and_improvement_roles(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    frozen = runtime.state.database.get_artifact(base["base_ref"])
    frozen.metadata["geometry_count"] = 1
    runtime.state.database.save_artifact(frozen)
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-derived-role"), "geometry_count": 1,
        "readback": [{"kind": "set_parameter", "geometry_id": "g",
                      "parameters": [{"parameter_ref": "span", "name": "TotalSpan",
                                      "previous": 9.0, "actual": 10.0}]}]}
    candidate = checked(run(registry, "candidate_create", base_ref=base["base_ref"],
                            operations=[{"kind": "set_parameter", "target": {"geometry_id": "g"},
                                         "parameter": {"name": "TotalSpan"}, "value": 10}]))
    listed = checked(run(registry, "candidate_list"))
    roles = {item["candidate_ref"]: item["role"] for item in listed["candidates"]}
    assert roles[candidate["candidate_ref"]] == "improvement"
    browser.override["engineering_design_candidate_inspect"] = lambda args: {
        "snapshot_sha256": args["snapshot_sha256"],
        "geometries": [{"id": "g", "type": "WING", "name": "Wing", "drivers": []}],
        "total": 1, "next_offset": None}
    compared = checked(run(registry, "candidate_compare", candidate_a=base["base_ref"],
                           candidate_b=candidate["candidate_ref"]))
    assert compared["roles"] == {"a": "baseline", "b": "improvement"}
    assert compared["baseline_candidate"] == base["base_ref"]
    assert compared["baseline_note"] is None


def test_a_duplicate_parameter_name_is_returned_with_its_ambiguity(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    def parm(pid, group):
        return {"id": pid, "name": "Sweep", "group": group, "groupName": group, "container": pid,
                "active": True, "type": 0, "lower": -180, "upper": 180, "value": 15.0}
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"],
        "geometry": {"id": "w", "type": "WING", "name": "Wing", "parent": None, "origin": [0.7, 0, 0]},
        "surfaces": [{"id": "s", "xsecs": ["x1", "x2"]}], "section_id": None,
        "parameters": [parm("p1", "XSec_1"), parm("p2", "XSec_2")], "total": 2, "next_offset": None,
        "ambiguous_parameter_names": ["Sweep"], "unmatched_parameter_names": ["NoSuch"],
    }
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"],
                 geometry_id="w", parameter_names=["Sweep", "NoSuch"])
    assert result.ok, result
    assert [(p["id"], p["groupName"]) for p in result.data["parameters"]] == [("p1", "XSec_1"), ("p2", "XSec_2")]
    assert result.data["ambiguous_parameter_names"] == ["Sweep"]
    assert result.data["unmatched_parameter_names"] == ["NoSuch"]


def test_a_batch_read_reports_missing_ids_without_failing(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"], "parts": [], "total": 0, "next_offset": None}
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"], geometry_ids=["w"])
    assert result.ok, result
    assert result.data["missing"] == ["w"]


def test_a_batch_read_rejects_parts_that_were_not_asked_for(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"],
        "parts": [{"geometry": {"id": "other", "type": "WING", "name": "Other"}, "surfaces": [{"id": "s", "xsecs": ["x"]}]}],
        "total": 1, "next_offset": None}
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"], geometry_ids=["w"])
    assert not result.ok and result.data["error"]["code"] == "INVALID_HOST_RESPONSE"


def test_a_section_group_expects_a_section_in_the_readback(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-section-group"), "geometry_count": 1, "readback": [
            {"kind": "set_parameter", "geometry_id": "w", "section_id": "x1", "parameters": [
                {"parameter_ref": "span", "name": "Span", "previous": 1.0, "actual": 1.25,
                 "requested": 1.25, "recomputed": False}]}]}
    result = run(tools(runtime), "component_edit", candidate_ref=candidate["candidate_ref"],
                 operations=[{"kind": "set_parameter", "target": {"geometry_id": "w"},
                              "parameter": {"name": "Span", "group": "XSec_1"}, "value": 1.25}])
    assert result.ok, result


def test_float_noise_in_the_readback_is_not_a_host_error(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-noise"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"},
            {"kind": "set_parameter", "geometry_id": "g", "parameters": [
                {"parameter_ref": "area", "name": "TotalArea", "previous": 1.0,
                 "actual": 1.5999999999999994, "requested": 1.6, "recomputed": False}]}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": "TotalArea"}, "value": 1.6}])
    assert result.ok, result


def test_a_build_can_report_shape_warnings(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-fat"), "geometry_count": 1,
        "warnings": ["Fuselage: fineness ratio 2.2 (length 2.20 / max section 1.00) — sections are probably still at the default size"],
        "readback": [{"kind": "add_geometry", "ref": "body", "type": "FUSELAGE", "name": "Fuselage", "geometry_id": "f"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"],
                 operations=[{"kind": "add_geometry", "ref": "body", "type": "FUSELAGE", "name": "Fuselage"}])
    assert result.ok, result
    assert "fineness ratio 2.2" in result.data["warnings"][0]


@pytest.mark.parametrize("name", ["Taper", "Sweep", "Dihedral", "Root_Chord"])
def test_single_panel_resolution_receipt_is_accepted(fixture, name):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"single-panel"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "w"},
            {"kind": "set_parameter", "geometry_id": "w", "section_id": "x1",
             "resolved_section": {"surface_index": 0, "section_index": 1},
             "section_resolution": "single_wing_panel",
             "parameters": [{"parameter_ref": "p", "name": name, "previous": 1, "actual": 0.5}]}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": name}, "value": 0.5}])
    assert result.ok, result
    assert result.data["readback"][1]["resolved_section"]["section_index"] == 1


@pytest.mark.parametrize("name,section", [("Length", None), ("Sweep", {"surface_index": 0, "section_index": 0})])
def test_host_cannot_infer_arbitrary_parameters_or_replace_explicit_section(fixture, name, section):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"bad-inference"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "w"},
            {"kind": "set_parameter", "geometry_id": "w", "section_id": "x1",
             "resolved_section": {"surface_index": 0, "section_index": 1},
             "section_resolution": "single_wing_panel",
             "parameters": [{"parameter_ref": "p", "name": name, "previous": 1, "actual": 0.5}]}]}
    op = {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": name}, "value": 0.5}
    if section is not None:
        op["section"] = section
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"}, op])
    assert not result.ok and result.data["error"]["code"] == "INVALID_HOST_RESPONSE"


def test_a_ghost_panel_redirect_receipt_is_accepted(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"ghost-redirect"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"},
            {"kind": "set_parameter", "geometry_id": "g", "section_id": "x1",
             "resolved_section": {"surface_index": 0, "section_index": 1},
             "section_resolution": "ghost_panel_redirect",
             "parameters": [{"parameter_ref": "p", "name": "Root_Chord", "previous": 1.0, "actual": 1.2,
                             "requested": 1.2, "recomputed": False}]}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "set_parameter", "target": {"ref": "wing"},
         "section": {"surface_index": 0, "section_index": 0},
         "parameter": {"name": "Root_Chord"}, "value": 1.2}])
    assert result.ok, result
    assert result.data["readback"][1]["section_resolution"] == "ghost_panel_redirect"


def test_a_section_shape_change_is_accepted(fixture):
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-shape"), "geometry_count": 1, "readback": [
            {"kind": "set_section_shape", "geometry_id": "f", "section_id": "x2"}]}
    result = run(tools(runtime), "component_edit", candidate_ref=candidate["candidate_ref"],
                 operations=[{"kind": "set_section_shape", "target": {"geometry_id": "f"},
                              "section": {"surface_index": 0, "section_index": 2}, "shape": 2}])
    assert result.ok, result


def test_a_build_can_report_the_measured_planform(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-planform"), "geometry_count": 1,
        "planform": [{"id": "g", "name": "MainWing", "span": 2.5, "rootChord": 1.208,
                      "tipChord": 0.072, "leSweep": 55.0, "teSweep": 27.5, "shape": "swept"}],
        "warnings": ["MainWing: as built this is a SWEPT wing, not a delta"],
        "totals": [{"id": "g", "name": "MainWing", "totals": {"TotalSpan": 2.5, "TotalArea": 1.5, "TotalAR": 4.17}}],
        "readback": [{"kind": "add_geometry", "ref": "w", "type": "WING", "name": "MainWing", "geometry_id": "g"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"],
                 operations=[{"kind": "add_geometry", "ref": "w", "type": "WING", "name": "MainWing"}])
    assert result.ok, result
    assert result.data["planform"][0]["shape"] == "swept"
    assert result.data["planform"][0]["teSweep"] == 27.5
    assert result.data["totals"] == [{"id": "g", "name": "MainWing",
                                      "totals": {"TotalSpan": 2.5, "TotalArea": 1.5, "TotalAR": 4.17}}]


def test_a_planform_shape_must_be_a_known_value(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-bad-planform"), "geometry_count": 1,
        "planform": [{"id": "g", "name": "MainWing", "span": 2.5, "rootChord": 1.2,
                      "tipChord": 0.1, "leSweep": 55, "teSweep": 27, "shape": "triangle-ish"}],
        "readback": [{"kind": "add_geometry", "ref": "w", "type": "WING", "name": "MainWing", "geometry_id": "g"}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"],
                 operations=[{"kind": "add_geometry", "ref": "w", "type": "WING", "name": "MainWing"}])
    assert not result.ok and result.data["error"]["code"] == "INVALID_HOST_RESPONSE"


def test_two_candidates_can_be_compared_numerically(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    second = make_candidate(registry)
    # The fixture returns identical bytes for both builds, so hand out the area by call
    # order: comparison reads A then B.
    values = iter([1.6, 1.76])

    def inspect(args):
        return {"snapshot_sha256": args["snapshot_sha256"],
                "geometries": [{"id": "w", "type": "WING", "name": "Wing",
                                "drivers": [{"id": "p", "name": "TotalArea", "group": "WingGeom",
                                             "groupName": "WingGeom", "container": "g", "active": True,
                                             "type": 0, "lower": 0, "upper": 10, "value": next(values)}]}],
                "total": 1, "next_offset": None}

    browser.override["engineering_design_candidate_inspect"] = inspect
    result = run(registry, "candidate_compare", candidate_a=candidate["candidate_ref"],
                 candidate_b=second["candidate_ref"], parameter_names=["TotalArea"])
    assert result.ok, result
    change = result.data["geometry"][0]["parameters"]["TotalArea"]
    assert change["a"] == 1.6 and change["b"] == 1.76
    assert change["percent"] == 10.0


def test_comparison_does_not_collapse_same_named_parts(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    a, b = make_candidate(registry), make_candidate(registry)

    def inspect(args):
        digest = args["snapshot_sha256"]
        areas = (3.0, 7.0) if digest == a["snapshot_sha256"] else (5.0, 7.0)
        parts = []
        for index, area in enumerate(areas, 1):
            parts.append({"id": f"w{index}", "type": "WING", "name": "Twin", "parent": None,
                          "drivers": [{"id": f"p{index}", "name": "TotalArea", "group": "WingGeom",
                                       "groupName": "WingGeom", "container": f"w{index}", "active": True,
                                       "type": 0, "lower": 0, "upper": 100, "value": area}]})
        return {"snapshot_sha256": digest, "geometries": parts, "total": 2, "next_offset": None}

    browser.override["engineering_design_candidate_inspect"] = inspect
    result = run(registry, "candidate_compare", candidate_a=a["candidate_ref"], candidate_b=b["candidate_ref"],
                 parameter_names=["TotalArea"])
    assert result.ok, result
    assert result.data["geometry_seen"] == {"a": 2, "b": 2, "matched": 2}
    assert result.data["geometry_complete"] is True
    assert len(result.data["geometry"]) == 1
    change = result.data["geometry"][0]
    assert (change["geometry_id"], change["geometry"], change["status"]) == ("w1", "Twin", "changed")
    assert change["parameters"]["TotalArea"] == {"a": 3.0, "b": 5.0, "delta": 2.0, "percent": 66.667}


def test_comparison_labels_duplicate_parameter_matches(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    a, b = make_candidate(registry), make_candidate(registry)

    def inspect(args):
        digest = args["snapshot_sha256"]
        values = (10.0, 12.0) if digest == a["snapshot_sha256"] else (12.0, 14.0)
        drivers = [{"id": f"p{index}", "name": "Sweep", "group": f"XSec_{index}", "groupName": "XSec",
                    "container": "w", "active": True, "type": 0, "lower": -180, "upper": 180, "value": value}
                   for index, value in enumerate(values, 1)]
        return {"snapshot_sha256": digest,
                "geometries": [{"id": "w", "type": "WING", "name": "Wing", "drivers": drivers}],
                "total": 1, "next_offset": None}

    browser.override["engineering_design_candidate_inspect"] = inspect
    result = run(registry, "candidate_compare", candidate_a=a["candidate_ref"], candidate_b=b["candidate_ref"],
                 parameter_names=["Sweep"])
    assert result.ok, result
    changes = result.data["geometry"][0]["parameters"]
    assert changes == {
        "Sweep [XSec_1]": {"a": 10.0, "b": 12.0, "delta": 2.0, "percent": 20.0},
        "Sweep [XSec_2]": {"a": 12.0, "b": 14.0, "delta": 2.0, "percent": 16.667},
    }


def test_comparison_refuses_to_hide_an_unread_page(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    a, b = make_candidate(registry), make_candidate(registry)

    def inspect(args):
        return {"snapshot_sha256": args["snapshot_sha256"],
                "geometries": [{"id": "w1", "type": "WING", "name": "Twin", "drivers": []}],
                "total": 60, "next_offset": 50}

    browser.override["engineering_design_candidate_inspect"] = inspect
    result = run(registry, "candidate_compare", candidate_a=a["candidate_ref"], candidate_b=b["candidate_ref"])
    assert result.ok, result
    assert result.data["geometry_complete"] is False
    assert result.data["geometry_seen"] == {"a": 1, "b": 1, "matched": 1}


def test_a_comparison_without_a_sweep_says_so(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidate = make_candidate(registry)
    second = make_candidate(registry)
    browser.override["engineering_design_candidate_inspect"] = lambda args: {
        "snapshot_sha256": args["snapshot_sha256"],
        "geometries": [{"id": "w", "type": "WING", "name": "Wing", "drivers": []}],
        "total": 1, "next_offset": None}
    result = run(registry, "candidate_compare", candidate_a=candidate["candidate_ref"],
                 candidate_b=second["candidate_ref"])
    assert result.ok, result
    assert result.data["aero"] is None and "recorded sweep" in result.data["aero_note"]


@pytest.mark.parametrize("mismatch", [None, "mach", "reynolds", "beta", "sref", "xcg", "solver", "unconverged"])
def test_comparison_uses_explicit_snapshot_bound_sweeps(fixture, mismatch):
    from app.agent3.isolated_jobs import PROVENANCE
    from app.domain.schemas import Task

    runtime, browser, _ = fixture
    registry = tools(runtime)
    candidates = [make_candidate(registry), make_candidate(registry)]
    state = runtime.state
    for index, candidate in enumerate(candidates):
        run_id = f"run{index}"
        inputs = {"snapshot_sha256": candidate["snapshot_sha256"], "solver_build": "b" * 64}
        reference = {"sref": 1.6, "bref": 2.5, "cref": .85, "xcg": 0, "ycg": 0, "zcg": 0}
        cases = [{"alpha": alpha, "cl": .1 * alpha + .025 * index, "cd": .02, "ld": 5 * alpha + 1.25 * index,
                  "mach": .2, "beta": 0, "reynolds": 1e6, "converged": True} for alpha in (0, 2, 4)]
        if index == 1:
            if mismatch in ("mach", "beta", "reynolds"):
                for row in cases:
                    row[mismatch] *= 2
                    if not row[mismatch]:
                        row[mismatch] = 1
            elif mismatch in ("sref", "xcg"):
                reference[mismatch] += 1
            elif mismatch == "solver":
                inputs["solver_build"] = "c" * 64
            elif mismatch == "unconverged":
                cases[1]["converged"] = False
        record = {"mode": "sweep", "provenance": PROVENANCE, "inputs": inputs, "cases": cases,
                  "sweep_inputs": {"WakeNumIter": 15}, "reference": reference}
        state.database.save_task(Task(id=run_id, project_id="p", task_type=TaskType.isolated_vspaero,
                                      status=TaskStatus.succeeded, payload={"mode": "sweep", "inputs": inputs}))
        state.database.save_artifact(state.artifacts.create(
            artifact_id=f"aero{index}", project_id="p", artifact_type="aero_result",
            json_payload=record, metadata={"task_id": run_id, "mode": "sweep"}))
    browser.override["engineering_design_candidate_inspect"] = lambda args: {
        "snapshot_sha256": args["snapshot_sha256"],
        "geometries": [{"id": "w", "type": "WING", "name": "Wing", "drivers": []}],
        "total": 1, "next_offset": None}
    args = {"candidate_a": candidates[0]["candidate_ref"], "candidate_b": candidates[1]["candidate_ref"],
            "run_a": "run0", "run_b": "run1"}
    result = run(registry, "candidate_compare", **args, alpha=2)
    assert result.ok, result
    if mismatch:
        assert result.data["aero"] is None
        assert all(row["cases"] for row in result.data["aero_sources"])
        return
    assert result.data["aero"]["alpha"] == 2
    assert result.data["aero"]["fields"]["cl"]["a"] == .2
    matched = run(registry, "candidate_compare", **args, required_cl=.3).data["aero"]
    assert matched["alpha_by_candidate"] == pytest.approx([3, 2.75])
    assert matched["interpolation_range"] == {"axis": "cl", "a": [.2, .4], "b": [.225, .42500000000000004]}
    assert run(registry, "candidate_compare", **args, alpha=20).data["aero"] is None
    assert run(registry, "candidate_compare", **args).data["aero"]["alpha"] == 0
    reversed_args = {"candidate_a": args["candidate_b"], "candidate_b": args["candidate_a"], "run_a": "run1", "run_b": "run0"}
    assert run(registry, "candidate_compare", **reversed_args).data["aero"]["alpha"] == 0
    bad = run(registry, "candidate_compare", **dict(args, run_a="run1"), alpha=2)
    assert bad.data["error"]["code"] == "SWEEP_MISMATCH"


def test_a_group_operation_without_a_geometry_is_not_a_bad_receipt(fixture):
    """vspaero_auto_group has no geometry; '' must read as absent, not as an invalid id."""
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-group"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"},
            {"kind": "vspaero_auto_group", "geometry_id": "", "parameters": []}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "vspaero_auto_group"}])
    assert result.ok, result


@pytest.mark.parametrize("args,expected", [
    ({"value": 2.5}, None),
    ({"delta": -0.02}, None),
    ({"delta_percent": 5}, 5.0),
])
def test_a_parameter_can_be_set_absolutely_or_relatively(args, expected):
    op = SetParameter.model_validate({"kind": "set_parameter", "target": {"ref": "w"},
                                      "parameter": {"name": "TotalSpan"}, **args})
    assert op.delta_percent == expected


def test_a_relative_adjustment_needs_exactly_one_amount():
    with pytest.raises(ValueError):
        SetParameter.model_validate({"kind": "set_parameter", "target": {"ref": "w"},
                                     "parameter": {"name": "TotalSpan"}})
    with pytest.raises(ValueError):
        SetParameter.model_validate({"kind": "set_parameter", "target": {"ref": "w"},
                                     "parameter": {"name": "TotalSpan"}, "value": 2.5, "delta": 0.1})


def test_a_delta_write_is_not_checked_against_an_absolute_value(fixture):
    """The backend never sees the resolved absolute value, so it must not fail the receipt."""
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"candidate-delta"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"},
            {"kind": "set_parameter", "geometry_id": "g",
             "parameters": [{"parameter_ref": "p", "name": "TotalSpan", "previous": 2.5,
                             "actual": 2.625, "requested": 2.625, "recomputed": False}]}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": "TotalSpan"},
         "delta_percent": 5}])
    assert result.ok, result


def test_rebuilding_an_identical_candidate_is_refused(fixture):
    """A duplicate build adds a second identical wing; point at the existing candidate."""
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"same-geometry"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "MainWing", "geometry_id": "g"}]}
    operations = [{"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "MainWing"}]
    first = run(registry, "candidate_create", base_ref=base["base_ref"], operations=operations)
    assert first.ok, first
    again = run(registry, "candidate_create", base_ref=base["base_ref"], operations=operations)
    assert not again.ok
    assert again.data["error"]["code"] == "DUPLICATE_CANDIDATE"
    assert first.data["candidate_ref"][:8] in again.error


def test_a_single_part_read_can_include_the_bbox(fixture):
    """include=['bbox'] adds a field: the receipt must accept it or every such read fails."""
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"],
        "geometry": {"id": "w", "type": "WING", "name": "Wing"},
        "surfaces": [{"id": "s", "xsecs": ["x"]}],
        "parameters": [],
        "bbox": {"min": [0, -1, -1], "max": [3, 1, 1]},
        "total": 0, "next_offset": None}
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"],
                 geometry_id="w", include=["bbox"])
    assert result.ok, result
    assert result.data["bbox"]["max"] == [3, 1, 1]


def test_a_five_digit_airfoil_is_rejected_with_a_clear_reason(fixture):
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "set_airfoil", "target": {"ref": "wing"},
         "section": {"surface_index": 0, "section_index": 1}, "naca4": "23015"}])
    assert not result.ok
    assert "five-digit" in result.error
    assert [api for api, _ in browser.calls if api == "engineering_design_candidate_create"] == []


def test_a_part_without_cross_sections_is_not_a_bad_receipt(fixture):
    """POD and BodyOfRevolution parts have no XSec surfaces; a batch read must still pass."""
    runtime, browser, _ = fixture
    candidate = make_candidate(tools(runtime))
    browser.override["engineering_design_candidate_inspect"] = {
        "snapshot_sha256": candidate["snapshot_sha256"],
        "parts": [
            {"geometry": {"id": "w", "type": "WING", "name": "Wing"},
             "surfaces": [{"id": "s", "xsecs": ["x"]}]},
            {"geometry": {"id": "n", "type": "POD", "name": "Nacelle"},
             "surfaces": [], "bbox": {"min": [0, 0, 0], "max": [1, 1, 1]}}],
        "total": 2, "next_offset": None}
    result = run(tools(runtime), "candidate_inspect", candidate_ref=candidate["candidate_ref"],
                 geometry_ids=["w", "n"])
    assert result.ok, result
    assert result.data["parts"][1]["surfaces"] == []


def test_repeated_parameter_names_are_read_once():
    query = InspectCandidate.model_validate({"candidate_ref": "x", "geometry_id": "g",
                                             "parameter_names": ["Sweep", "sweep", "Span"]})
    assert query.parameter_names == ["Sweep", "Span"]


def test_a_sweep_reference_write_may_move_its_partner(fixture):
    """OpenVSP requires the two reference points to differ: one operation, two values."""
    runtime, browser, _ = fixture
    base = base_capture(tools(runtime))
    browser.override["engineering_design_candidate_create"] = {
        **encoded(b"sweep-pair"), "geometry_count": 1, "readback": [
            {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing", "geometry_id": "g"},
            {"kind": "set_parameter", "geometry_id": "g", "section_id": "x1",
             "resolved_section": {"surface_index": 0, "section_index": 1},
             "section_resolution": "explicit",
             "parameters": [
                 {"parameter_ref": "a", "name": "Sweep_Location", "previous": 0, "actual": 1,
                  "requested": 1, "recomputed": False},
                 {"parameter_ref": "b", "name": "Sec_Sweep_Location", "previous": 1, "actual": 0,
                  "requested": 0, "recomputed": False}]}]}
    result = run(tools(runtime), "candidate_create", base_ref=base["base_ref"], operations=[
        {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Wing"},
        {"kind": "set_parameter", "target": {"ref": "wing"},
         "section": {"surface_index": 0, "section_index": 1},
         "parameter": {"name": "Sweep_Location"}, "value": 1}])
    assert result.ok, result
    assert len(result.data["readback"][1]["parameters"]) == 2


def test_the_analysis_names_the_comparison_that_advances_the_round():
    """A finished sweep must point at the lineage comparison, or a round stalls."""
    import inspect as pyinspect
    from app.agent3.engineering.analysis import AnalysisTools
    source = pyinspect.getsource(AnalysisTools.get_run)
    assert "compare_with" in source and "derived_from" in source
    assert "design_candidate_compare(candidate_a=" in source


def test_candidate_reference_check_compares_requested_values_to_stored_totals():
    item = SimpleNamespace(metadata={"totals": [
        {"id": "wing", "name": "Wing", "totals": {"TotalArea": 78.0, "TotalSpan": 40.0, "TotalChord": 2.2}},
    ]})
    matched = reference_check(item, {"Sref": 78, "bref": 40, "cref": 2.2})
    assert matched["matches"] is True and matched["matched_geometry"]["geometry_id"] == "wing"
    mismatched = reference_check(item, {"Sref": 100})
    assert mismatched["matches"] is False and mismatched["requested"] == {"Sref": 100}
    assert reference_check(item, {}) is None
    partial = SimpleNamespace(metadata={"totals": [{"id": "wing", "name": "Wing", "totals": {"TotalArea": 78.0}}]})
    insufficient = reference_check(partial, {"Sref": 78, "bref": 40})
    assert insufficient["matches"] is None and insufficient["status"] == "insufficient"
    assert insufficient["missing_fields"] == ["bref"]


def test_inspection_receipt_accepts_all_native_analysis_settings():
    settings = [{"id": f"p{i}", "name": f"Key{i}", "group": "VSPAERO", "groupName": "VSPAERO",
                 "container": "c", "active": True, "type": 0, "lower": None, "upper": None, "value": float(i)}
                for i in range(13)]
    receipt = InspectionReceipt(snapshot_sha256="a" * 64, total=0, analysis_settings=settings)
    assert len(receipt.analysis_settings) == 13


@pytest.mark.parametrize('field,value', [('eof', True), ('size', 1), ('data_base64', 'eA==')])
def test_chunked_snapshot_rejects_inconsistent_receipts(fixture, field, value):
    runtime, browser, _ = fixture
    data = b'x' * (1024 * 1024 + 1)
    browser.chunked = data
    browser.override['engineering_design_snapshot'] = lambda _: {
        'identity': IDENTITY, 'context': CONTEXT, 'model_name': 'large.vsp3',
        'geometry_count': 0, 'geometry_types': ['WING'],
        'snapshot_sha256': hashlib.sha256(data).hexdigest(), 'snapshot_size': len(data),
    }
    browser.override['engineering_design_snapshot_read'] = lambda _: {
        'data_base64': base64.b64encode(data[:1024 * 1024]).decode(),
        'eof': False, 'size': len(data), field: value,
    }
    registry = tools(runtime)
    result = registry.execute(ToolCall(id='bad-chunk', name='design_snapshot', arguments={'model_ref': _bind_model('p', BrowserIdentity.model_validate(IDENTITY))}), 'thread')
    assert not result.ok
    assert not runtime.state.database.list_artifacts('p')


def test_native_analysis_product_transport_is_hash_checked_before_persistence(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    browser.override['engineering_design_native_analysis'] = {
        'snapshot_sha256': encoded(b'base')['snapshot_sha256'], 'analysis': 'export_cad', 'native_analysis': 'DegenGeom',
        'effective_inputs': {'Set': 0}, 'results': None, 'products': [
            {'name': 'model.stl', **encoded(b'native-stl'), 'snapshot_size': 10}], 'warnings': []}
    args = {'snapshot_ref': base['base_ref'], 'options': {'analysis': 'export_cad', 'export_format': 'stl'}}
    result = checked(registry.execute(ToolCall(name='vsp_analyze', arguments=args), 'thread'))
    product = result['products'][0]
    stored = runtime.state.database.get_artifact(product['artifact_ref'])
    assert product['name'] == 'model.stl'
    assert stored.metadata['source_ref'] == base['base_ref']
    assert runtime.state.artifacts.read_bytes(stored.content_hash) == b'native-stl'
    browser.override['engineering_design_native_analysis']['products'][0]['snapshot_sha256'] = 'c'*64
    result = registry.execute(ToolCall(name='vsp_analyze', arguments=args), 'thread')
    assert not result.ok


def test_render_views_refuses_forged_image_dimensions(fixture):
    import struct
    import zlib
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind+data) & 0xffffffff)
    width = height = 512
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width,height,8,2,0,0,0)) + chunk(b'IDAT', zlib.compress((b'\0'+b'\xff\xff\xff'*width)*height)) + chunk(b'IEND', b'')
    browser.override['engineering_design_render_views'] = {
        'snapshot_sha256': encoded(b'base')['snapshot_sha256'], 'width': width, 'height': height,
        'bounds': {'min': [0,0,0], 'max': [1,2,3]}, 'grid_spacing': 1, 'length_unit': 'm',
        'image': {'name': 'engineering-views.png', **encoded(png), 'snapshot_size': len(png)}}
    args = {'snapshot_ref': base['base_ref'], 'annotations': {'length_unit': 'm'}}
    result = checked(registry.execute(ToolCall(name='vsp_render', arguments=args), 'thread'))
    assert result['width'] == 512
    browser.override['engineering_design_render_views']['width'] = 1024
    assert not registry.execute(ToolCall(name='vsp_render', arguments=args), 'thread').ok


def test_python_receipt_is_compact_and_full_output_is_retrievable(fixture):
    import json
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    geometries = [{'id': f'g{i}', 'name': '机翼' * 100, 'type': 'WING'} for i in range(20)]
    output = '源码诊断' * 10000
    browser.override['engineering_design_python'] = {
        **encoded(b'python-candidate'), 'geometry_count': len(geometries),
        'geometry_types': ['WING'], 'geometries': geometries,
        'stdout': output, 'value': 'detail' * 10000,
        'model_summary': {'geometries': geometries, 'vspaero': {'Sref': 1.5}},
    }
    data = checked(registry.execute(ToolCall(name='vsp_python', arguments={
        'snapshot_ref': base['base_ref'], 'code': 'pass'}), 'thread'))
    assert len(json.dumps(data, ensure_ascii=False).encode()) < 12000
    assert 'geometries' not in data['model_summary']
    artifact = runtime.state.database.get_artifact(data['python_evidence']['artifact_ref'])
    full = json.loads(runtime.state.artifacts.read_bytes(artifact.content_hash))
    assert full['stdout'] == output
    assert [{k: row[k] for k in ('id', 'name', 'type')} for row in full['geometries']] == geometries
    assert full['model_summary']['vspaero']['Sref'] == 1.5
    assert 'snapshot_base64' not in full


def test_edit_frozen_base_uses_the_native_build_and_readback(fixture):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    snapshot = browser('engineering_design_snapshot', {})
    browser.override['engineering_design_snapshot'] = {**snapshot, 'geometry_count': 1, 'geometry_types': ['WING']}
    live = browser('engineering_model_inspect', {})
    browser.override['engineering_model_inspect'] = {**live, 'geometries': [{
        'id': 'g', 'name': 'Wing', 'type': 'Wing', 'parentId': None, 'childIds': [], 'shown': True,
    }]}
    base = base_capture(registry)
    browser.override['engineering_design_candidate_create'] = {
        **encoded(b'first-edit'), 'geometry_count': 1, 'readback': [{
            'kind': 'set_parameter', 'geometry_id': 'g',
            'parameters': [{'parameter_ref': 'p', 'name': 'TotalArea', 'group': 'WingGeom',
                            'previous': 2.0, 'requested': 2.2, 'actual': 2.2}],
        }],
    }
    result = registry.execute(ToolCall(name='design_component_edit', arguments={
        'candidate_ref': base['base_ref'], 'operations': [{
            'kind': 'set_parameter', 'target': {'geometry_id': 'g'},
            'parameter': {'name': 'TotalArea', 'group': 'WingGeom'}, 'value': 2.2,
        }],
    }), 'thread')
    data = checked(result)
    assert data['base_ref'] == base['base_ref']
    assert data['readback'][0]['parameters'][0]['actual'] == 2.2


@pytest.mark.parametrize(('method', 'repair'), [
    ('SetBasisUnits', 'Enter geometry and mass in the declared units.'),
    ('SetVSPAERODefaults', 'using vk.configure_vspaero'),
])
def test_python_api_attribute_error_points_to_the_build_repair(fixture, method, repair):
    runtime, browser, _ = fixture
    registry = tools(runtime)
    base = base_capture(registry)
    browser.override['engineering_design_python'] = {
        'ok': False, 'code': 'ISOLATED_OPERATION_FAILED', 'effect_state': 'no_change',
        'message': f"AttributeError: module 'openvsp' has no attribute '{method}'",
        'solver_launches': 0,
    }
    result = registry.execute(ToolCall(name='vsp_python', arguments={
        'snapshot_ref': base['base_ref'], 'code': f'vsp.{method}()',
    }), 'thread')
    assert not result.ok and repair in result.data['error']['next_action']
    assert result.data['solver_launches'] == 0


def test_public_mass_edit_dispatch_and_frozen_reference_scoping(fixture, tmp_path):
    from app.agent3.model_tools import resolve_call
    from app.agent3.store import AgentStore
    from app.agent3.tools import ToolError
    from app.agent3.tools_impl import build_registry

    runtime, browser, _ = fixture
    runtime.store = AgentStore(tmp_path / 'agent.db')
    runtime._browser_binding = True
    registry = build_registry(runtime, 'p')
    snapshot = browser('engineering_design_snapshot', {})
    browser.override['engineering_design_snapshot'] = {**snapshot, 'geometry_count': 1, 'geometry_types': ['WING']}
    live = browser('engineering_model_inspect', {})
    browser.override['engineering_model_inspect'] = {**live, 'geometries': [
        {'id': 'g', 'name': 'Wing', 'type': 'Wing', 'parentId': None, 'childIds': [], 'shown': True},
    ]}
    base = base_capture(registry)
    kind = 'design_candidate_vsp3'
    for ref, project in [('custom-frozen-id', 'p'), ('foreign-frozen-id', 'other')]:
        artifact = runtime.state.artifacts.create(artifact_id=ref, project_id=project, artifact_type=kind, data=b'fixture')
        runtime.state.database.save_artifact(artifact)
        with pytest.raises(ToolError) as rejected:
            resolve_call(registry, ToolCall(name='vsp_inspect', arguments={
                'action': 'geometry', 'model_ref': ref, 'geometry_id': 'g',
            }))
        assert rejected.value.data['code'] == ('FROZEN_SNAPSHOT' if project == 'p' else 'DESIGN_NOT_FOUND')
    with pytest.raises(ToolError, match='only one inspection reference'):
        resolve_call(registry, ToolCall(name='vsp_inspect', arguments={
            'action': 'geometry', 'model_ref': 'live', 'candidate_ref': base['base_ref'], 'geometry_id': 'g',
        }))

    def readback(args):
        assert args['operations'][0]['properties'] == {'PointMass': 120.0}
        return {**encoded(b'mass edit'), 'geometry_count': 1, 'readback': [{
            'kind': 'set_mass_props', 'geometry_id': 'g', 'parameters': [
                {'parameter_ref': 'mass', 'name': 'PointMass', 'previous': 0.0, 'actual': 120.0},
            ],
        }]}

    browser.override['engineering_design_candidate_create'] = readback
    call = resolve_call(registry, ToolCall(name='vsp_design', arguments={
        'action': 'edit', 'candidate_ref': base['base_ref'], 'operations': [
            {'kind': 'set_mass_props', 'target': {'geometry_id': 'g'}, 'properties': {'PointMass': 120.0}},
        ],
    }))
    assert checked(registry.execute(call, 'thread'))['readback'][0]['parameters'][0]['actual'] == 120.0
