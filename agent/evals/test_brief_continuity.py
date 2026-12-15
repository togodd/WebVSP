"""P1-03: real completed runs, disposable storage, no remote decisions."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.agent3 import context_assembler
from app.agent3.design.requirements import brief_context
from app.agent3.native_loop import NativeRuntime
from app.agent3.provider_client import ModelResponse
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore

BASE = "设计一架教练机，训练60分钟，另备20分钟，"
GRANT = "允许自行估算载荷"
DENY = "禁止自行估算载荷"
RESTORE = "现在重新允许自行估算载荷"
LOCK = "禁止自行修改模型"
ASK = ["任务载荷是多少？"]


@pytest.fixture
def send(tmp_path, monkeypatch):
    path = tmp_path / "runs.db"
    thread = AgentStore(path).create_thread("p").id
    monkeypatch.setattr(
        "app.agent3.memory_extractor.schedule_auto_extract", lambda *a: None
    )
    monkeypatch.setattr(context_assembler, "complete_text", lambda *a, **kw: "本地摘要")
    snapshots = []

    def turn(text, *, compact=False, fresh=False):
        db = AgentStore(path)
        message = dict(text=text, client_message_id=str(len(snapshots) + 1))
        run, receipt, start = db.enqueue_run(thread, message=message)
        assert receipt and start and db.claim_queued_run(thread, run.id)
        answer = ModelResponse(
            content="收到。", finish_reason="stop", model="local-stub"
        )
        with patch(
            "app.agent3.native_loop.stream_chat_completion", return_value=answer
        ) as model:
            NativeRuntime(SimpleNamespace(), db).resume_run(thread, run.id)
            assert model.call_count == 1
            wire = [
                m["content"] for m in model.call_args.args[1] if m["role"] == "user"
            ][-1]
        db = AgentStore(path)
        assert (
            db.get_run(run.id).status == "done"
            and db.get_thread(thread).status == "idle"
        )
        replay, _, start = db.enqueue_run(thread, message=message)
        assert replay.id == run.id and not start
        tasks = EngineeringTaskStore(db)
        current = tasks.current(thread)
        assert tasks.ensure_task(thread, "p", text, run_id=run.id) == current
        with db.open_connection(load_vec=False) as conn:
            rows = [
                json.loads(r[0])
                for r in conn.execute(
                    "SELECT data FROM a3_engineering_tasks WHERE thread_id=? ORDER BY seq",
                    (thread,),
                )
            ]
        assert rows[:-1] == snapshots and rows[-1] == current
        assert current["status"] == "completed"
        previous = snapshots[-1]["brief"] if snapshots and not fresh else None
        snapshots.append(current)
        b = current["brief"]
        assert b and b["revision"] == (previous["revision"] + 1 if previous else 1)
        assert b["inputs"] == (previous["inputs"] if previous else []) + [text]
        assert b["run_ids"] == (previous["run_ids"] if previous else []) + [run.id]
        assert brief_context(b) in wire and text in wire
        if not fresh:
            assert b["scope"] == "authorized_design"
        if compact:
            for _ in range(8):
                db.append_message(thread, "assistant", "本地占位")
            assert context_assembler.maybe_compact_history(
                None, db, thread, "p", run.id, last_prompt_tokens=10**8
            )
            assert AgentStore(path).list_messages_since_summary(thread)[-1]["metadata"][
                "checkpoint_brief"
            ] == brief_context(b)
        return b

    return turn


def check(b, permissions, questions, minutes=60, reserve=True):
    live = [i for i in b["items"] if not i["superseded_by"]]
    assert sorted(
        (i["subject"], i["value"]) for i in live if i["value"] is not None
    ) == [("duration", minutes)] + ([("reserve", 20)] if reserve else [])
    assert [
        (i["kind"], i["quote"])
        for i in live
        if i["kind"] in {"authorization", "prohibition"}
    ] == permissions
    assert b["clarify"] == questions


@pytest.mark.parametrize("compact", [False, True])
def test_regrant_then_revoke(send, compact):
    check(send(BASE + GRANT + "。"), [("authorization", GRANT)], [])
    check(send(DENY + "。", compact=compact), [("prohibition", DENY)], ASK)
    restored = send(RESTORE + "。")
    check(restored, [("authorization", RESTORE)], [])
    assert DENY not in brief_context(restored)
    final = send(DENY + "。")
    check(final, [("prohibition", DENY)], ASK)
    history = [
        i for i in final["items"] if i["kind"] in {"authorization", "prohibition"}
    ]
    assert [i["superseded_by"] for i in history] == [i["id"] for i in history[1:]] + [
        None
    ]


def test_query_after_model_lock(send):
    send(BASE + "允许自行修改模型。")
    before = send(LOCK + "。")
    check(before, [("prohibition", LOCK)], ASK)
    after = send("目前的授权范围是什么？")
    assert after["items"] == before["items"] and after["clarify"] == ASK


def test_partial_restore(send):
    joint = "允许自行估算载荷和储备"
    send("设计一架教练机，训练60分钟，" + joint + "，" + LOCK + "，可以写脚本。")
    send(DENY + "。")
    b = send(RESTORE + "。")
    check(
        b,
        [
            ("authorization", joint),
            ("prohibition", LOCK),
            ("authorization", "可以写脚本"),
            ("authorization", RESTORE),
        ],
        [],
        reserve=False,
    )
    assert next(i for i in b["items"] if i["quote"] == joint)["excluded_targets"] == [
        "payload"
    ]


def test_correction(send):
    send(BASE + LOCK + "。")
    check(send("更正：训练改为45分钟。"), [("prohibition", LOCK)], ASK, 45)


@pytest.mark.parametrize(
    "text",
    [
        "新项目：设计一架飞机，训练45分钟。",
        "新项目：设计一架飞机，训练改为45分钟。",
        "设计一架新飞机，训练45分钟，允许自行修改模型。",
        "设计另一款飞机，训练45分钟，允许自行修改模型。",
    ],
)
def test_new_design(send, text):
    send(BASE + GRANT + "，" + LOCK + "。")
    b = send(text, fresh=True)
    permissions = [("authorization", "允许自行修改模型")] if "允许" in text else []
    check(b, permissions, ASK + ["备份时间另计还是包含在任务时间内？"], 45, False)


def test_negated_redesign_is_correction(send):
    send(BASE + GRANT + "，" + LOCK + "。")
    b = send("不要重新设计，只改训练时间，训练改为45分钟。")
    check(b, [("authorization", GRANT), ("prohibition", LOCK)], [], 45)
