"""Offline acceptance cases. Inspect every active row, not last-wins projections."""

from app.agent3.design.requirements import brief_context, revise
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore


def active(brief):
    return [r for r in brief["items"] if not r["superseded_by"]]


def numbers(brief):
    return sorted(
        (r["subject"], r["value"]) for r in active(brief) if r["value"] is not None
    )


def test_return_to_previous_correction(tmp_path):
    path = tmp_path / "turn.db"
    store = EngineeringTaskStore(AgentStore(path))
    a, b = "更正：训练改为52分钟", "更正：训练改为38分钟"
    for text in ["设计一架飞机，训练40分钟，另备12分钟", a, b, a]:
        store.ensure_task("t", "p", text)
    brief = EngineeringTaskStore(AgentStore(path)).current("t")["brief"]
    assert numbers(brief) == [("duration", 52), ("reserve", 12)]
    assert brief["revision"] == 4
    assert "38min" not in brief_context(brief)


def test_multiple_dimensions_one_clause():
    brief = revise(None, "设计整机，机身长8.4米翼展13.2米且主翼面积19平方米")
    assert numbers(brief) == [("length", 8.4), ("span", 13.2), ("wing_area", 19)]


def test_no_consent_by_negation():
    brief = revise(None, "整机续航评估一小时，未授权自行估算载荷，不准自行写入。")
    assert not [r["quote"] for r in active(brief) if r["kind"] == "authorization"]
    assert brief["clarify"]
    assert any(
        r["subject"] == "write" and r["kind"] == "prohibition" for r in active(brief)
    )


def test_distinct_payload_objects():
    brief = revise(
        None,
        "设计一架飞机，机组共152公斤和相机48公斤，另带行李22公斤，起飞质量880公斤。",
    )
    assert numbers(brief) == [
        ("loaded_mass", 880),
        ("payload", 22),
        ("payload", 48),
        ("payload", 152),
    ]
    assert (
        len({r["object_key"] for r in active(brief) if r["subject"] == "payload"}) == 3
    )


def test_local_change_does_not_erase_siblings():
    first = revise(None, "整机机组140公斤，商载82公斤，翼展12米，机身长7米")
    result = revise(first, "仅将机组改为154公斤，其他不变", "correction")
    assert numbers(result) == [
        ("length", 7),
        ("payload", 82),
        ("payload", 154),
        ("span", 12),
    ]
    old = next(r for r in result["items"] if r["value"] == 140)
    assert old["superseded_by"] == next(
        r["id"] for r in active(result) if r["value"] == 154
    )


def test_time_and_reserve_local_change():
    first = revise(None, "飞机训练55分钟并留18分钟备份")
    result = revise(first, "只把备份从18分钟改为23分钟", "correction")
    assert numbers(result) == [("duration", 55), ("reserve", 23)]
    assert "18分钟" not in brief_context(result)


def test_user_turn_identity_survives_reopen_and_replay(tmp_path):
    path = tmp_path / "id.db"
    a = "整机翼展11米"
    b = "更正：翼展改为14米"

    def submit(text, run):
        return EngineeringTaskStore(AgentStore(path)).ensure_task(
            "t", "p", text, run_id=run
        )

    submit(a, "first")
    second = submit(b, "second")
    assert submit(a, "first") == second
    third = submit(a, "third")
    assert numbers(third["brief"]) == [("span", 11)]
    assert submit(b, "second") == third
    assert submit(a, "third") == third
    assert third["brief"]["revision"] == 3


def test_answer_claim_is_not_text_deduplication(tmp_path):
    store = EngineeringTaskStore(AgentStore(tmp_path / "q.db"))
    store.ensure_task("t", "p", "设计整机，另备15分钟")
    for i, minutes in enumerate([27, 33, 27]):
        q = store.create_question("t", "run", str(i), {"question": "另备多久？"})
        store.answer_question(q["id"], [], f"另备{minutes}分钟")
        assert store.claim_answers("run")
        assert not store.claim_answers("run")
    final = store.current("t")["brief"]
    assert numbers(final) == [("reserve", 27)]
    assert final["revision"] == 4


def test_authorization_withdrawal_restores_question():
    initial = revise(None, "整机训练一小时，允许自行估算载荷")
    changed = revise(initial, "不再允许自行估算载荷", "correction")
    assert not any(r["kind"] == "authorization" for r in active(changed))
    assert any("载荷" in s for s in changed["clarify"])


def test_denied_scope_and_double_negative():
    initial = revise(None, "仅评估指定方案，整机翼展12米")
    changed = revise(initial, "不要从零设计一架飞机，不禁止自行估算")
    assert changed["scope"] == "specified_candidate"
    assert "不禁止自行估算" in changed["unmapped"]
    assert not any(r["kind"] == "authorization" for r in active(changed))


def test_legacy_payload_correction():
    old = revise(None, "飞机机组共145公斤")
    old.pop("run_ids")
    for row in old["items"]:
        row.pop("object_key")
    changed = revise(old, "机组改为158公斤", "correction")
    assert numbers(changed) == [("payload", 158)]
    assert "payload/crew" in brief_context(changed)


def test_stress_contract():
    from brief_stress import evaluate

    rows = evaluate()
    errors = [r for r in rows if r["status"] == "错误解析"]
    assert not errors, errors
    for group, minimum in [("baseline", 21), ("edges", 1), ("recorded", 3)]:
        assert (
            sum(r["group"] == group and r["status"] == "正确解析" for r in rows)
            >= minimum
        )


def test_pending_result_reuses_native_turn(tmp_path):
    from types import SimpleNamespace

    from app.agent3.models import ToolResult
    from app.agent3.native_loop import NativeRuntime

    store = EngineeringTaskStore(AgentStore(tmp_path / "pending.db"))
    runtime = SimpleNamespace(
        tasks=store, _request_text="飞机翼展12米", _run_id="first"
    )
    store.ensure_task("t", "p", runtime._request_text, run_id="first")
    new = store.ensure_task("t", "p", "翼展改为15米", run_id="second")
    result = ToolResult(call_id="tc", ok=True, summary="offline", data={})
    NativeRuntime._stash_pending_pinned_result(runtime, "t", "p", "tc", result)
    assert store.current("t")["brief"] == new["brief"]
    assert (
        NativeRuntime._pop_pending_pinned_result(runtime, "t", "tc").summary
        == "offline"
    )


def test_local_permission_and_ambiguous_question():
    first = revise(None, "飞机训练一小时，允许自行估算载荷，是否允许自行写入？")
    assert not any(
        "写入" in r["quote"] for r in active(first) if r["kind"] == "authorization"
    )
    assert len(first["clarify"]) == 1 and "备份" in first["clarify"][0]
    changed = revise(first, "不准自行估算储备")
    assert any(
        "载荷" in r["quote"] for r in active(changed) if r["kind"] == "authorization"
    )


def test_negated_old_time_identifies_only_one_slot():
    first = revise(None, "整机训练75分钟，另备16分钟")
    changed = revise(first, "更正：不是16分钟，改为21分钟", "correction")
    assert numbers(changed) == [("duration", 75), ("reserve", 21)]
    assert (
        next(r for r in active(changed) if r["subject"] == "reserve")["condition"]
        == "任务以外"
    )


def test_write_script_not_permission_to_replace_model():
    brief = revise(None, "整机建模，可以写脚本，不要替换当前模型")
    assert [r["quote"] for r in active(brief) if r["kind"] == "authorization"] == [
        "可以写脚本"
    ]
    assert any(
        r["subject"] == "write" and r["kind"] == "prohibition" for r in active(brief)
    )


def test_numeric_variations_and_quote_provenance():
    # Deterministic transformations of business templates, with independent numbers.
    for span, length, crew, camera in [
        (9.1, 5.2, 103, 27),
        (23.6, 12.7, 246, 61),
        (17, 8, 173, 42),
    ]:
        for join in ["，", "和", ""]:
            text = f"整机翼展{span}米{join}机身长{length}米，机组{crew}公斤{join}相机{camera}公斤"
            first = revise(None, text, run_id="one")
            assert numbers(first) == [
                ("length", length),
                ("payload", camera),
                ("payload", crew),
                ("span", span),
            ]
            for i, amount in enumerate([camera + 3, camera - 2, camera]):
                correction = f"仅相机改为{amount}公斤"
                first = revise(first, correction, "correction", run_id=str(i))
            assert numbers(first) == [
                ("length", length),
                ("payload", camera),
                ("payload", crew),
                ("span", span),
            ]
            assert all(
                any(r["quote"] in t for t in first["inputs"]) for r in first["items"]
            )


def test_completed_task_correction_and_replay(tmp_path):
    path = tmp_path / "complete.db"
    store = EngineeringTaskStore(AgentStore(path))
    initial = store.ensure_task("t", "p", "整机翼展12米，机身长6米", run_id="one")
    store.update(initial["id"], status="completed")
    changed = store.ensure_task("t", "p", "更正：翼展改为14米", run_id="two")
    assert changed["id"] != initial["id"]
    assert numbers(changed["brief"]) == [("length", 6), ("span", 14)]
    reopened = EngineeringTaskStore(AgentStore(path))
    assert reopened.ensure_task("t", "p", "更正：翼展改为14米", run_id="two") == changed
    assert numbers(reopened.get(initial["id"])["brief"]) == [
        ("length", 6),
        ("span", 12),
    ]


def test_stale_question_cannot_overwrite_new_turn(tmp_path):
    import pytest

    from app.agent3.task_state import TaskStateError

    store = EngineeringTaskStore(AgentStore(tmp_path / "stale.db"))
    store.ensure_task("t", "p", "飞机训练一小时", run_id="first")
    q = store.create_question("t", "first", "ask", {"question": "载荷？"})
    store.ensure_task("t", "p", "机组改为168公斤", run_id="next")
    with pytest.raises(TaskStateError, match="stale question"):
        store.answer_question(q["id"], [], "机组140公斤")
    assert numbers(store.current("t")["brief"]) == [("duration", 60), ("payload", 168)]


def test_polite_denials_are_not_grants():
    for clause in [
        "请勿自行假设载荷",
        "没有允许自行写入",
        "不让你自行估计储备",
        "未获授权自行调整任务时间",
        "暂不考虑自行估算",
    ]:
        brief = revise(None, "整机飞行一小时，" + clause)
        assert not any(r["kind"] == "authorization" for r in active(brief)), clause
        assert brief["clarify"]


def test_permission_question_does_not_expand_scope():
    original = revise(None, "只读评估指定方案，飞机翼展12米")
    changed = revise(original, "是否允许从零设计一架飞机？")
    assert changed["scope"] == "specified_candidate"
    assert not any(r["kind"] == "authorization" for r in active(changed))
    assert "是否允许从零设计一架飞机" in changed["unmapped"]
