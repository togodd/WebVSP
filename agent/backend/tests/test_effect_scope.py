"""Focused PR02.2.1 review. Run from agent/backend, with PYTHONPATH=. ."""

import pytest

from app.agent3.governance import browser_effect_allowed, evaluate_policy
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore


GRANT = "设计一架两座教练机，训练60分钟。允许把候选应用到当前模型。"
READ = "只读检查当前已打开的工业模型。读回主翼 MainWing 的总展长、全部部件数和原生 AdvLink 数量，说明信息来自哪里。不修改模型，不创建候选，不替换当前模型，不保存或另存模型文件，不运行气动分析，也不写建模脚本。缺少可读证据就说明缺失。"
NEW = "新项目：设计一架两座纯电飞机，允许从空白开始建模，允许生成候选，给我看外形。"


def two_turns(tmp_path, initial, followup):
    path = tmp_path / "review.sqlite"
    store = AgentStore(path)
    tid = store.create_thread("p").id
    store.save_permission_policy(
        "p", {"live_model_edit": "allow", "isolated_modeling": "allow"}
    )
    for index, text in enumerate((initial, followup)):
        store = AgentStore(path)
        run, receipt, start = store.enqueue_run(
            tid, message={"text": text, "client_message_id": str(index + 1)}
        )
        assert receipt and start and store.claim_queued_run(tid, run.id)
        EngineeringTaskStore(store).ensure_task(tid, "p", text, run_id=run.id)
        if not index:
            assert store.finish_execution(
                tid, run.id, "done", "idle", task_status="completed"
            )
    return AgentStore(path), tid, run.id


@pytest.mark.parametrize(
    "followup,expected_auto",
    [
        ("继续上次设计。后续候选仅限预览。", False),
        ("继续上次设计，接下来只在冻结副本上建模，给我预览。", False),
        ("继续上次设计，但后续候选只用于预览，不应用到当前模型。", False),
        ("继续上次设计，之前的授权保持不变。", True),
    ],
    ids=["preview-only", "frozen-preview", "explicit-ban", "authorized"],
)
def test_live_scope(tmp_path, followup, expected_auto):
    store, tid, run_id = two_turns(tmp_path, GRANT, followup)
    assert (
        evaluate_policy(
            store, "p", tid, "run_python", {"runtime": "vsp", "snapshot_ref": "blank"}
        )[0]
        == "allow"
    )
    assert (
        browser_effect_allowed(store, "p", tid, "apply_live", run_id, True)
        is expected_auto
    )


@pytest.mark.parametrize(
    "followup",
    ["检查尾翼的参数。", "检查同一架飞机的尾翼参数。", "继续检查尾翼的参数。", NEW],
    ids=["inspect", "same-plane", "continue", "explicit-new"],
)
def test_read_scope(tmp_path, followup):
    store, tid, run_id = two_turns(tmp_path, READ, followup)
    assert not browser_effect_allowed(store, "p", tid, "apply_live", run_id, True)
    assert evaluate_policy(store, "p", tid, "inspect_live", {})[0] == "allow"
    blank = evaluate_policy(
        store, "p", tid, "run_python", {"runtime": "vsp", "snapshot_ref": "blank"}
    )[0]
    if followup == NEW:
        assert blank == "allow"
        return
    live = evaluate_policy(
        store, "p", tid, "run_python", {"runtime": "vsp", "snapshot_ref": "live"}
    )[0]
    analysis = evaluate_policy(
        store, "p", tid, "vsp_analyze", {"snapshot_ref": "live"}
    )[0]
    assert (blank, live, analysis) == ("deny", "deny", "deny")


@pytest.mark.parametrize("policy", ["allow", "ask", "deny"])
@pytest.mark.parametrize(
    "followup,eligible",
    [
        ("继续上次设计，给我预览。", True),
        ("继续上次设计。如果仅限预览，效果会怎样？", True),
        ("后续候选仅限预览吗？", True),
        ("继续上次设计。候选只用于预览。", False),
        ("仅在隔离副本上建模。", False),
        ("后续候选仅限预览。", False),
    ],
)
def test_delivery_scope(tmp_path, policy, followup, eligible):
    from app.agent3.effects import Effect, task_limits

    db, tid, run = two_turns(tmp_path, GRANT, followup)
    db.save_permission_policy(
        "p", {"live_model_edit": policy, "isolated_modeling": "allow"}
    )
    assert bool(task_limits(db, tid).get(Effect.APPLY)) == eligible
    assert browser_effect_allowed(db, "p", tid, "apply_live", run, True) == (
        eligible and policy == "allow"
    )
    for tool in ("inspect_live", "run_python", "vsp_render"):
        assert (
            evaluate_policy(db, "p", tid, tool, {"snapshot_ref": "live"})[0] == "allow"
        )


def test_narrowing_is_indexed_and_reversible():
    from app.agent3.design.requirements import revise

    brief = revise(None, GRANT)
    for text, kind in [
        ("后续候选仅限预览。", "prohibition"),
        ("重新允许把候选应用到当前模型。", "authorization"),
    ]:
        brief = revise(brief, text)
        assert [
            i["kind"]
            for i in brief["items"]
            if not i.get("superseded_by")
            and i["kind"] in ("authorization", "prohibition")
        ] == [kind]


def test_ambiguous_turn_expires_grants_without_releasing_denials(tmp_path):
    from app.agent3.effects import Effect, task_limits

    db, tid, run = two_turns(tmp_path, GRANT + "禁止保存模型。", "检查机身参数。")
    limits = task_limits(db, tid)
    assert limits[Effect.SAVE] is False
    assert not limits.get(Effect.APPLY)
    assert not browser_effect_allowed(db, "p", tid, "apply_live", run, True)
