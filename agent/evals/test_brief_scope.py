"""Offline scope checks. Examples are constructed, not unseen evaluation inputs."""

import pytest

from app.agent3 import context_assembler as context
from app.agent3.design.requirements import revise
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore

BASE = "整机翼展14米，机身长7米，训练55分钟，允许自行估算载荷，允许自行估算储备"


def active(brief, kind):
    return [
        r["quote"]
        for r in brief["items"]
        if not r["superseded_by"] and r["kind"] == kind
    ]


def values(brief):
    return sorted(
        (r["subject"], r["value"])
        for r in brief["items"]
        if r["value"] is not None and not r["superseded_by"] and not r["review_quotes"]
    )


def test_confirm_before_question_without_quantity():
    result = revise(revise(None, BASE), "确认翼展改为16米，能否满足起降要求？")
    assert values(result) == [("duration", 55), ("length", 7), ("span", 16)]


def test_withdraw_before_hypothesis():
    result = revise(
        revise(None, BASE), "撤回自行估算载荷的授权，如果训练改为一小时，续航够吗？"
    )
    assert active(result, "authorization") == ["允许自行估算储备"]
    assert result["clarify"] == ["任务载荷是多少？"]


def test_prohibition_inside_discussion():
    result = revise(
        revise(None, BASE),
        "假设以下限制：禁止自行估算载荷；禁止自行估算储备，能否完成？",
    )
    assert not active(result, "prohibition")
    assert not result["clarify"]


@pytest.mark.parametrize("sep", ["，", ",", "；", "。", "\n"])
@pytest.mark.parametrize(
    "probe",
    [
        "如果机身长改为9米，重心如何",
        "能否满足起降要求",
        "能否在20米每秒时起飞",
        "只问可行性，机身长改为9米会怎样",
    ],
)
@pytest.mark.parametrize("reverse", [True, False])
def test_independent_order_and_punctuation(sep, probe, reverse):
    decision = "正式确认翼展改为16米"
    text = sep.join([probe, decision] if reverse else [decision, probe + "？"])
    result = revise(revise(None, BASE), text)
    assert values(result) == [("duration", 55), ("length", 7), ("span", 16)]
    assert all("确认翼展" not in d["quote"] for d in result["discussions"])
    assert not result["clarify"]


@pytest.mark.parametrize("sep", ["，", ",", "；", "。", "\n"])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize(
    "decision", ["撤回自行估算载荷的授权", "不再允许自行估算载荷", "禁止自行估算载荷"]
)
def test_authority_locality(sep, reverse, decision):
    probe = "如果禁止自行估算储备，续航会怎样？"
    result = revise(
        revise(None, BASE),
        sep.join([probe, decision] if reverse else [decision, probe]),
    )
    assert active(result, "authorization") == ["允许自行估算储备"]
    assert active(result, "prohibition") == [decision]
    assert result["clarify"] == ["任务载荷是多少？"]
    assert all(decision not in d["quote"] for d in result["discussions"])


@pytest.mark.parametrize("sep", ["，", ",", "；", "。", "\n"])
def test_conditional_scope_and_number_invariance(sep):
    for tail in ["是否还能起飞？", "能否按60分钟训练？", "可以吗？"]:
        text = sep.join(["假设以下限制：禁止自行估算载荷", "禁止自行估算储备", tail])
        first = revise(None, BASE)
        result = revise(first, text)
        assert first["items"] == result["items"]
        assert not result["clarify"]


@pytest.mark.parametrize(
    "question",
    [
        "能否撤回自行估算载荷的授权？",
        "撤回自行估算载荷的授权可以吗？",
        "是否禁止自行估算载荷？",
        "如果撤回自行估算载荷的授权，能否继续？",
        "假设禁止自行估算载荷，确认翼展改为18米会怎样？",
        "确认翼展改为18米，可行吗？",
        "只问可行性，禁止自行估算载荷，能否继续？",
    ],
)
def test_discussion_only(question):
    first = revise(None, BASE)
    result = revise(first, question)
    assert first["items"] == result["items"]
    assert not result["clarify"]


def test_grant_before_separate_question():
    first = revise(None, "飞机训练一小时")
    result = revise(first, "允许自行估算载荷，如果储备改为25分钟会如何？")
    assert active(result, "authorization") == ["允许自行估算载荷"]
    assert result["clarify"] == ["备份时间另计还是包含在任务时间内？"]


def test_shared_grant_partial_withdrawal():
    first = revise(None, "整机训练45分钟，允许自行估算载荷和储备")
    result = revise(first, "撤回对载荷的估算授权，如果把训练改为50分钟呢？")
    assert result["clarify"] == ["任务载荷是多少？"]
    assert active(result, "prohibition") == ["撤回对载荷的估算授权"]


def test_scoped_reopen_wire_and_compaction(tmp_path, monkeypatch):
    path = tmp_path / "scope.db"
    db = AgentStore(path)
    thread = db.create_thread("p").id
    text = "确认翼展改为16米，撤回自行估算载荷的授权，如果禁止自行估算储备，能否继续？"
    for i, turn in enumerate([BASE, text]):
        db = AgentStore(path)
        EngineeringTaskStore(db).ensure_task(thread, "p", turn, run_id=str(i))
        db.append_message(thread, "user", turn, metadata={"workspace_state": "fixed"})
        if not i:
            for _ in range(11):
                db.append_message(thread, "assistant", "历史对话")
    db = AgentStore(path)
    brief = EngineeringTaskStore(db).current(thread)["brief"]
    assert values(brief) == [("duration", 55), ("length", 7), ("span", 16)]
    assert brief["clarify"] == ["任务载荷是多少？"]
    prompts = []

    def summarize(state, system, prompt, **kwargs):
        prompts.append(prompt)
        return "摘要未包含授权细节"

    monkeypatch.setattr(context, "complete_text", summarize)
    wire = context.assemble_messages(None, db, thread, "p")[-1]["content"]
    assert context.maybe_compact_history(
        None, db, thread, "p", "r", last_prompt_tokens=10**8
    )
    db = AgentStore(path)
    summary = db.list_messages_since_summary(thread)[-1]["content"]
    after = context.assemble_messages(None, db, thread, "p")[-1]["content"]
    assert len(prompts) == 1
    for block in [wire, prompts[0], summary, after]:
        assert "hard span =16m" in block
        assert "authorization discretion (request) 允许自行估算储备" in block
        assert "authorization discretion (request) 允许自行估算载荷" not in block
        assert "prohibition locked" in block and "任务载荷是多少？" in block
        assert "仅讨论" in block
    assert EngineeringTaskStore(db).current(thread)["brief"] == brief


@pytest.mark.parametrize(
    "probe",
    [
        "翼展改为16米，是否可行？",
        "撤回自行估算载荷的授权，是否可以？",
        "如果按备选方案，撤回自行估算载荷的授权，是否可行？",
        "假设以下条件：机身长8米，撤回自行估算载荷的授权，能否完成？",
        "只问可行性，撤回自行估算载荷的授权会怎样？",
        "如果机身长改为8米，禁止自行估算载荷，能否完成？",
    ],
)
def test_embedded_actions_are_not_decisions(probe):
    first = revise(None, BASE)
    result = revise(first, probe)
    assert first["items"] == result["items"]
    assert not result["clarify"]


@pytest.mark.parametrize(
    "probe", ["能否禁止自行估算载荷？", "撤回自行估算载荷的授权可以吗？"]
)
def test_initial_authority_question(probe):
    result = revise(None, "飞机训练一小时，" + probe)
    assert not active(result, "authorization") and not active(result, "prohibition")
    assert values(result) == [("duration", 60)]


def test_followup_revoke_after_completion(tmp_path):
    path = tmp_path / "after.db"
    store = EngineeringTaskStore(AgentStore(path))
    original = store.ensure_task("t", "p", BASE, run_id="a")
    store.update(original["id"], status="completed")
    store.ensure_task(
        "t", "p", "撤回对载荷的估算授权，如果禁止估算储备会怎样？", run_id="b"
    )
    result = EngineeringTaskStore(AgentStore(path)).current("t")["brief"]
    assert result["clarify"] == ["任务载荷是多少？"]
    assert active(result, "authorization") == ["允许自行估算储备"]
    assert values(result) == values(original["brief"])


def test_estimation_withdrawal_does_not_revoke_writing():
    first = revise(None, "飞机训练一小时，允许自行估算载荷，可以写脚本")
    changed = revise(first, "撤回自行估算载荷的授权，如果翼展变小呢？")
    assert active(changed, "authorization") == ["可以写脚本"]


def test_distinct_object_authorities():
    first = revise(None, "飞机训练一小时，允许自行估算相机重量，允许自行估算行李重量")
    changed = revise(first, "禁止自行估算相机重量，如果行李变轻呢？")
    assert active(changed, "authorization") == ["允许自行估算行李重量"]
    assert "任务载荷是多少？" in changed["clarify"]


@pytest.mark.parametrize(
    "text",
    [
        "把翼展改为18米，能否满足起降要求？",
        "把翼展改为18米，能否在20米每秒时起飞？",
        "如果先减小机身长度，确认翼展改为18米，能满足起降要求吗？",
    ],
)
def test_no_commitment_in_unconfirmed_proposal(text):
    first = revise(None, BASE)
    assert revise(first, text)["items"] == first["items"]


@pytest.mark.parametrize("suffix", ["如果禁止自行估算载荷，航时够吗？", "能否继续？"])
def test_revoke_combined_grant_in_steps(suffix):
    from app.agent3.design.requirements import brief_context

    first = revise(None, "整机训练一小时，允许自行估算载荷和储备")
    partial = revise(first, "撤回储备的估算授权，" + suffix)
    assert partial["clarify"] == ["备份时间另计还是包含在任务时间内？"]
    assert "不含 reserve" in brief_context(partial)
    final = revise(partial, "取消载荷的估算授权")
    assert not active(final, "authorization")
    assert len(final["clarify"]) == 2


def test_discussion_scope_after_compacted_turn(tmp_path, monkeypatch):
    db = AgentStore(tmp_path / "scope.db")
    thread = db.create_thread("p").id
    store = EngineeringTaskStore(db)
    store.ensure_task(thread, "p", BASE, run_id="a")
    db.append_message(thread, "user", BASE, metadata={"workspace_state": "fixed"})
    for _ in range(11):
        db.append_message(thread, "assistant", "记录")
    monkeypatch.setattr(context, "complete_text", lambda *a, **k: "")
    assert context.maybe_compact_history(
        None, db, thread, "p", "r", last_prompt_tokens=10**8
    )
    initial = context.assemble_messages(None, db, thread, "p")[-1]["content"]
    assert initial.count("authorization discretion (request) 允许自行估算载荷") == 1
    turn = "撤回自行估算载荷的授权，假设禁止自行估算储备，能否完成？"
    store.ensure_task(thread, "p", turn, run_id="b")
    db.append_message(thread, "user", turn, metadata={"workspace_state": "fixed"})
    wire = context.assemble_messages(None, db, thread, "p")[-1]["content"]
    assert "任务载荷是多少？" in wire
    assert "authorization discretion (request) 允许自行估算载荷" not in wire
