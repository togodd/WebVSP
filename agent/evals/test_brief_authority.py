"""Fixed lifecycle gates. No provider or real project is used."""

import pytest

from app.agent3 import context_assembler as context
from app.agent3.design.requirements import brief_context, revise
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore

BASE = "设计一架教练机，训练60分钟，另备20分钟，"
MODIFY = [BASE + "允许自行修改模型", "禁止自行修改模型"]
RESTORE = [BASE + "允许自行估算载荷", "禁止自行估算载荷", "现在重新允许自行估算载荷"]
ASK = ["任务载荷是多少？"]


def decisions(b):
    return [
        (r["kind"], r["quote"])
        for r in b["items"]
        if r["kind"] in ("authorization", "prohibition") and not r["superseded_by"]
    ]


def apply(*turns):
    b = None
    for i, text in enumerate(turns):
        b = revise(b, text, run_id=str(i))
    return b


@pytest.mark.parametrize(
    "turns,kind,questions",
    [(MODIFY, "prohibition", ASK), (RESTORE, "authorization", [])],
    ids=["P1-01", "P1-02"],
)
@pytest.mark.parametrize(
    "summary", ["", "本地摘要不含权限信息"], ids=["fallback", "local"]
)
def test_review_lifecycle(tmp_path, monkeypatch, turns, kind, questions, summary):
    path = tmp_path / "review.db"
    thread = AgentStore(path).create_thread("p").id

    def send(text, run):
        db = AgentStore(path)
        task = EngineeringTaskStore(db).ensure_task(thread, "p", text, run_id=run)
        db.append_message(thread, "user", text, metadata={"workspace_state": "fixed"})
        reopened = EngineeringTaskStore(AgentStore(path))
        assert reopened.current(thread) == task
        assert reopened.ensure_task(thread, "p", text, run_id=run) == task
        return task["brief"]

    for i, text in enumerate(turns):
        b = send(text, str(i))
        # Exercise frozen metadata from every earlier turn, not only the final turn.
        context.assemble_messages(None, AgentStore(path), thread, "p")
        if i == 0:
            for _ in range(11):
                AgentStore(path).append_message(thread, "assistant", "记录")
    assert decisions(b) == [(kind, turns[-1])]
    assert b["clarify"] == questions
    history = [r for r in b["items"] if r["kind"] in ("authorization", "prohibition")]
    assert [r["superseded_by"] for r in history] == [r["id"] for r in history[1:]] + [
        None
    ]

    def check(block):
        assert block.count("委托 v") == 1
        block = block.split("委托 v", 1)[1].split("\n\n", 1)[0]
        assert f"{kind} " in block and turns[-1] in block
        assert ("任务载荷是多少？" in block) == bool(questions)
        assert not any(f"{r['id']} {r['kind']} " in block for r in history[:-1])
        assert not any(r["quote"] in block.replace(turns[-1], "") for r in history[:-1])

    db = AgentStore(path)
    check(brief_context(b))
    check(context.assemble_messages(None, db, thread, "p")[-1]["content"])
    prompts = []

    def local(state, system, prompt, **kwargs):
        prompts.append(prompt)
        return summary

    monkeypatch.setattr(context, "complete_text", local)
    assert context.maybe_compact_history(
        None, db, thread, "p", "r", last_prompt_tokens=10**8
    )
    assert len(prompts) == 1
    check(prompts[0].split("Active user request:\n")[0])
    db = AgentStore(path)
    check(db.list_messages_since_summary(thread)[-1]["metadata"]["checkpoint_brief"])
    assert EngineeringTaskStore(db).current(thread)["brief"] == b
    check(
        context.assemble_messages(None, db, thread, "p")[-1]["content"].split(
            "<earlier_session_checkpoint>"
        )[0]
    )
    later = send("目前的授权范围是什么？", "next")
    assert later["items"] == b["items"] and later["clarify"] == questions
    check(
        context.assemble_messages(None, AgentStore(path), thread, "p")[-1][
            "content"
        ].split("</earlier_session_checkpoint>")[-1]
    )


@pytest.mark.parametrize("action", ["写入", "保存", "修改", "替换"])
def test_write_transitions(action):
    grant = f"允许自行{action}模型"
    deny = f"禁止自行{action}模型"
    assert decisions(apply(BASE + grant, deny)) == [("prohibition", deny)]
    assert decisions(apply(BASE + deny, grant)) == [("authorization", grant)]
    assert decisions(apply(BASE + grant, deny, grant, grant)) == [
        ("authorization", grant)
    ]


def test_joint_partial_and_unrelated():
    base = "飞机训练一小时，允许自行估算载荷和储备，禁止自行修改模型，可以写脚本"
    denied = apply(base, "禁止自行估算载荷")
    assert denied["clarify"] == ASK
    assert "不含 payload" in brief_context(denied)
    changed = revise(denied, "现在重新允许自行估算载荷")
    assert not changed["clarify"]
    assert "禁止自行估算载荷" not in brief_context(changed)
    assert ("prohibition", "禁止自行修改模型") in decisions(changed)
    assert ("authorization", "可以写脚本") in decisions(changed)
    final = revise(changed, "禁止自行估算储备")
    assert final["clarify"] == ["备份时间另计还是包含在任务时间内？"]
    assert ("authorization", "现在重新允许自行估算载荷") in decisions(final)


def test_joint_denial_partial_restore():
    b = apply("飞机训练一小时，禁止自行估算载荷和储备", "重新允许自行估算载荷")
    assert b["clarify"] == ["备份时间另计还是包含在任务时间内？"]
    assert "限定禁止（不含 payload）" in brief_context(b)
    final = revise(b, "重新允许自行估算储备")
    assert not final["clarify"] and "禁止自行估算" not in brief_context(final)


def test_deny_survives_discussion_and_unspecified_discretion():
    b = apply(*RESTORE[:2])
    for text in [
        "如果允许自行估算载荷会怎样？",
        "是否允许自行估算载荷？",
        "其余你先估",
    ]:
        b = revise(b, text)
        assert b["clarify"] == ASK
        assert ("prohibition", RESTORE[1]) in decisions(b)


def test_same_turn_conflict_is_not_consent():
    for first, last in [
        ("禁止自行估算载荷", "允许自行估算载荷"),
        ("允许自行估算载荷", "禁止自行估算载荷"),
    ]:
        b = apply(BASE + first + "，" + last)
        assert decisions(b) == [("prohibition", "禁止自行估算载荷")]
        assert b["clarify"] == ASK


def test_subobject_and_parent_scope():
    camera = "禁止自行估算相机重量"
    b = apply(BASE + "允许自行估算载荷", camera)
    assert "不含 payload/camera" in brief_context(b) and b["clarify"] == ASK
    b = revise(b, "重新允许自行估算相机重量")
    assert not b["clarify"] and camera not in brief_context(b)
    b = revise(b, "禁止自行估算载荷")
    assert decisions(b) == [("prohibition", "禁止自行估算载荷")]
    b = revise(b, "重新允许自行估算相机重量")
    assert "限定禁止（不含 payload/camera）" in brief_context(b)
    assert b["clarify"] == ASK
    assert revise(b, "目前的授权范围是什么？")["items"] == b["items"]


def test_distinct_write_actions_and_resources():
    b = apply(BASE + "禁止自行修改模型，可以写脚本", "允许自行保存模型")
    assert ("prohibition", "禁止自行修改模型") in decisions(b)
    assert ("authorization", "可以写脚本") in decisions(b)
    assert ("authorization", "允许自行保存模型") in decisions(b)


def test_legacy_conflict_read_is_nonmutating(tmp_path):
    import json

    path = tmp_path / "legacy.db"
    db = AgentStore(path)
    thread = db.create_thread("p").id
    task = EngineeringTaskStore(db).ensure_task(thread, "p", BASE + "允许自行修改模型")
    legacy = apply(*MODIFY)
    legacy["items"][-2]["superseded_by"] = None
    task["brief"] = legacy
    raw = json.dumps(task)
    with db.open_connection(load_vec=False) as conn:
        conn.execute(
            "UPDATE a3_engineering_tasks SET data=? WHERE id=?", (raw, task["id"])
        )
    reopened = EngineeringTaskStore(AgentStore(path))
    expected = [("prohibition", MODIFY[-1])]
    assert decisions(reopened.current(thread)["brief"]) == expected
    with db.open_connection(load_vec=False) as conn:
        assert (
            conn.execute(
                "SELECT data FROM a3_engineering_tasks WHERE id=?", (task["id"],)
            ).fetchone()[0]
            == raw
        )
    reopened.ensure_task(thread, "p", "目前的授权范围是什么？", run_id="next")
    with db.open_connection(load_vec=False) as conn:
        stored = json.loads(
            conn.execute(
                "SELECT data FROM a3_engineering_tasks WHERE id=?", (task["id"],)
            ).fetchone()[0]
        )
    assert decisions(stored["brief"]) == expected


def test_compound_scope_does_not_expand_authority():
    mixed = "允许自行估算载荷和修改模型"
    b = apply(*MODIFY, mixed)
    assert decisions(b) == [("prohibition", MODIFY[-1])]
    assert mixed in b["unmapped"] and b["clarify"] == ASK
    ban = "禁止自行修改模型和保存模型"
    b = apply(MODIFY[0], ban, "允许自行保存模型")
    assert decisions(b) == [("prohibition", ban)]


def test_three_turn_estimate_matrix():
    """Independent two-object oracle: all sequences of six explicit decisions."""
    from itertools import product

    scopes = {
        "载荷": {"payload"},
        "储备": {"reserve"},
        "载荷和储备": {"payload", "reserve"},
    }
    kinds = {"允许": "authorization", "禁止": "prohibition"}
    for turns in product(list(product(kinds, scopes)), repeat=3):
        b = revise(None, "飞机训练一小时")
        expected = {}
        indexed = {}
        for verb, name in turns:
            quote = verb + "自行估算" + name
            indexed[quote] = scopes[name]
            expected.update(dict.fromkeys(scopes[name], kinds[verb]))
            b = revise(b, quote)
        found = {}
        for row in b["items"]:
            if row["superseded_by"] or row["quote"] not in indexed:
                continue
            for obj in indexed[row["quote"]].difference(row["excluded_targets"]):
                assert obj not in found, turns
                found[obj] = row["kind"]
        assert found == expected, turns
        assert (ASK[0] in b["clarify"]) == (
            expected.get("payload") != "authorization"
        ), turns
        assert ("备份时间另计还是包含在任务时间内？" in b["clarify"]) == (
            expected.get("reserve") != "authorization"
        ), turns
