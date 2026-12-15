import json
from datetime import timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from app.agent3 import native_loop as loop
from app.agent3.provider_client import ModelResponse
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.artifacts.store import ArtifactStore
from app.domain.schemas import Project
from app.store.sqlite_store import Database

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "docs/agent-evolution"
# Preserve the original event sequence and receipt fields, not entire session exports.
HISTORY = Path(__file__).with_name("fixtures") / "aircraft-delivery.json"


@pytest.mark.parametrize(
    "seconds,approvals,path", [(442, 6, "draft"), (276, 2, "second")]
)
def test_reserve(tmp_path, monkeypatch, seconds, approvals, path):
    monkeypatch.setenv("WEBVSP_DELIVERY_SECONDS", str(seconds + 38))
    db = Database(tmp_path / "a.db")
    db.init()
    db.save_project(Project(id="proj", name="temp"))
    artifacts = ArtifactStore(tmp_path / "artifacts")
    state = SimpleNamespace(database=db, home=tmp_path, artifacts=artifacts)
    store = AgentStore(tmp_path / "a.db")
    t = store.create_thread("proj")
    text = f"设计一架两座飞机，允许另存 {path}.vsp3，不替换当前模型。"
    run, receipt, _ = store.enqueue_run(t.id, message={"text": text})
    assert store.claim_queued_run(t.id, run.id)
    tasks = EngineeringTaskStore(store)
    tasks.ensure_task(t.id, "proj", text, run_id=run.id)
    store.append_message(t.id, "user", text, run_id=run.id)
    events = json.loads(HISTORY.read_text())["reserve"]
    for ev in events:
        p = ev["payload"]
        d = p.get("data") or {}
        if ev["type"] in ("model_step", "tool_call", "tool_result"):
            store.append_event(t.id, ev["type"], p, run.id)
        if d.get("candidate_ref"):
            last = d["candidate_ref"]
    for _ in range(approvals):
        assert store.mark_execution_phase(t.id, run.id, "running", renew=True)
    store.append_message(t.id, "summary", "compacted", run_id=run.id)
    store = AgentStore(tmp_path / "a.db")
    rt = loop.NativeRuntime(state, store)
    rt.tasks = EngineeringTaskStore(store)
    rt._request_text = text
    rt._thread_id = t.id
    rt._run_id = run.id
    seen = []
    monkeypatch.setattr(loop, "assemble_messages", lambda *a, **k: [])
    monkeypatch.setattr(
        loop, "maybe_compact_history", lambda *a, **k: seen.append("summary")
    )
    monkeypatch.setattr(
        loop,
        "stream_chat_completion",
        lambda *a, **k: seen.append("slow") or ModelResponse(content="retry"),
    )
    monkeypatch.setattr(
        "app.agent3.memory_extractor.schedule_auto_extract", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "app.agent3.models.utcnow",
        lambda: receipt.created_at + timedelta(seconds=seconds),
    )
    rt._drive_turn(t, run, Event())
    task = tasks.current(t.id)
    print(seen, task["budget"], task["checkpoint"])
    assert seen == []
    assert task["budget"]["tool_used"] == 23
    cp = task["checkpoint"]["delivery"]
    assert cp["latest"]["ref"] == last and cp["editable"] is None
    assert cp["analysis"]["ref"] == last and cp["analysis"]["sweep"] == "diverged"
    assert cp["remaining_s"] == 38 and store.get_run(run.id).status == "done"


@pytest.mark.parametrize(
    "mode",
    [
        "approve",
        "deny",
        "conflict",
        "bad",
        "script",
        "stop",
        "fallback",
        "expire",
        "slow",
        "recover",
    ],
)
def test_draft(tmp_path, monkeypatch, mode):
    import os

    monkeypatch.setenv("WEBVSP_DELIVERY_SECONDS", "300")
    db = Database(tmp_path / "a.db")
    db.init()
    db.save_project(Project(id="proj", name="temp"))
    artifacts = ArtifactStore(tmp_path / "artifacts")
    state = SimpleNamespace(database=db, home=tmp_path, artifacts=artifacts)
    store = AgentStore(tmp_path / "a.db")
    t = store.create_thread("proj")
    text = (
        "设计一架飞机，只预览。"
        if mode == "recover"
        else "设计一架飞机，允许另存 draft.vsp3，不替换当前模型。"
    )
    run, receipt, _ = store.enqueue_run(t.id, message={"text": text})
    assert store.claim_queued_run(t.id, run.id)
    tasks = EngineeringTaskStore(store)
    tasks.ensure_task(t.id, "proj", text, run_id=run.id)
    store.append_message(t.id, "user", text, run_id=run.id)
    raw = (ROOT / "web/frontend/public/starters/uber2.vsp3").read_bytes()
    item = artifacts.create(
        artifact_id="cand",
        project_id="proj",
        artifact_type="design_candidate_vsp3",
        data=raw,
    )
    db.save_artifact(item)
    for ref in (
        ["cand", "bad"]
        if mode == "fallback"
        else []
        if mode == "script"
        else ["bad" if mode == "bad" else "cand"]
    ):
        store.append_event(
            t.id,
            "tool_result",
            {
                "tool": "run_python",
                "ok": True,
                "data": dict(
                    candidate_ref=ref,
                    snapshot_sha256=item.content_hash,
                    geometry_count=1,
                ),
            },
            run.id,
        )
    target = tmp_path / "projects/proj/workspace/draft.vsp3"
    if mode == "conflict":
        target.parent.mkdir(parents=True)
        target.write_bytes(b"prior")
    rt = loop.NativeRuntime(state, store)
    rt.tasks = tasks
    rt._thread_id = t.id
    rt._run_id = run.id
    rt._request_text = text
    monkeypatch.setattr(
        "app.agent3.memory_extractor.schedule_auto_extract", lambda *a, **k: None
    )
    now = [0 if mode in ("slow", "recover") else 260]
    monkeypatch.setattr(
        "app.agent3.models.utcnow",
        lambda: receipt.created_at + timedelta(seconds=now[0]),
    )
    monkeypatch.setattr(loop, "assemble_messages", lambda *a, **k: [])
    monkeypatch.setattr(loop, "maybe_compact_history", lambda *a, **k: False)

    def response(*args, token, **kw):
        if mode == "slow":
            token.end = 0
            now[0] = 276
            raise loop.Cancelled("late")
        assert mode == "recover" and "remaining_s" in args[1][-1]["content"]
        return ModelResponse(content="继续核对")

    monkeypatch.setattr(loop, "stream_chat_completion", response)
    stop = Event()
    if mode == "stop":
        stop.set()
    rt._drive_turn(t, run, stop)
    if mode in ("stop", "script", "bad", "recover"):
        assert not target.exists()
        assert store.get_run(run.id).status == (
            "cancelled" if mode == "stop" else "done"
        )
        return
    assert store.get_thread(t.id).status == "waiting_approval", store.get_run(run.id)
    a = next(e for e in store.iter_all_events(t.id) if e.type == "approval_requested")
    assert (
        a.payload["args"]["candidate_ref"] == "cand"
        and not a.payload["args"]["overwrite"]
    )
    assert not target.exists() or mode == "conflict"
    if mode == "expire":
        now[0] = 301
    assert rt.resume(store.get_approval(a.payload["approval_id"]), mode != "deny")
    assert store.get_run(run.id).status == ("cancelled" if mode == "expire" else "done")
    if mode in ("deny", "expire"):
        result = next(e for e in store.iter_all_events(t.id) if e.type == "tool_result" and e.payload.get("tool") == "fs_write")
        assert result.payload["data"]["code"] == ("DELIVERY_EXPIRED" if mode == "expire" else "USER_DENIED")
    cp = tasks.current(t.id)["checkpoint"]["delivery"]
    if mode in ("deny", "expire"):
        assert not target.exists() and not cp.get("saved")
    elif mode == "conflict":
        assert target.read_bytes() == b"prior" and not cp.get("saved")
    else:
        assert target.read_bytes() == raw and cp["saved"]["sha"] == item.content_hash
        if mode == "approve" and os.getenv("DELIVERY_TEST_OUT"):
            Path(os.environ["DELIVERY_TEST_OUT"]).write_bytes(target.read_bytes())


def test_analysis_recovery_and_limits():
    import copy

    from app.agent3.delivery import _fold, closing

    cp = dict(
        remaining_s=190,
        request_s=30,
        stalls=0,
        editable=None,
        left=dict(tool=10, analysis=10, solver=10, model=10, prompt=1000),
    )
    budget = dict(solver_used=0, analysis_used=0)
    e = next(
        e
        for e in json.loads(HISTORY.read_text())["reserve"]
        if e["seq"] == 109
    )
    p = e["payload"]
    d = p["data"]
    _fold(cp, budget, "tool_result", p)
    assert "vspaero_sweep" not in cp["evidence"]["receipts"] and cp["analysis"]["gap"]
    assert not closing(cp, "vsp_analyze")
    stuck = copy.deepcopy(cp)
    for _ in range(2):
        _fold(stuck, budget, "tool_result", p)
    assert closing(stuck) and closing(stuck, "vsp_analyze")
    d["batch"][-1]["digest"]["convergence"].update(
        acceptable=True, standard_converged=True, grade="converged"
    )
    d["batch"][-1]["digest"]["artifact_ref"] = "corrected-settings"
    _fold(cp, budget, "tool_result", p)
    assert (
        cp["failed_analyses"] == 0
        and cp["evidence"]["receipts"]["vspaero_sweep"] == "corrected-settings"
    )
    used = budget["analysis_used"]
    d.update(analysis_launches=0, cache_hit=True)
    _fold(cp, budget, "tool_result", p)
    assert budget["analysis_used"] == used
    cp["remaining_s"] = 40
    assert closing(cp, "vsp_analyze")
    cp["remaining_s"] = 200
    cp["left"]["solver"] = 0
    assert closing(cp, "vsp_analyze")


def test_resume_after_pause(tmp_path, monkeypatch):
    from app.agent3.delivery import checkpoint

    monkeypatch.setenv("WEBVSP_DELIVERY_SECONDS", "220")
    db = Database(tmp_path / "a.db")
    db.init()
    db.save_project(Project(id="proj", name="tmp"))
    store = AgentStore(tmp_path / "a.db")
    t = store.create_thread("proj")
    text = "设计一架飞机，训练60分钟。"
    run, event, _ = store.enqueue_run(t.id, message={"text": text})
    assert store.claim_queued_run(t.id, run.id)
    tasks = EngineeringTaskStore(store)
    task = tasks.ensure_task(t.id, "proj", text, run_id=run.id)
    runtime = SimpleNamespace(tasks=tasks)
    store.append_event(
        t.id, "model_step", dict(prompt_tokens=123, duration_ms=40000), run.id
    )
    first = checkpoint(runtime, t, run)
    tasks.update(task["id"], status="paused")
    store.append_event(t.id, "checkpoint", dict(kind="context_compacted"), run.id)
    tasks.update(task["id"], status="active")
    runtime.tasks = EngineeringTaskStore(AgentStore(tmp_path / "a.db"))
    monkeypatch.setattr(
        "app.agent3.models.utcnow", lambda: event.created_at + timedelta(seconds=120)
    )
    second = checkpoint(runtime, t, run)
    assert (
        first["start"] == second["start"]
        and second["remaining_s"] == 100
        and second["summaries"] == 1
    )
    assert (
        checkpoint(runtime, t, run) == second
        and tasks.current(t.id)["budget"]["model_used"] == 1
    )


@pytest.mark.parametrize("existing", [False, True])
def test_live_save_proposal(tmp_path, monkeypatch, existing):
    import os

    live = EVIDENCE / "aircraft-loop-pr023-20261214/v1/HARD-60"
    events = json.loads(HISTORY.read_text())["save"]
    proposal = next(e["payload"] for e in events if e["seq"] == 107)
    inputs = json.loads((EVIDENCE / "aircraft-loop-phase1-live-20261213/inputs.json").read_text())
    text = inputs["HARD-60"]["turns"][0]
    monkeypatch.setenv("WEBVSP_DELIVERY_SECONDS", "300")
    db = Database(tmp_path / "a.db")
    db.init()
    db.save_project(Project(id="proj", name="temp"))
    artifacts = ArtifactStore(tmp_path / "artifacts")
    state = SimpleNamespace(database=db, home=tmp_path, artifacts=artifacts)
    store = AgentStore(tmp_path / "a.db")
    t = store.create_thread("proj")
    run, _, _ = store.enqueue_run(t.id, message={"text": text})
    assert store.claim_queued_run(t.id, run.id)
    tasks = EngineeringTaskStore(store)
    tasks.ensure_task(t.id, "proj", text, run_id=run.id)
    store.append_message(t.id, "user", text, run_id=run.id)
    raw = (live / "candidate.vsp3").read_bytes()
    item = artifacts.create(
        artifact_id=proposal["args"]["candidate_ref"],
        project_id="proj",
        artifact_type="design_candidate_vsp3",
        data=raw,
    )
    db.save_artifact(item)
    store.append_event(
        t.id,
        "tool_result",
        next(e["payload"] for e in events if e["seq"] == 91),
        run.id,
    )
    rt = loop.NativeRuntime(state, store)
    rt.tasks = tasks
    rt._thread_id = t.id
    rt._run_id = run.id
    rt._request_text = text
    target = tmp_path / "projects/proj/workspace/trainer.vsp3"
    if existing:
        target.parent.mkdir(parents=True)
        target.write_bytes(b"prior")
    responses = iter(
        [
            ModelResponse(
                tool_calls=[
                    {
                        "id": proposal["call_id"],
                        "name": "fs_write",
                        "arguments": proposal["args"],
                    }
                ]
            ),
            ModelResponse(content="检查保存回执。"),
        ]
    )
    monkeypatch.setattr(loop, "stream_chat_completion", lambda *a, **k: next(responses))
    monkeypatch.setattr(loop, "assemble_messages", lambda *a, **k: [])
    monkeypatch.setattr(loop, "maybe_compact_history", lambda *a, **k: False)
    monkeypatch.setattr(
        "app.agent3.memory_extractor.schedule_auto_extract", lambda *a, **k: None
    )
    rt._drive_turn(t, run, Event())
    a = next(e for e in store.iter_all_events(t.id) if e.type == "approval_requested")
    assert not a.payload["args"]["overwrite"]
    assert tasks.current(t.id)["checkpoint"]["delivery"]["save_status"] == "pending"
    assert rt.resume(store.get_approval(a.payload["approval_id"]), True)
    cp = tasks.current(t.id)["checkpoint"]["delivery"]
    assert store.get_run(run.id).status == "done"
    if existing:
        assert target.read_bytes() == b"prior" and not cp.get("saved")
    else:
        assert target.read_bytes() == raw and cp["saved"]["sha"] == item.content_hash
        if os.getenv("REPLAY_OUT"):
            Path(os.environ["REPLAY_OUT"]).write_bytes(target.read_bytes())


@pytest.mark.parametrize(
    'request_text, expected',
    [
        ('请在冻结副本上修改主翼，汇报变化。', 'report'),
        ('把机头移到前面，只需要候选预览。', 'report'),
        ('调整尾翼，不要另存 draft.vsp3。', 'blocked'),
        ('调整尾翼，另存 draft.vsp3。', 'file'),
        ('调整尾翼，另存 draft.vsp3。', 'denied'),
    ],
)
def test_delivery_scope(tmp_path, monkeypatch, request_text, expected):
    from app.agent3.context_assembler import SYSTEM_PROMPT

    monkeypatch.setenv('WEBVSP_DELIVERY_SECONDS', '240')
    db = Database(tmp_path / 'a.db')
    db.init()
    db.save_project(Project(id='proj', name='temp'))
    store = AgentStore(tmp_path / 'a.db')
    thread = store.create_thread('proj')
    run, _, _ = store.enqueue_run(thread.id, message={'text': request_text})
    assert store.claim_queued_run(thread.id, run.id)
    rt = loop.NativeRuntime(SimpleNamespace(database=db, home=tmp_path), store)
    rt._thread_id, rt._run_id, rt._request_text = thread.id, run.id, request_text
    rt.tasks = EngineeringTaskStore(store)
    rt.tasks.ensure_task(thread.id, 'proj', request_text, run_id=run.id)
    store.append_message(thread.id, 'user', request_text, run_id=run.id)
    if expected == 'denied':
        call = {'call_id': 'one', 'tool': 'fs_write'}
        args = {'action': 'save_candidate', 'path': '/work/draft.vsp3'}
        store.append_event(thread.id, 'tool_call', {**call, 'args': args}, run.id)
        store.append_event(thread.id, 'tool_result', {**call, 'ok': False, 'data': {'code': 'USER_DENIED'}}, run.id)
    wire = []

    def respond(_state, messages, *_args, **_kwargs):
        wire.extend(messages)
        return ModelResponse(content='收到。')

    monkeypatch.setattr(loop, 'stream_chat_completion', respond)
    monkeypatch.setattr(loop, 'assemble_messages', lambda *a, **k: [])
    monkeypatch.setattr(loop, 'maybe_compact_history', lambda *a, **k: False)
    monkeypatch.setattr('app.agent3.memory_extractor.schedule_auto_extract', lambda *a, **k: None)
    rt._drive_turn(thread, run, Event())
    assert store.get_run(run.id).status == 'done'
    note = wire[-1]['content']
    pending = json.loads(note[note.index('{'):])['pending']
    cp = rt.tasks.current(thread.id)['checkpoint']['delivery']
    cp['editable'] = {'ref': 'candidate'}
    proposal = loop.delivery.delivery_call(cp, request_text)
    if expected == 'file':
        assert proposal['arguments']['path'] == '/work/draft.vsp3'
        assert proposal['arguments']['overwrite'] is False
        assert '/work/draft.vsp3' in pending
    else:
        assert proposal is None
        assert 'report' in pending and 'verify authorized draft delivery' not in pending
        assert 'Prioritize authorized draft save' not in note
    assert 'save that exact candidate and report' not in SYSTEM_PROMPT


@pytest.mark.parametrize('case', ['exact', 'next', 'partial', 'unknown', 'mismatch', 'duplicate'])
def test_frozen_closeout(case):
    from app.agent3 import delivery

    data = {
        'candidate_ref': 'cand', 'snapshot_sha256': 'a' * 64, 'geometry_count': 3,
        'serialized_result_sha256': 'a' * 64, 'parameter_readback_status': 'complete',
        'script_base_ref': 'base', 'source_sha256': 'b' * 64,
        'parameter_diff_base': {'ref': 'base', 'sha256': 'b' * 64},
        'parm_diff': [{'parm_id': 'p1', 'geom_name': 'Tail', 'geom_id': 'g1', 'group': 'WingGeom',
                       'parm': 'TotalSpan', 'old': 4.0, 'val': 5.5, 'unit': 'native',
                       'source': 'link_cascade', 'link': 'TailSizing'}],
    }
    if case == 'partial':
        data['parameter_readback_status'] = 'partial'
    if case == 'unknown':
        data['parm_diff'][0]['source'] = 'unknown'
    if case == 'mismatch':
        data['serialized_result_sha256'] = '0' * 64
    if case == 'duplicate':
        data['parm_diff'].append({**data['parm_diff'][0], 'val': 6.0})
    cp = dict(candidates=[], stalls=0, save_status='USER_DENIED')
    delivery._fold(cp, {}, 'tool_result', dict(ok=True, tool='run_python', data=data))
    cp['editable'] = cp['latest']
    if case == 'next':
        newer = dict(candidate_ref='bad', snapshot_sha256='c' * 64, geometry_count=0)
        delivery._fold(cp, {}, 'tool_result', dict(ok=True, tool='run_python', data=newer))
    report = delivery.report(cp)
    assert ('Tail.TotalSpan' in report) == (case == 'exact')
    if case == 'exact':
        assert '5.5' in report and '联动' in report and '原生' in report
    assert 'cand' in report and 'USER_DENIED' in report
    assert not any(word in report for word in ('需确认另存', '气动收敛', '分段能量'))


@pytest.mark.parametrize('request_text', [
    '请勿另存 demo.vsp3。',
    '不必保存 demo.vsp3。',
    'Do not save demo.vsp3.',
    '是否可以另存 demo.vsp3？',
    '假设另存 demo.vsp3 呢？',
    '另存 a.vsp3 或 b.vsp3。',
    '另存 a.vsp3、b.vsp3。',
    '当前已打开 base.vsp3。可以另存 a.vsp3 吗？',
    '当前已打开 base.vsp3。另存 a.vsp3。另存 b.vsp3。',
    '保存 base.vsp3 为 a.vsp3。',
])
def test_no_automatic_destination_for_non_requests(request_text):
    assert loop.delivery.requested_path(request_text) is None


def test_requested_destination_distinguishes_open_input_from_output():
    text = (
        '当前已打开多旋翼 eVTOL 复合构型 uber2.vsp3（共 24 个部件）。'
        '请在冻结副本上编辑和分析。'
        '将最终候选保存为工作区副本 /work/r2_uber2_crzprop.vsp3，并汇报结果。'
    )
    assert loop.delivery.requested_path(text) == '/work/r2_uber2_crzprop.vsp3'

    checkpoint = {
        'editable': {'ref': 'verified-candidate'},
        'requested_file': '/work/r2_uber2_crzprop.vsp3',
        'left': {'tool': 1},
        'remaining_s': 15,
    }
    call = loop.delivery.delivery_call(checkpoint, text)
    assert call['arguments'] == {
        'action': 'save_candidate',
        'path': '/work/r2_uber2_crzprop.vsp3',
        'candidate_ref': 'verified-candidate',
        'overwrite': False,
    }
