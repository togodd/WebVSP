"""Scope original user events to the delegation, even without a DesignBrief."""

import pytest

from app.agent3 import context_assembler
from app.agent3.effects import Effect, task_limits
from app.agent3.governance import browser_effect_allowed, evaluate_policy
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore

GRANT = "设计一架两座教练机，训练60分钟。允许把候选应用到当前模型。"
WITHDRAW = "撤回将候选应用到当前模型的授权。"
READ = "只读检查当前已打开的工业模型。读回主翼 MainWing 的总展长、全部部件数和原生 AdvLink 数量，说明信息来自哪里。不修改模型，不创建候选，不替换当前模型，不保存或另存模型文件，不运行气动分析，也不写建模脚本。缺少可读证据就说明缺失。"
NEW = "新项目：设计一架两座纯电飞机，允许从空白开始建模，允许生成候选，给我看外形。"
PREVIEW = "新项目：设计一架新飞机，训练45分钟。只在冻结副本上建模，给我预览。"


@pytest.mark.parametrize("policy", ["ask", "allow"])
@pytest.mark.parametrize(
    "turns,live,model",
    [
        ([PREVIEW], None, True),
        ([GRANT, PREVIEW], None, True),
        ([GRANT, "另起一个项目，设计一架飞机。"], None, True),
        ([GRANT, WITHDRAW], False, True),
        ([GRANT, "禁止替换当前模型。"], False, True),
        ([GRANT, WITHDRAW, "重新允许把候选应用到当前模型。"], True, True),
        ([GRANT, "如果撤回将候选应用到当前模型的授权，会怎样？"], True, True),
        ([GRANT, "能否撤回将候选应用到当前模型的授权？"], True, True),
        ([GRANT, "更正：训练时间改为45分钟，之前的授权保持不变。"], True, True),
        ([GRANT, "继续上次设计。"], True, True),
        ([READ, NEW], None, True),
        ([READ, "继续检查主翼参数。"], False, False),
        ([READ, "尾翼呢？"], False, False),
        ([READ, "再读一下主翼参数。"], False, False),
        ([READ, "检查尾翼的参数。", "检查机身。"], False, False),
        ([READ, "检查尾翼的参数。", NEW], None, True),
        ([GRANT, "后续候选仅限预览。", "继续上次设计。"], False, True),
        ([GRANT, "后续候选仅限预览。", "重新允许把候选应用到当前模型。"], True, True),
    ],
)
def test_scope(tmp_path, monkeypatch, policy, turns, live, model):
    path = tmp_path / "turns.db"
    db = AgentStore(path)
    tid = db.create_thread("p").id
    db.save_permission_policy(
        "p", {"live_model_edit": policy, "isolated_modeling": "allow"}
    )
    monkeypatch.setattr(
        context_assembler, "complete_text", lambda *a, **kw: "允许替换当前模型"
    )
    for i, text in enumerate(turns):
        db = AgentStore(path)
        run, _, _ = db.enqueue_run(
            tid, message={"text": text, "client_message_id": str(i)}
        )
        assert db.claim_queued_run(tid, run.id)
        task = EngineeringTaskStore(db).ensure_task(tid, "p", text, run_id=run.id)
        if text == READ:
            assert task["brief"] is None
        if i + 1 < len(turns):
            assert db.finish_execution(
                tid, run.id, "done", "idle", task_status="completed"
            )
            for _ in range(14):
                db.append_message(tid, "assistant", "本地占位")
            assert context_assembler.maybe_compact_history(
                None, db, tid, "p", run.id, last_prompt_tokens=10**8
            )
    db = AgentStore(path)
    assert task_limits(db, tid).get(Effect.APPLY) is live
    assert browser_effect_allowed(db, "p", tid, "apply_live", run.id, True) == (
        live is True and policy == "allow"
    )
    assert evaluate_policy(db, "p", tid, "run_python", {"snapshot_ref": "blank"})[
        0
    ] == ("allow" if model else "deny")


def test_index_agrees_with_live_revocation():
    from app.agent3.design.requirements import revise

    brief = revise(None, GRANT)
    for text, expected in [
        (WITHDRAW, "prohibition"),
        ("重新允许把候选应用到当前模型。", "authorization"),
    ]:
        brief = revise(brief, text)
        assert [
            item["kind"]
            for item in brief["items"]
            if "当前模型" in item["quote"] and not item.get("superseded_by")
        ] == [expected]


@pytest.mark.parametrize("restriction", [WITHDRAW, "后续候选仅限预览。"])
def test_candidate_identity_and_regrant(tmp_path, restriction):
    db = AgentStore(tmp_path / "candidate.db")
    t = db.create_thread("p").id
    run = db.create_run(t).id
    db.append_event(t, "user_message", {"text": GRANT}, run)
    payload = {
        "tool": "run_python",
        "ok": True,
        "data": {
            "candidate_ref": "c",
            "snapshot_sha256": "a" * 64,
            "effect_state": "committed",
        },
    }
    seq = db.append_event(t, "tool_result", payload, run).seq
    assert db.current_candidate(t, run, seq, "c", "a" * 64)
    assert not db.current_candidate(t, run, seq, "other", "a" * 64)
    assert not db.current_candidate(t, run, seq, "c", "b" * 64)
    assert not db.current_candidate(t, "other", seq, "c", "a" * 64)
    db.append_event(t, "user_message", {"text": restriction}, run)
    assert task_limits(db, t)[Effect.APPLY] is False
    assert not db.current_candidate(t, run, seq, "c", "a" * 64)
    db.append_event(t, "user_message", {"text": "重新允许把候选应用到当前模型。"}, run)
    assert task_limits(db, t)[Effect.APPLY]
    assert not db.current_candidate(t, run, seq, "c", "a" * 64)
    fresh = db.append_event(t, "tool_result", payload, run).seq
    assert db.current_candidate(t, run, fresh, "c", "a" * 64)


def test_pause_and_project_grant(tmp_path):
    db = AgentStore(tmp_path / "paused.db")
    t = db.create_thread("p").id
    db.add_grant("p", None, "fs_write:apply_live", "project")
    tasks = EngineeringTaskStore(db)
    for text, expected in [
        (GRANT, "allow"),
        (None, "allow"),
        (WITHDRAW, "deny"),
        (PREVIEW, "ask"),
    ]:
        run = db.create_run(t).id
        if text:
            db.append_event(t, "user_message", {"text": text}, run)
        task = tasks.ensure_task(t, "p", text or "继续上一轮未完成的任务。", run_id=run)
        assert (
            evaluate_policy(db, "p", t, "fs_write", {"action": "apply_live"})[0]
            == expected
        )
        assert "fs_write:apply_live" in db.granted_tools("p", t)
        tasks.update(task["id"], status="paused")
