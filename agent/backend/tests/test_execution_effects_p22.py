import hashlib
import os
from types import SimpleNamespace

import pytest

from app.agent3.fs_tools import atomic_write_verified
from app.agent3.governance import browser_effect_allowed, evaluate_policy
from app.agent3.models import Approval, ToolCall
from app.agent3.store import AgentStore
from app.agent3.toolset_v5 import build_v5_registry


class Store:
    def __init__(self, policy=None, grants=()):
        self.policy = policy or {}
        self.grants = set(grants)

    def get_permission_policy(self, project):
        return self.policy

    def granted_tools(self, project, thread):
        return self.grants


def test_modeling_keeps_project_policy():
    assert evaluate_policy(Store(), "p", "t", "run_python", {"runtime": "vsp"})[0] == "allow"
    assert (
        evaluate_policy(Store({"isolated_modeling": "deny"}), "p", "t", "run_python", {})[0]
        == "deny"
    )


@pytest.mark.parametrize("failure", [False, True])
def test_live_inspect_never_freezes(failure):
    calls = []

    def browser(api, args):
        calls.append(api)
        if failure:
            raise RuntimeError("offline")
        return dict(
            identity=dict(sessionId="abc", modelEpoch="xyz"),
            context=dict(sessionId="abc", engineRevision=3, engineVersion="v"),
            fileName="demo",
            geometries=[],
            selectedGeometryIds=[],
            sets=[],
            adv_link_names=["link"],
        )

    runtime = SimpleNamespace(
        state=None, store=Store(), _thread_id="t", browser_call=browser
    )
    result = build_v5_registry(runtime, "p").execute(ToolCall(name="inspect_live"), "t")
    assert calls and set(calls) == {"engineering_model_inspect"}
    assert result.ok is not failure, result.error


@pytest.mark.parametrize("change", [False, True])
def test_serialization_identity(change):
    from app.agent3.design.python_tool import PythonReceipt

    receipt = PythonReceipt(
        snapshot_sha256=("c" if change else "b") * 64,
        serialized_base_sha256="b" * 64,
        geometry_count=0,
        geometry_types=[],
        geometries=[],
        stdout="",
        value="",
    )
    assert receipt.unchanged_from("a" * 64) is not change


def test_queue_rechecks():
    s = Store({"live_model_edit": "allow"})
    s.get_thread = lambda tid: SimpleNamespace(project_id="p") if tid == "t" else None
    s.can_dispatch = lambda tid, rid: rid == "active"

    def auto(project="p", tid="t", rid="active"):
        return browser_effect_allowed(s, project, tid, "apply_live", rid, True)

    assert (
        auto() and not auto("other") and not auto(tid="old") and not auto(rid="stopped")
    )
    s.policy["live_model_edit"] = "deny"
    assert not auto()


def test_atomic_save_race(tmp_path, monkeypatch):
    link = os.link

    def competing(src, dst):
        dst.write_bytes(b"user")
        link(src, dst)

    monkeypatch.setattr(os, "link", competing)
    res = atomic_write_verified(
        tmp_path,
        rel="a.vsp3",
        data=b"agent",
        sha256=hashlib.sha256(b"agent").hexdigest(),
        overwrite=False,
    )
    assert not res.ok and (tmp_path / "a.vsp3").read_bytes() == b"user"


def test_unapproved_and_retired_calls_cannot_dispatch(tmp_path):
    store = AgentStore(tmp_path / "test.db")
    tid = store.create_thread("p", "test").id
    run = store.create_run(tid)
    runtime = SimpleNamespace(
        state=SimpleNamespace(home=tmp_path),
        store=store,
        _thread_id=tid,
        _run_id=run.id,
    )
    registry = build_v5_registry(runtime, "p")
    call = ToolCall(
        name="fs_write",
        arguments={"action": "write", "path": "/work/build.py", "text": "x=1"},
    )
    assert not registry.execute(call, tid).ok
    assert not (tmp_path / "projects/p/workspace/build.py").exists()
    store.save_permission_policy("p", {"workspace_write": "allow"})
    store.stop_runs(tid, "stop")
    assert not registry.execute(call, tid).ok
    assert not (tmp_path / "projects/p/workspace/build.py").exists()


def test_claim_once_even_after_reopen(tmp_path):
    path = tmp_path / "test.db"
    store = AgentStore(path)
    tid = store.create_thread("p", "test").id
    run = store.create_run(tid)
    runtime = SimpleNamespace(
        state=SimpleNamespace(home=tmp_path),
        store=store,
        _thread_id=tid,
        _run_id=run.id,
    )
    call = ToolCall(
        name="fs_write",
        arguments={
            "action": "write",
            "path": "/work/test.py",
            "text": "x=1",
            "overwrite": True,
        },
    )
    pending = Approval(project_id="p", thread_id=tid, run_id=run.id, call=call)
    assert store.publish_approval(pending)
    approved = store.claim_approval(pending.id, True)
    assert approved
    registry = build_v5_registry(runtime, "p")
    wrong = call.model_copy(
        update={"arguments": {**call.arguments, "path": "/work/unapproved.py"}}
    )
    assert not registry.execute(wrong, tid, approval=approved).ok
    assert registry.execute(call, tid, approval=approved).ok
    runtime.store = AgentStore(path)
    target = tmp_path / "projects/p/workspace/test.py"
    target.write_text("manual edit")
    assert not build_v5_registry(runtime, "p").execute(call, tid, approval=approved).ok
    assert target.read_text() == "manual edit"
