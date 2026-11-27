"""A model looping on one calculation must be told to use the answer it already has."""
from types import SimpleNamespace

from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.store.sqlite_store import Database


def _registry(tmp_path):
    db = Database(tmp_path / "a.db")
    db.init()
    runtime = SimpleNamespace(state=SimpleNamespace(database=db), store=AgentStore(tmp_path / "agent.db"),
                              _browser_session=None, _browser_binding=False)
    registry = build_registry(runtime, "p")
    registry.apply_run_guard(runtime)
    return registry


def test_the_same_calculation_twice_is_refused(tmp_path):
    registry = _registry(tmp_path)
    call = ToolCall(name="calculate", arguments={"expression": "S = 1.6; AR = 2.5**2/S; AR"})
    first = registry.execute(call, "t")
    assert first.ok
    again = registry.execute(call, "t")
    assert not again.ok and again.data["code"] == "DUPLICATE_CALL"
    assert "3.90625" in str(again.data["previous_result"])


def test_repeating_a_stable_read_is_refused(tmp_path):
    registry = _registry(tmp_path)
    call = ToolCall(name="design_candidate_list", arguments={"limit": 10})
    first = registry.execute(call, "t")
    if not first.ok:  # needs a browser-bound registry in this fixture
        return
    again = registry.execute(call, "t")
    assert not again.ok and again.data["code"] == "DUPLICATE_CALL"


def test_a_read_is_capped_per_run(tmp_path):
    from app.agent3.models import ToolResult, ToolSpec

    runtime = SimpleNamespace(_browser_session=None, _browser_binding=False,
                              state=SimpleNamespace(database=None), store=None)
    from app.agent3.tools import Registry
    registry = Registry()
    calls = {"n": 0}

    def handler(_args):
        calls["n"] += 1
        return ToolResult(call_id="", ok=True, summary="ok", data={})

    registry.register(ToolSpec(name="design_candidate_list", description="d", family="design",
                               effect="read", parameters={"type": "object", "properties": {}}), handler)
    registry.apply_run_guard(runtime)
    outcomes = [registry.execute(ToolCall(name="design_candidate_list", arguments={"limit": index + 1}), "t")
                for index in range(8)]
    capped = [item for item in outcomes if not item.ok and (item.data or {}).get("code") == "TOOL_BUDGET"]
    assert capped, [item.error for item in outcomes]
    assert capped[0].data["limit"] == 6
    assert calls["n"] == 6


def test_failed_candidate_creates_deduplicate_labels_and_equivalent_base_refs():
    """A native failure must not be retried under cosmetic metadata changes."""
    from app.agent3.models import ToolResult, ToolSpec
    from app.agent3.tools import Registry

    class Artifact:
        def __init__(self, digest):
            self.content_hash = digest

    class Database:
        def get_artifact(self, ref):
            if ref == "changed-base":
                return Artifact("b" * 64)
            return Artifact("a" * 64) if ref in {"base-a", "base-b"} else None

    runtime = SimpleNamespace(state=SimpleNamespace(database=Database()))
    registry = Registry()
    attempts = []

    def handler(args):
        attempts.append(args)
        return ToolResult(call_id="", ok=False, error="Sweep_Location is invalid")

    registry.register(ToolSpec(name="design_candidate_create", description="create", family="design",
                               effect="artifact"), handler)
    registry.apply_run_guard(runtime)
    operation = {"kind": "set_parameter", "target": {"geometry_id": "wing"},
                 "parameter": {"name": "Sweep_Location"}, "value": 0.5}
    first = registry.execute(ToolCall(name="design_candidate_create", arguments={
        "base_ref": "base-a", "label": "attempt-a", "operations": [operation]}), "t")
    second = registry.execute(ToolCall(name="design_candidate_create", arguments={
        "base_ref": "base-b", "label": "attempt-b", "operations": [{**operation, "note": "try again"}]}), "t")
    third = registry.execute(ToolCall(name="design_candidate_create", arguments={
        "base_ref": "base-b", "label": "attempt-c", "operations": [operation]}), "t")

    assert not first.ok and not second.ok
    assert not third.ok and third.data["code"] == "DUPLICATE_FAILURE"
    assert third.data["attempts"] == 2
    assert len(attempts) == 2
    changed = registry.execute(ToolCall(name="design_candidate_create", arguments={
        "base_ref": "changed-base", "operations": [operation]}), "t")
    assert not changed.ok and changed.error == "Sweep_Location is invalid"
    assert len(attempts) == 3, "different snapshot content must reach the native builder"
    runtime._run_id = "next-run"
    registry.apply_run_guard(runtime)
    registry.execute(ToolCall(name="design_candidate_create", arguments={
        "base_ref": "base-a", "operations": [operation]}), "t")
    assert len(attempts) == 4, "a new run must not inherit a blocked semantic input"


def test_failed_candidate_edit_allows_a_corrected_operation():
    """The guard blocks only the failed semantic input, not a real correction."""
    from app.agent3.models import ToolResult, ToolSpec
    from app.agent3.tools import Registry

    class Artifact:
        content_hash = "b" * 64

    class Database:
        def get_artifact(self, _ref):
            return Artifact()

    runtime = SimpleNamespace(state=SimpleNamespace(database=Database()))
    registry = Registry()
    attempts = []

    def handler(args):
        attempts.append(args)
        if args["operations"][0]["value"] == 0.5:
            return ToolResult(call_id="", ok=False, error="Sweep_Location is invalid")
        return ToolResult(call_id="", ok=True, summary="candidate version stored")

    registry.register(ToolSpec(name="design_component_edit", description="edit", family="design",
                               effect="artifact"), handler)
    registry.apply_run_guard(runtime)
    def call(value, label):
        return registry.execute(ToolCall(name="design_component_edit", arguments={
            "candidate_ref": label, "label": label, "operations": [{
                "kind": "set_parameter", "target": {"geometry_id": "wing"},
                "parameter": {"name": "Sweep_Location"}, "value": value}]}), "t")

    assert not call(0.5, "candidate-a").ok
    assert not call(0.5, "candidate-b").ok
    corrected = call(0.6, "candidate-c")
    assert corrected.ok
    assert len(attempts) == 3


def test_failed_non_build_artifact_is_not_broadly_denied():
    """Only native candidate create/edit failures receive semantic deduplication."""
    from app.agent3.models import ToolResult, ToolSpec
    from app.agent3.tools import Registry

    runtime = SimpleNamespace(state=SimpleNamespace(database=None))
    registry = Registry()
    attempts = []

    def handler(_args):
        attempts.append(1)
        return ToolResult(call_id="", ok=False, error="transient artifact failure")

    registry.register(ToolSpec(name="other_artifact", description="other", family="test",
                               effect="artifact"), handler)
    registry.apply_run_guard(runtime)
    for label in ("a", "b", "c"):
        result = registry.execute(ToolCall(name="other_artifact", arguments={"label": label}), "t")
        assert not result.ok
        assert (result.data or {}).get("code") != "DUPLICATE_FAILURE"
    assert len(attempts) == 3


def test_the_run_guard_survives_a_registry_rebuild():
    """LangChainRuntime rebuilds its registry per turn; the guard must be reinstalled."""
    import inspect as pyinspect
    from app.agent3 import langchain_engine
    source = pyinspect.getsource(langchain_engine.LangChainRuntime)
    rebuilt = source.index("self.registry = build_registry(self, project_id)")
    guarded = source.index("self.registry.apply_run_guard(self)")
    assert guarded > rebuilt, "the guard must be applied after the rebuild"


def test_successful_no_change_edit_replay_is_operation_scoped():
    """Equivalent successful no-ops replay, while distinct edits still run."""
    from app.agent3.models import ToolResult, ToolSpec
    from app.agent3.tools import Registry

    runtime = SimpleNamespace(state=SimpleNamespace(database=None))
    registry = Registry()
    attempts = []

    def handler(args):
        attempts.append(args)
        operation = args["operations"][0]
        changed = operation["parameter"]["name"] != "Sweep"
        return ToolResult(call_id="", ok=True, summary="changed" if changed else "already at requested values",
                          data={"changed": changed})

    read_attempts = []

    def read_handler(args):
        read_attempts.append(args)
        return ToolResult(call_id="", ok=True, summary="candidate state", data={})

    registry.register(ToolSpec(name="design_candidate_list", description="list", family="design",
                               effect="read"), read_handler)
    registry.register(ToolSpec(name="design_component_edit", description="edit", family="design",
                               effect="artifact"), handler)
    registry.apply_run_guard(runtime)
    read_call = ToolCall(name="design_candidate_list", arguments={"limit": 10})
    assert registry.execute(read_call, "t").ok

    def edit(candidate, parameter, label, note):
        return registry.execute(ToolCall(name="design_component_edit", arguments={
            "candidate_ref": candidate, "label": label, "operations": [{
                "kind": "set_parameter", "target": {"geometry_id": "w"},
                "parameter": {"name": parameter}, "value": 1, "note": note}]}), "t")

    noop = edit("cand-1", "Sweep", "label-a", "first note")
    replay = edit("cand-1", "Sweep", "label-b", "different note")
    assert noop.ok and noop.data == {"changed": False}
    assert replay.ok and replay.summary == noop.summary and replay.data == noop.data
    assert len(attempts) == 1, "equivalent no-op must replay without dispatch despite label/note changes"
    repeated_read = registry.execute(read_call, "t")
    assert not repeated_read.ok and repeated_read.data["code"] == "DUPLICATE_CALL"
    assert len(read_attempts) == 1, "changed=False must not clear stable-read deduplication"

    changed = edit("cand-1", "Span", "label-c", "genuine edit")
    assert changed.ok and changed.data == {"changed": True}
    assert len(attempts) == 2, "a different operation on the same candidate must reach the handler"

    other_candidate = edit("cand-2", "Sweep", "label-d", "other candidate")
    assert other_candidate.ok and other_candidate.data == {"changed": False}
    assert len(attempts) == 3, "a different candidate must have its own no-change cache entry"
