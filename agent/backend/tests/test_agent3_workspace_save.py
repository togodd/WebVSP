"""The Agent can keep intermediate designs: folders and candidate .vsp3 files."""
import base64
import hashlib
from types import SimpleNamespace

import pytest

from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.domain.schemas import Project
from app.store.sqlite_store import Database


class Browser:
    def __init__(self):
        self.calls = []
        self.reply = None

    def __call__(self, api, args):
        self.calls.append((api, args))
        if self.reply is not None:
            return self.reply
        if api == "agent_workspace_write_bytes":
            return {"ok": True, "path": args["path"], "byte_count": len(base64.b64decode(args["base64"])),
                    "sha256": args["sha256"], "effect_state": "committed"}
        return {"ok": True, "path": args.get("path"), "effect_state": "committed"}


@pytest.fixture
def bench(tmp_path):
    db = Database(tmp_path / "ws.db")
    db.init()
    db.save_project(Project(id="p", name="p"))
    return SimpleNamespace(db=db, store=AgentStore(tmp_path / "agent.db"), browser=Browser(), tmp=tmp_path,
                           hosts=SimpleNamespace(session=lambda *_: None, host=None),
                           artifacts=SimpleNamespace(read_bytes=lambda _: b""))


def registry(bench, project="p"):
    runtime = SimpleNamespace(state=SimpleNamespace(database=bench.db, hosts=bench.hosts),
                              store=bench.store, browser_call=bench.browser,
                              _browser_session="s", _browser_binding=True)
    return build_registry(runtime, project)


def execute(bench, name, **args):
    return registry(bench).execute(ToolCall(name=name, arguments=args), "thread")


def test_mkdir_is_a_workspace_write(bench):
    result = execute(bench, "workspace_mkdir", path="UAV/intermediate")
    assert result.ok, result
    assert bench.browser.calls[-1] == ("agent_workspace_mkdir", {"path": "UAV/intermediate"})


def test_save_candidate_streams_the_stored_bytes(bench):
    payload = b"<Vsp_Geometry/>" * 10
    digest = hashlib.sha256(payload).hexdigest()
    artifact = SimpleNamespace(id="cand1", project_id="p", type="design_candidate_vsp3",
                               content_hash=digest, size_bytes=len(payload))
    bench.db.list_artifacts = lambda project: [artifact]
    runtime = SimpleNamespace(state=SimpleNamespace(database=bench.db, hosts=bench.hosts,
                                                    artifacts=SimpleNamespace(read_bytes=lambda hash_: payload)),
                              store=bench.store, browser_call=bench.browser,
                              _browser_session="s", _browser_binding=True)
    registry_ = build_registry(runtime, "p")
    result = registry_.execute(ToolCall(name="workspace_save_candidate",
                                        arguments={"candidate_ref": "cand1", "path": "UAV/v1.vsp3"}), "thread")
    assert result.ok, result
    api, args = bench.browser.calls[-1]
    assert api == "agent_workspace_write_bytes" and args["path"] == "UAV/v1.vsp3"
    assert base64.b64decode(args["base64"]) == payload
    assert args["sha256"] == digest and args["overwrite"] is False
    assert result.data["byte_count"] == len(payload)


def test_save_candidate_rejects_another_projects_artifact(bench):
    artifact = SimpleNamespace(id="cand2", project_id="other", type="design_candidate_vsp3",
                               content_hash="x", size_bytes=1)
    bench.db.list_artifacts = lambda project: [artifact]
    runtime = SimpleNamespace(state=SimpleNamespace(database=bench.db, hosts=bench.hosts,
                                                    artifacts=SimpleNamespace(read_bytes=lambda _: b"x")),
                              store=bench.store, browser_call=bench.browser,
                              _browser_session="s", _browser_binding=True)
    result = build_registry(runtime, "p").execute(
        ToolCall(name="workspace_save_candidate", arguments={"candidate_ref": "cand2", "path": "a.vsp3"}), "thread")
    assert not result.ok and result.data["code"] == "DESIGN_NOT_FOUND"
    assert not bench.browser.calls


def test_save_candidate_surfaces_the_page_refusal(bench):
    payload = b"x"
    digest = hashlib.sha256(payload).hexdigest()
    artifact = SimpleNamespace(id="c3", project_id="p", type="design_candidate_vsp3", content_hash=digest, size_bytes=1)
    bench.db.list_artifacts = lambda project: [artifact]
    bench.browser.reply = {"ok": False, "code": "FILE_EXISTS", "message": "Choose a new path."}
    runtime = SimpleNamespace(state=SimpleNamespace(database=bench.db, hosts=bench.hosts,
                                                    artifacts=SimpleNamespace(read_bytes=lambda _: payload)),
                              store=bench.store, browser_call=bench.browser,
                              _browser_session="s", _browser_binding=True)
    result = build_registry(runtime, "p").execute(
        ToolCall(name="workspace_save_candidate", arguments={"candidate_ref": "c3", "path": "a.vsp3"}), "thread")
    assert not result.ok
    assert result.data["code"] == "FILE_EXISTS"
