import re
from pathlib import Path

from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore

SUITE = (
    Path(__file__).resolve().parents[2]
    / "web/frontend/scripts/e2e/e2e-agent-real-llm-suite.mjs"
).read_text()


def brief(name):
    return re.search(
        rf"'{name}', \{{\s*prompt: '([^']+)',\s*reply: '([^']+)'", SUITE
    ).groups()


def active(task):
    return {r["subject"]: r for r in task["brief"]["items"] if not r["superseded_by"]}


def test_clarification_and_correction(tmp_path):
    path = tmp_path / "case.db"
    store = EngineeringTaskStore(AgentStore(path))
    prompt, reply = brief("trainer")
    task = store.ensure_task("t", "p", prompt)
    assert "payload" not in active(task) and "reserve" not in active(task)
    assert active(task)["duration"]["kind"] == "evaluation"
    assert task["brief"]["clarify"]
    q = store.create_question("t", "r", "ask", {"question": "载荷与储备？"})
    store.answer_question(q["id"], [], reply)
    store.claim_answers("r")
    saved = EngineeringTaskStore(AgentStore(path)).current("t")
    assert saved["version"] == task["version"]
    assert not saved["brief"]["clarify"]
    for key, n in [("payload", 170), ("duration", 60), ("reserve", 20)]:
        row = active(saved)[key]
        assert (
            row["value"] == n
            and row["source"] == "clarification"
            and row["quote"] in reply
        )
    assert active(saved)["duration"]["kind"] == "evaluation"
    updated = store.ensure_task("t", "p", "更正：训练时间改为45分钟。")
    assert active(updated)["duration"]["value"] == 45
    assert active(updated)["reserve"]["value"] == 20
    assert updated["brief"]["revision"] == 3
    assert store.ensure_task("t", "p", prompt)["brief"] == updated["brief"]


def test_shape_scope_and_read_only(tmp_path):
    store = EngineeringTaskStore(AgentStore(tmp_path / "case.db"))
    task = store.ensure_task("a", "p", brief("executive")[0])
    rows = active(task)
    assert not task["brief"]["clarify"]
    assert rows["clearance"]["value"] == 0.5 and rows["door_width"]["value"] == 17
    assert rows["performance"]["kind"] == "prohibition"
    assert (
        rows["model"]["kind"] == "delivery"
        and "range" not in rows
        and "cabin" not in rows
    )
    assert task["brief"]["scope"] == "authorized_design"
    assess = store.ensure_task(
        "b", "p", "只读评价指定方案，判断一小时是否靠谱，不要保存。"
    )
    assert assess["brief"]["scope"] == "specified_candidate"
    assert active(assess)["duration"]["kind"] == "evaluation"
    assert active(assess)["write"]["kind"] == "prohibition"
    design = store.ensure_task(
        "c", "p", "在授权范围内设计一架飞机，必须满足一小时。限制噪声68分贝。"
    )
    assert design["brief"]["scope"] == "authorized_design"
    assert active(design)["duration"]["kind"] == "hard"
    assert "68分贝" in str(design["brief"]["unmapped"])


def test_active_context_and_revision_fence(tmp_path):
    from app.agent3.context_assembler import assemble_messages

    db = AgentStore(tmp_path / "case.db")
    store = EngineeringTaskStore(db)
    prompt, reply = brief("trainer")
    task = store.ensure_task("t", "p", prompt)
    q = store.create_question("t", "r", "ask", {"question": "载荷和时间？"})
    store.answer_question(q["id"], [], reply)
    assert store.current("t")["brief"]["revision"] == 1
    store.claim_answers("r")
    assert not store.claim_answers("r")
    store.update(task["id"], status="completed")
    correction = "更正：训练改为45分钟，禁止写入。"
    new = store.ensure_task("t", "p", correction)
    assert new["id"] != task["id"] and new["brief"]["revision"] == 3
    db.append_message("t", "user", correction, metadata={"workspace_state": "fixed"})
    wire = assemble_messages(None, db, "t", "p")
    text = wire[-1]["content"]
    assert (
        "45min" in text and "60min" not in text and "170kg" in text and "20min" in text
    )
    assert "prohibition write" in text and text.endswith(correction)
    assert not any(row["role"] == "tool" for row in wire)
    assert store.get(task["id"])["brief"]["revision"] == 2


def test_negation_and_compound_duration(tmp_path):
    store = EngineeringTaskStore(AgentStore(tmp_path / "case.db"))
    task = store.ensure_task(
        "t", "p", "设计一架飞机，必须满足一小时另备15分钟，不允许自行降低载荷。"
    )
    items = active(task)
    assert items["duration"]["value"] == 60 and items["reserve"]["value"] == 15
    assert items["locked"]["kind"] == "prohibition" and "discretion" not in items
    task = store.ensure_task("t", "p", "更正：不是一小时，改为50分钟。")
    assert active(task)["duration"]["value"] == 50


def test_direct_followup_and_unrecognized_quantity_are_retained(tmp_path):
    store = EngineeringTaskStore(AgentStore(tmp_path / "case.db"))
    prompt, reply = brief("trainer")
    store.ensure_task("t", "p", prompt)
    task = store.ensure_task("t", "p", reply)
    assert active(task)["payload"]["source"] == "request"
    assert active(task)["duration"]["kind"] == "evaluation"
    task = store.ensure_task(
        "t", "p", "不再做性能分析，保留完整原机，重量不得超过十五公斤。"
    )
    assert active(task)["performance"]["kind"] == "prohibition"
    assert "十五公斤" in str(task["brief"]["unmapped"])
    assert task["brief"]["scope"] == "authorized_design"


def test_glider_quantities_and_correction_do_not_mix_load_and_structure(tmp_path):
    import json

    prompt = json.loads(Path(__file__).with_name("aircraft-failures.json").read_text())[
        "70a976b31e"
    ]["prompt"]
    store = EngineeringTaskStore(AgentStore(tmp_path / "case.db"))
    task = store.ensure_task("t", "p", prompt)
    rows = active(task)
    for key, n in [
        ("span", 17.2),
        ("wing_area", 17.6),
        ("length", 7.8),
        ("payload", 165),
        ("loaded_mass", 560),
        ("speed", 30),
    ]:
        assert rows[key]["value"] == n and rows[key]["quote"] in prompt
    assert rows["speed"]["kind"] == "evaluation"
    assert rows["write"]["kind"] == "prohibition"
    assert rows["model"]["quote"].endswith("/work/aircraft.vsp3")
    corrected = store.ensure_task("t", "p", "更正：翼展改为16.9米。")
    assert active(corrected)["span"]["value"] == 16.9
    assert active(corrected)["loaded_mass"]["value"] == 560


def test_exterior_clarification_and_original_input_are_distinct(tmp_path):
    store = EngineeringTaskStore(AgentStore(tmp_path / "case.db"))
    prompt, reply = brief("executive")
    original = store.ensure_task("t", "p", prompt)
    assert "crew_included" not in active(original)
    q = store.create_question("t", "r", "ask", {"question": "人数口径？"})
    store.answer_question(q["id"], [], reply)
    store.claim_answers("r")
    updated = store.current("t")
    assert active(updated)["crew_included"]["source"] == "clarification"
    assert active(updated)["seats"]["value"] == 8
    assert not updated["brief"]["clarify"]


def test_prior_turn_stays_frozen_when_user_corrects_duration(tmp_path):
    from app.agent3.context_assembler import assemble_messages

    db = AgentStore(tmp_path / "case.db")
    store = EngineeringTaskStore(db)
    for text in ["设计一架飞机，必须满足一小时。", "更正：训练改为45分钟。"]:
        store.ensure_task("t", "p", text)
        db.append_message("t", "user", text, metadata={"workspace_state": "fixed"})
        wire = assemble_messages(None, db, "t", "p")
        assert wire == assemble_messages(None, db, "t", "p")
        if text.startswith("设计"):
            initial = wire[1]
            db.append_message("t", "assistant", "确认时长。")
    assert initial == wire[1]
    assert "45min" in wire[-1]["content"]
