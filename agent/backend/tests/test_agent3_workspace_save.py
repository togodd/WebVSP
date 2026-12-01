"""The Agent can keep intermediate designs: folders and candidate .vsp3 files."""
import base64
import hashlib
import json
from types import SimpleNamespace

import pytest

from app.agent3.langchain_engine import AGENT_PROMPT, LangChainRuntime, _tool_from_spec
from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.tools import ToolError
from app.agent3.tools_impl import build_registry
from app.domain.schemas import Project
from app.store.sqlite_store import Database


SAVE_ARGS = {"candidate_ref": "cand1", "path": "UAV/v1.vsp3"}
PAYLOAD = b"<Vsp_Geometry/>" * 10
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


def verified_reply(args):
    digest = args["sha256"]
    return {"ok": True, "effect_state": "committed", "durability_status": "verified", "path": args["path"],
            "expected_sha256": digest, "durable_sha256": digest, "sha256": digest, "file_version": digest,
            "byte_count": len(base64.b64decode(args["base64"])), "summary": "Saved"}


class Browser:
    def __init__(self):
        self.calls = []
        self.reply = verified_reply

    def __call__(self, api, args):
        self.calls.append((api, args))
        if api == "agent_workspace_write_bytes":
            return self.reply(args) if callable(self.reply) else self.reply
        return {"ok": True, "path": args.get("path"), "effect_state": "committed"}


@pytest.fixture
def bench(tmp_path):
    db = Database(tmp_path / "ws.db")
    db.init()
    db.save_project(Project(id="p", name="p"))
    return SimpleNamespace(db=db, store=AgentStore(tmp_path / "agent.db"), browser=Browser(),
                           hosts=SimpleNamespace(session=lambda *_: None, host=None),
                           artifacts=SimpleNamespace(read_bytes=lambda _: b""))


@pytest.fixture
def candidate_bench(bench):
    artifact = SimpleNamespace(id=SAVE_ARGS["candidate_ref"], project_id="p", type="design_candidate_vsp3",
                               content_hash=DIGEST, size_bytes=len(PAYLOAD))
    bench.db.list_artifacts = lambda project: [artifact]
    bench.artifacts.read_bytes = lambda hash_: PAYLOAD
    return bench


def registry(bench):
    runtime = SimpleNamespace(state=SimpleNamespace(database=bench.db, hosts=bench.hosts, artifacts=bench.artifacts),
                              store=bench.store, browser_call=bench.browser,
                              _browser_session="s", _browser_binding=True)
    return build_registry(runtime, "p")


def execute(bench, name, **args):
    return registry(bench).execute(ToolCall(name=name, arguments=args), "thread")


def test_restore_conflict_is_a_failed_tool_result(bench):
    reply = {"ok": False, "code": "RESTORE_CONFLICT", "message": "Destination occupied.",
             "effect_state": "not_committed", "conflicts": ["a"], "conflict_count": 1}
    bench.browser = lambda api, args: reply if api == "agent_workspace_restore" else {"ok": True}
    result = execute(bench, "workspace_restore", receipt_id="restore_abc")
    assert not result.ok
    assert result.data["code"] == "RESTORE_CONFLICT"
    assert result.data["conflict_count"] == 1


def test_text_writer_refuses_native_model_paths(bench):
    result = execute(bench, "workspace_write_text", path="notes.vsp3", text="not a model")
    assert not result.ok
    assert "workspace_save_candidate" in (result.error or "")


def test_mkdir_partial_creation_is_not_reported_as_no_change(bench):
    reply = {"ok": False, "code": "MKDIR_FAILED", "message": "Later segment failed.",
             "effect_state": "unknown", "created_paths": ["a", "a/b"]}
    bench.browser = lambda api, args: reply if api == "agent_workspace_mkdir" else {"ok": True}
    result = execute(bench, "workspace_mkdir", path="a/b/c")
    assert not result.ok
    assert result.data["effect_state"] == "unknown"
    assert result.data["created_paths"] == ["a", "a/b"]


def test_candidate_save_guidance_distinguishes_live_read_and_unknown(bench):
    save = registry(bench).get("workspace_save_candidate").description
    read = registry(bench).get("workspace_read").description
    assert ("Use this tool first" in save or "Use first" in save) and (
        "Do not preview or inspect" in save or "Do not preview/inspect" in save
    )
    assert "durability_status=verified" in save and "requested path" in save
    assert "durability is unconfirmed" in save and "Do not retry automatically" in save
    assert "does not verify browser persistence" in read
    # The operation-specific result vocabulary belongs to the tool, not the global instructions.
    assert "uncertain write" in AGENT_PROMPT and "receipt" in AGENT_PROMPT
    assert "durability_status" not in AGENT_PROMPT


def test_mkdir_is_a_workspace_write(bench):
    result = execute(bench, "workspace_mkdir", path="UAV/intermediate")
    assert result.ok, result
    assert bench.browser.calls[-1] == ("agent_workspace_mkdir", {"path": "UAV/intermediate"})


def test_candidate_save_forwards_an_expected_file_version(candidate_bench):
    version = "a" * 64
    result = execute(candidate_bench, "workspace_save_candidate", **{**SAVE_ARGS, "expected_file_version": version})
    assert result.ok, result
    (_, args), = candidate_bench.browser.calls
    assert args["expected_file_version"] == version


def test_save_candidate_streams_the_stored_bytes(candidate_bench):
    result = execute(candidate_bench, "workspace_save_candidate", **SAVE_ARGS)
    assert result.ok, result
    (api, args), = candidate_bench.browser.calls
    assert api == "agent_workspace_write_bytes" and args["path"] == SAVE_ARGS["path"]
    assert base64.b64decode(args["base64"]) == PAYLOAD
    assert args["sha256"] == DIGEST and args["overwrite"] is False
    assert result.data == {**verified_reply(args), "candidate_ref": SAVE_ARGS["candidate_ref"]}


def test_save_candidate_requires_a_vsp3_extension(candidate_bench):
    result = execute(candidate_bench, "workspace_save_candidate",
                     candidate_ref="cand1", path="UAV/v1.txt")
    assert not result.ok
    assert "vsp3" in (result.error or "").lower()


def test_save_candidate_reports_the_final_model_summary(candidate_bench):
    artifact = candidate_bench.db.list_artifacts("p")[0]
    artifact.metadata = {"label": "v2", "derived_from": "v1",
                         "totals": [{"id": "g", "name": "Wing", "totals": {"TotalSpan": 2.5, "TotalArea": 1.0}}]}
    result = execute(candidate_bench, "workspace_save_candidate", **SAVE_ARGS)
    assert result.ok, result
    assert result.data["candidate"] == artifact.metadata
    assert "TotalSpan=2.5" in result.summary and "TotalArea=1.0" in result.summary


def test_save_candidate_rejects_another_projects_artifact(bench):
    artifact = SimpleNamespace(id="cand2", project_id="other", type="design_candidate_vsp3",
                               content_hash="x", size_bytes=1)
    bench.db.list_artifacts = lambda project: [artifact]
    result = execute(bench, "workspace_save_candidate", candidate_ref="cand2", path="a.vsp3")
    assert not result.ok and result.data["code"] == "DESIGN_NOT_FOUND"
    assert not bench.browser.calls


@pytest.mark.parametrize("code", ["FILE_EXISTS", "DIGEST_MISMATCH", "STALE_FILE"])
def test_save_candidate_preserves_prewrite_refusal(candidate_bench, code):
    reply = {"ok": False, "code": code, "message": "Not written.", "effect_state": "no_change"}
    candidate_bench.browser.reply = reply
    result = execute(candidate_bench, "workspace_save_candidate", **SAVE_ARGS)
    assert not result.ok and result.error == reply["message"]
    assert result.data == {**reply, **SAVE_ARGS, "expected_sha256": DIGEST}


@pytest.mark.parametrize("code,status,actual", [
    ("DURABLE_FILE_MISSING", "mismatch", None),
    ("DURABLE_DIGEST_MISMATCH", "mismatch", "a" * 64),
    ("DURABLE_VERIFICATION_UNKNOWN", "unknown", None),
    ("WRITE_FAILED", "unknown", None),
])
def test_save_candidate_keeps_failure_details_in_native_tool_result(candidate_bench, code, status, actual):
    reply = {"ok": False, "code": code, "message": "No confirmed save.", "effect_state": "unknown",
             "durability_status": status, "path": SAVE_ARGS["path"], "expected_sha256": DIGEST, "durable_sha256": actual}
    candidate_bench.browser.reply = reply
    registry_ = registry(candidate_bench)
    thread = candidate_bench.store.create_thread("p")
    spec = registry_.get("workspace_save_candidate")
    tool = _tool_from_spec(spec, registry_, thread.id)
    message = tool.invoke({"type": "tool_call", "name": spec.name, "id": "native-call", "args": SAVE_ARGS})
    expected = {**reply, "candidate_ref": SAVE_ARGS["candidate_ref"]}
    assert json.loads(message.content)["data"] == expected
    # The native LangChain artifact is recorded verbatim in the backend event stream.
    runtime = SimpleNamespace(store=candidate_bench.store)
    LangChainRuntime._record_chunk(runtime, thread, SimpleNamespace(id=None), {"tools": {"messages": [message]}})
    event = candidate_bench.store.list_events(thread.id)[-1]
    assert event.type == "tool_result"
    assert event.payload["ok"] is False and event.payload["error"] == reply["message"]
    assert event.payload["data"] == expected
    assert len(candidate_bench.browser.calls) == 1


@pytest.mark.parametrize("reply", [None, True, [], {}, {"ok": True, "effect_state": "committed"}])
def test_save_candidate_fails_closed_on_legacy_and_unstructured_results(candidate_bench, reply):
    candidate_bench.browser.reply = reply
    result = execute(candidate_bench, "workspace_save_candidate", **SAVE_ARGS)
    assert not result.ok and result.data["code"] == "BROWSER_PROTOCOL_ERROR"
    assert result.data["effect_state"] == result.data["durability_status"] == "unknown"
    assert result.data["expected_sha256"] == DIGEST and result.data["durable_sha256"] is None


@pytest.mark.parametrize("field,value", [
    ("ok", 1), ("effect_state", "unknown"), ("durability_status", "mismatch"),
    ("path", "other.vsp3"), ("expected_sha256", "a" * 64), ("durable_sha256", None),
    ("sha256", "a" * 64), ("file_version", "a" * 64), ("byte_count", float(len(PAYLOAD))), ("summary", None),
])
def test_save_candidate_rejects_invalid_verified_receipts(candidate_bench, field, value):
    candidate_bench.browser.reply = lambda args: {**verified_reply(args), field: value}
    result = execute(candidate_bench, "workspace_save_candidate", **SAVE_ARGS)
    assert not result.ok and result.data["code"] == "BROWSER_PROTOCOL_ERROR"
    assert result.data["path"] == SAVE_ARGS["path"] and result.data["effect_state"] == "unknown"
    assert field in result.error


def test_save_candidate_does_not_trust_legacy_write_failure_no_change(candidate_bench):
    candidate_bench.browser.reply = {"ok": False, "code": "WRITE_FAILED", "effect_state": "no_change"}
    result = execute(candidate_bench, "workspace_save_candidate", **SAVE_ARGS)
    assert not result.ok and result.data["code"] == "WRITE_FAILED"
    assert result.data["effect_state"] == result.data["durability_status"] == "unknown"
    assert result.data["durable_sha256"] is None


@pytest.mark.parametrize("code,effect", [("HOST_OFFLINE", "no_change"), ("HOST_TIMEOUT", "unknown")])
def test_save_candidate_includes_request_evidence_on_transport_error(candidate_bench, code, effect):
    def error(_):
        raise ToolError("The browser did not reply.", code=code, effect_state=effect)

    candidate_bench.browser.reply = error
    result = execute(candidate_bench, "workspace_save_candidate", **SAVE_ARGS)
    assert not result.ok and result.data["code"] == code and result.data["effect_state"] == effect
    assert result.data["path"] == SAVE_ARGS["path"] and result.data["expected_sha256"] == DIGEST
    if effect == "no_change":
        assert "durability_status" not in result.data
    else:
        assert result.data["durability_status"] == "unknown" and result.data["durable_sha256"] is None
    assert len(candidate_bench.browser.calls) == 1
