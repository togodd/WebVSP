"""Known offline review cases. Always inspect the reopened task, not only the return value."""

import pytest

from app.agent3 import context_assembler as context
from app.agent3.design.requirements import brief_context
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore


@pytest.fixture
def submit(tmp_path):
    path = tmp_path / "review.db"

    def turn(text, run):
        EngineeringTaskStore(AgentStore(path)).ensure_task("t", "p", text, run_id=run)
        return EngineeringTaskStore(AgentStore(path)).current("t")["brief"]

    return turn


def current(brief):
    rows = {
        r["object_key"] or r["subject"]: r
        for r in brief["items"]
        if not r["superseded_by"] and r["value"] is not None
    }

    assert len(rows) == sum(
        r["value"] is not None and not r["superseded_by"] for r in brief["items"]
    )
    return rows


@pytest.mark.parametrize(
    "initial,question,change,key,value",
    [
        (
            "机组160公斤，相机40公斤",
            "先不改，能否把相机改为60公斤？",
            "确认相机改为60公斤",
            "camera",
            60,
        ),
        (
            "整机翼展14米，机身长7米",
            "先不改，翼展改为12米可行吗",
            "翼展改为12米",
            "span",
            12,
        ),
        (
            "机组135公斤，相机35公斤",
            "只问可行性，不要修改原要求。如果相机改为60公斤……",
            "相机改为60公斤",
            "camera",
            60,
        ),
        (
            "整机训练50分钟，另备15分钟",
            "假如训练延长至70分钟，另备25分钟呢？",
            "训练改为70分钟",
            "duration",
            70,
        ),
        (
            "整机训练42分钟，另备18分钟",
            "备份调整为30分钟？",
            "确定备份调整为30分钟",
            "reserve",
            30,
        ),
        ("飞机翼展15米", "暂不调整翼展到18米", "翼展改为18米", "span", 18),
        (
            "整机机组144公斤",
            "机组换成180公斤的话，重心会怎样？",
            "机组换成180公斤",
            "crew",
            180,
        ),
        (
            "飞机训练48分钟",
            "只评估训练改为65分钟的可行性",
            "训练改为65分钟",
            "duration",
            65,
        ),
    ],
)
def test_nonbinding_then_confirm(submit, initial, question, change, key, value):
    first = submit(initial, "a")
    asked = submit(question, "b")
    assert current(asked) == current(first)
    assert asked["inputs"][-1] == question
    assert asked["clarify"] == first["clarify"]
    assert submit(question, "b") == asked
    changed = submit(change, "c")
    assert current(changed)[key]["value"] == value
    assert all(current(changed)[k] == r for k, r in current(first).items() if k != key)


@pytest.mark.parametrize(
    "change,affected",
    [
        ("更正：带两名机组共170公斤及60公斤相机", {"crew", "camera"}),
        ("翼展改为12至14米", {"span"}),
        ("训练时间改为45到55分钟", {"duration"}),
        ("另备时间改为十到二十分钟", {"reserve"}),
        ("翼展改为13米，翼展改为15米", {"span"}),
        ("改为9米", {"length", "span"}),
    ],
)
def test_pending_scope_and_resolution(submit, change, affected):
    first = submit(
        "机组160公斤，相机40公斤，行李21公斤，翼展17米，机身长8米，训练60分钟，另备16分钟",
        "a",
    )
    pending = submit(change, "b")
    assert {k: r["value"] for k, r in current(pending).items()} == {
        k: r["value"] for k, r in current(first).items()
    }
    assert {
        k for k, r in current(pending).items() if r.get("review_quotes")
    } == affected
    assert pending["clarify"] and len(pending["clarify"]) == 1
    probe = submit("如果翼展改为11米会怎样？", "c")
    assert current(probe) == current(pending)
    resolved = submit(
        "相机改为60公斤，翼展改为14米，另备20分钟，训练改为55分钟，机身长改为9米", "d"
    )
    assert {
        k for k, r in current(resolved).items() if r.get("review_quotes")
    } == affected & {"crew"}
    assert not submit("机组改为170公斤", "e")["clarify"]


def test_pending_evidence_in_wire_and_checkpoint(tmp_path, monkeypatch):
    db = AgentStore(tmp_path / "review.db")
    thread = db.create_thread("p").id
    tasks = EngineeringTaskStore(db)
    tasks.ensure_task(thread, "p", "机组160公斤，相机40公斤，行李21公斤", run_id="a")
    text = "带两名机组共170公斤及60公斤相机"
    tasks.ensure_task(thread, "p", text, run_id="b")
    db = AgentStore(tmp_path / "review.db")
    brief = EngineeringTaskStore(db).current(thread)["brief"]
    db.append_message(
        thread,
        "tool",
        '{"data":{"evidence_map":{"mass":"prior-mass"}}}',
        tool_name="vsp_analyze",
        ok=True,
        tool_call_id="history",
    )
    for _ in range(6):
        db.append_message(
            thread, "user", "检查质量", metadata={"workspace_state": "fixed"}
        )
        db.append_message(thread, "assistant", "已有历史质量回执")
    db.append_message(thread, "user", text, metadata={"workspace_state": "fixed"})
    wire = context.assemble_messages(None, db, thread, "p")[-1]["content"]
    assert "hard payload/camera" not in wire and "hard payload/baggage" in wire
    assert "旧证据待核" in wire and text in wire
    assert "旧证据待核" in brief_context(brief)
    monkeypatch.setattr(context, "complete_text", lambda *a, **kw: "历史质量已核实")
    assert context.maybe_compact_history(
        None, db, thread, "p", "r", last_prompt_tokens=10**8
    )
    summary = db.list_messages_since_summary(thread)[-1]["content"]
    assert "Verified Active Refs" not in summary
    assert "prior-mass" in summary
    assert "旧证据待核" in summary and "camera" in summary


def test_independent_confirmation_and_hypothesis(submit):
    submit("整机机组150公斤，相机30公斤，翼展12米", "a")
    result = submit(
        "确认机组改为162公斤。若相机改为50公斤，翼展增至14米，能否满足要求？", "b"
    )
    assert {k: r["value"] for k, r in current(result).items()} == {
        "crew": 162,
        "camera": 30,
        "span": 12,
    }
    assert not result["clarify"]


@pytest.mark.parametrize(
    "text",
    [
        "假设相机载荷为67公斤",
        "先不修改。把相机改为67公斤试试看",
        "仅作比较，相机67公斤",
        "相机改为67公斤可行不",
        "不把相机改为67公斤",
        "只问可行性。相机改为67公斤，看看结果",
    ],
)
def test_exploration_not_binding(submit, text):
    initial = submit("机组160公斤，相机40公斤", "a")
    assert current(submit(text, "b")) == current(initial)


def test_explicit_change_with_unrelated_hold(submit):
    submit("机组160公斤，相机40公斤", "a")
    changed = submit("机组不改，确认相机改为63公斤", "b")
    assert current(changed)["camera"]["value"] == 63
    assert current(changed)["crew"]["value"] == 160


def test_no_questions_does_not_make_uncertain_evidence_valid(submit):
    submit("整机翼展10米，不用问", "a")
    uncertain = submit("翼展改为11到13米", "b")
    assert not uncertain["clarify"]
    assert current(uncertain)["span"]["review_quotes"]
    assert "旧证据待核" in brief_context(uncertain)


def test_followup_after_completion(tmp_path, submit):
    initial = submit("机组160公斤，相机40公斤", "a")
    store = EngineeringTaskStore(AgentStore(tmp_path / "review.db"))
    store.update(store.current("t")["id"], status="completed")
    assert current(submit("如果相机增至70公斤，是否超重？", "b")) == current(initial)


def test_resolved_quotes_not_reintroduced_as_open(submit):
    submit("飞机翼展15米", "a")
    submit("翼展改为16至18米", "b")
    result = submit("确认翼展改为17米", "c")
    assert "16至18米" in str(result["inputs"])
    assert "16至18米" not in brief_context(result)
    assert "旧证据待核" not in brief_context(result)


def test_unresolved_without_digits_and_answer_claim(tmp_path, submit):
    submit("机组160公斤，相机40公斤", "a")
    pending = submit("相机改为新版标称重量", "b")
    assert current(pending)["camera"]["review_quotes"]
    store = EngineeringTaskStore(AgentStore(tmp_path / "review.db"))
    for i, response in enumerate(["相机按70公斤可行吗？", "确认相机改为48公斤"]):
        q = store.create_question("t", "b", str(i), {"question": "确认相机重量"})
        store.answer_question(q["id"], [], response)
        assert store.claim_answers("b")
        assert not store.claim_answers("b")
        row = current(
            EngineeringTaskStore(AgentStore(tmp_path / "review.db")).current("t")[
                "brief"
            ]
        )["camera"]
        assert row["value"] == [40, 48][i]
        assert bool(row["review_quotes"]) == (i == 0)


def test_repeated_measurement_is_not_a_change(submit):
    first = submit("整机训练50分钟，另备15分钟，相机38公斤", "a")
    for i, text in enumerate(
        [
            "想知道把训练改为62分钟的影响",
            "请评估相机改为53公斤的影响",
            "先不改，比较一下训练65分钟和备份20分钟",
        ]
    ):
        assert current(submit(text, str(i))) == current(first)


def test_hypothesis_cannot_revoke_existing_authority(submit):
    first = submit("飞机一小时，允许自行估算载荷", "a")
    asked = submit("如果禁止自行估算载荷，相机按60公斤会怎样？", "b")
    assert asked["items"] == first["items"]
    assert asked["clarify"] == first["clarify"]


def test_nonbinding_clauses_do_not_break_explicit_correction(submit):
    submit("飞机翼展13米，机身长7米", "a")
    result = submit("确认翼展改为15米，机身长改为8米可行吗？", "b")
    assert current(result)["span"]["value"] == 15
    assert current(result)["length"]["value"] == 7
