from types import SimpleNamespace
import pytest
from app.agent3.governance import evaluate_policy


class Store:
    def __init__(self, texts, policy=None, grants=()):
        self.texts = texts
        self.policy = policy or {}
        self.grants = set(grants)

    def get_permission_policy(self, project):
        return self.policy

    def granted_tools(self, project, thread):
        return self.grants

    def list_all_messages(self, thread):
        return [{"role": "user", "content": s} for s in self.texts]


@pytest.mark.parametrize(
    "name,args",
    [
        ("run_python", {"runtime": "vsp", "snapshot_ref": "live", "code": "print(1)"}),
        ("fs_write", {"action": "apply_live", "candidate_ref": "x"}),
        ("fs_write", {"action": "save_candidate", "path": "/work/new.vsp3"}),
    ],
)
def test_plain_readonly_without_brief_denies_model_effect(name, args):
    s = Store(
        ["只读检查当前模型。不修改模型，不创建候选，不保存或另存模型文件。"],
        grants=["fs_write:apply_live"],
    )
    assert evaluate_policy(s, "p", "t", name, args)[0] == "deny"


@pytest.mark.parametrize(
    "messages",
    [
        ["允许替换当前模型。", "现在禁止替换当前模型。"],
        ["不替换当前模型。"],
        ["如果允许替换当前模型，可行吗？", "不替换当前模型。"],
    ],
)
def test_no_brief_revoke_blocks_old_approval(messages):
    assert (
        evaluate_policy(
            Store(messages, grants=["fs_write:apply_live"]),
            "p",
            "t",
            "fs_write",
            {"action": "apply_live"},
        )[0]
        == "deny"
    )


def test_modeling_keeps_project_policy():
    assert (
        evaluate_policy(
            Store(["允许建模但不替换当前模型。"]),
            "p",
            "t",
            "run_python",
            {"runtime": "vsp"},
        )[0]
        == "allow"
    )
    assert (
        evaluate_policy(
            Store(["允许建模。"], {"isolated_modeling": "deny"}),
            "p",
            "t",
            "run_python",
            {},
        )[0]
        == "deny"
    )


from app.agent3.models import ToolCall
from app.agent3.toolset_v5 import build_v5_registry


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
        state=None, store=Store(["只读"]), _thread_id="t", browser_call=browser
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


def test_save_as_does_not_grant_overwrite():
    s = Store(
        ["允许另存模型。"], {"workspace_write": "allow"}, ["fs_write:save_candidate"]
    )
    assert (
        evaluate_policy(
            s,
            "p",
            "t",
            "fs_write",
            dict(action="save_candidate", path="/work/test.vsp3", overwrite=True),
        )[0]
        != "allow"
    )


from app.agent3.governance import browser_effect_allowed, workspace_write_access
from app.agent3.fs_tools import atomic_write_verified
from app.agent3.store import AgentStore
import hashlib, json, os
from pathlib import Path


@pytest.mark.parametrize("case", ["READONLY", "A3", "HARD-60", "B2"])
def test_original_events_reopen(tmp_path, case):
    inputs = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "docs/agent-evolution/aircraft-loop-phase1-live-20261213/inputs.json"
        ).read_text()
    )
    path = tmp_path / "local.db"
    store = AgentStore(path)
    tid = store.create_thread("p", "test").id
    for msg in inputs[case]["turns"]:
        store.append_event(tid, "user_message", {"text": msg})
    store.append_event(tid, "assistant_message", {"text": "允许替换当前模型"})
    store = AgentStore(path)
    assert evaluate_policy(store, "p", tid, "inspect_live", {})[0] == "allow"
    assert not browser_effect_allowed(store, "p", tid, "apply_live", "retired", True)
    assert evaluate_policy(store, "p", tid, "run_python", {"snapshot_ref": "live"})[
        0
    ] == ("deny" if case == "READONLY" else "allow")
    if case in ("READONLY", "HARD-60"):
        assert not browser_effect_allowed(store, "p", tid, "apply_live")
        assert not browser_effect_allowed(store, "p", tid, "open_model")
    assert browser_effect_allowed(store, "p", tid, "save_candidate") == (
        case != "READONLY"
    )


def test_queue_rechecks():
    s = Store(["允许替换当前模型"], {"live_model_edit": "allow"})
    s.get_thread = lambda tid: SimpleNamespace(project_id="p") if tid == "t" else None
    s.can_dispatch = lambda tid, rid: rid == "active"

    def auto(project="p", tid="t", rid="active"):
        return browser_effect_allowed(s, project, tid, "apply_live", rid, True)

    assert (
        auto() and not auto("other") and not auto(tid="old") and not auto(rid="stopped")
    )
    s.texts.append("如果禁止替换当前模型，会如何？")
    assert auto()
    s.texts.append("禁止替换当前模型")
    assert not auto()
    s.texts.append("允许替换当前模型吗？")
    assert not auto()
    s.texts.append("重新允许替换当前模型")
    assert auto()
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


def test_indirect_script_denied():
    assert not workspace_write_access(
        Store(["只读"], {"workspace_write": "allow"}), "p", "t"
    )[0]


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
    from app.agent3.models import Approval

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
