"""Task state durability, transactional claims, budget fencing, and question schema."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from app.agent3.store import AgentStore
from app.agent3.task_state import Budget, EngineeringTaskStore, QuestionArgs, TaskStateError, UsageLimitError


@pytest.fixture
def tasks(tmp_path):
    # Real AgentStore connections without initializing its unrelated embedding stack.
    store = AgentStore.__new__(AgentStore)
    store.path = tmp_path / "agent.sqlite3"
    store.vec_enabled = False
    return EngineeringTaskStore(store)


def task(tasks):
    return tasks.ensure_task("thread", "project", "Size the wing", [
        {"content": "Inspect geometry", "status": "in_progress"},
        {"content": "Check lift", "status": "pending"},
    ])


def question(tasks, **overrides):
    args = {"question": "Choose the span", "options": [
        {"id": "short", "label": "Short"}, {"id": "long", "label": "Long"}], **overrides}
    return tasks.create_question("thread", "run", "interrupt", args)


def test_lazy_schema_and_reopen(tasks):
    assert not tasks.store.path.exists()
    created = task(tasks)
    assert created["budget"] == Budget().model_dump()
    assert created["version"] == 1 and created["status"] == "active"
    assert EngineeringTaskStore(tasks.store).current("thread") == created


def test_budget_bundle_is_atomic_survives_reopen_and_preserves_uncertain_spend(tasks):
    created=task(tasks)
    tasks.update(created['id'],budget={'tool_limit':3,'python_limit':1,'solver_limit':40})
    first=tasks.reserve_bundle(created['id'],{'tool':1,'python':1,'solver':30},'run:one')
    reopened=EngineeringTaskStore(tasks.store)
    assert not reopened.reserve_bundle(created['id'],{'tool':1,'python':1,'solver':30},'run:one')['acquired']
    before=reopened.get(created['id'])['budget']
    with pytest.raises(UsageLimitError):reopened.reserve_bundle(created['id'],{'tool':1,'python':1},'run:two')
    assert reopened.get(created['id'])['budget']==before
    reopened.settle_bundle(created['id'],first,'succeeded',{'solver':18})
    budget=reopened.get(created['id'])['budget']
    assert (budget['tool_used'],budget['python_used'],budget['solver_used'])==(1,1,18)
    # An approved stale form can change limits but cannot roll back atomic meters.
    updated=reopened.update(created['id'],budget={**created['budget'],'solver_limit':50})
    assert updated['budget']['solver_used']==18


def test_geometry_only_study_can_reserve_zero_solver_slots(tasks):
    created = task(tasks)
    reservation = tasks.reserve_bundle(
        created['id'], {'tool': 1, 'analysis': 1, 'python': 1, 'solver': 0}, 'run:geometry',
    )
    assert reservation['acquired']
    assert [kind for kind, _ in reservation['keys']] == ['tool', 'analysis', 'python']
    budget = tasks.get(created['id'])['budget']
    assert budget['solver_used'] == 0
    tasks.settle_bundle(created['id'], reservation, 'succeeded', {'solver': 0})
    assert tasks.get(created['id'])['budget']['solver_used'] == 0


def test_current_task_reused_until_completed_or_stopped(tasks):
    first = task(tasks)
    for status in ("active", "waiting_question", "waiting_browser", "paused", "blocked"):
        changed = tasks.update(first["id"], status=status)
        assert tasks.ensure_task("thread", "project", "Other objective", []) == changed
    completed = tasks.update(first["id"], status="completed")
    second = tasks.ensure_task("thread", "project", "Other objective")
    assert second["id"] != first["id"] and second["stages"] == []
    assert tasks.get(first["id"]) == completed
    tasks.update(second["id"], status="stopped")
    assert tasks.ensure_task("thread", "project", "Third")["id"] != second["id"]


def test_concurrent_creation_reuses_same_task(tasks):
    with ThreadPoolExecutor(max_workers=8) as pool:
        records = list(pool.map(lambda _: task(tasks), range(16)))
    assert len({record["id"] for record in records}) == 1


def test_update_plan_is_validated_and_preserves_checkpoint(tasks):
    first = task(tasks)
    checkpoint = {"thread_id": "thread", "checkpoint_id": "native-cp", "checkpoint_ns": "", "step": 4}
    tasks.update(first["id"], checkpoint=checkpoint, constraints=["Span <= 12m"], evidence_refs=["run:123"])
    updated = tasks.update_plan(first["id"], [{"content": "Native todo", "status": "completed"}])
    assert updated["version"] == 3 and updated["checkpoint"] == checkpoint
    assert updated["constraints"] == ["Span <= 12m"] and updated["evidence_refs"] == ["run:123"]
    with pytest.raises(ValidationError):
        tasks.update_plan(first["id"], [{"content": "bad", "status": "running"}])
    with pytest.raises(TaskStateError, match="stale"):
        tasks.update(first["id"], status="paused", expected_version=1)
    with pytest.raises(TaskStateError, match="unsupported"):
        tasks.update(first["id"], thread_id="hijack")
    assert tasks.get(first["id"]) == updated


def test_atomic_usage_reservation_deduplicates_operation(tasks):
    created = task(tasks)
    with ThreadPoolExecutor(max_workers=8) as pool:
        reservations = list(pool.map(lambda _: tasks.reserve_usage(created["id"], call_key="same"), range(20)))
    assert sum(record["acquired"] for record in reservations) == 1
    assert tasks.get(created["id"])["budget"]["analysis_used"] == 1
    assert tasks.get(created["id"])["version"] == created["version"]
    assert tasks.reserve_usage(created["id"], kind="model", call_key="same")["acquired"]
    assert tasks.get(created["id"])["budget"]["model_used"] == 1


def test_concurrent_distinct_reservations_cannot_exceed_limit(tasks):
    created = task(tasks)

    def reserve(index):
        try:
            return tasks.reserve_usage(created["id"], call_key=str(index), limit=3)["acquired"]
        except UsageLimitError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve, range(20))) == 3
    assert tasks.get(created["id"])["budget"]["analysis_used"] == 3


def test_usage_outcomes_are_nonrefundable_and_never_retry_unknown(tasks):
    created = task(tasks)
    for outcome in ("succeeded", "failed", "unknown"):
        tasks.reserve_usage(created["id"], call_key=outcome)
        final = tasks.finalize_usage(created["id"], "analysis", outcome, outcome)
        assert final["status"] == outcome
        assert tasks.finalize_usage(created["id"], "analysis", outcome, outcome) == final
        repeated = EngineeringTaskStore(tasks.store).reserve_usage(created["id"], call_key=outcome)
        assert not repeated["acquired"] and repeated["status"] == outcome
    assert tasks.get(created["id"])["budget"]["analysis_used"] == 3
    with pytest.raises(TaskStateError, match="conflicting"):
        tasks.finalize_usage(created["id"], "analysis", "unknown", "succeeded")
    with pytest.raises(TaskStateError, match="not found"):
        tasks.finalize_usage(created["id"], "analysis", "missing", "failed")


def test_usage_limit_and_kind_validation(tasks):
    created = task(tasks)
    with pytest.raises(UsageLimitError):
        tasks.reserve_usage(created["id"], limit=0)
    with pytest.raises(TaskStateError):
        tasks.reserve_usage(created["id"], kind="bogus")
    with pytest.raises(TaskStateError):
        tasks.reserve_usage(created["id"], limit=-1)
    assert tasks.get(created["id"])["budget"]["analysis_used"] == 0
    tasks.reserve_usage(created["id"], call_key="x", limit=1)
    # An existing operation is still identifiable when the budget is exhausted.
    assert not tasks.reserve_usage(created["id"], call_key="x", limit=0)["acquired"]
    with pytest.raises(UsageLimitError):
        tasks.reserve_usage(created["id"], call_key="y", limit=1)


def test_receipts_are_durable_canonical_and_model_revision_sensitive(tasks):
    created = task(tasks)
    args = {"code": "print(vsp.GetTotalNumSurfs())", "nested": {"b": 2, "a": 1}}
    receipt = tasks.record_receipt(created["id"], "python", args, "4 surfaces", "run-a", model_ref="sha-a")
    reordered = {"nested": {"a": 1, "b": 2}, "code": args["code"]}
    reopened = EngineeringTaskStore(tasks.store)
    assert reopened.find_receipt(created["id"], "python", reordered, "sha-a") == receipt
    assert reopened.record_receipt(created["id"], "python", reordered, "changed", "run-b", "sha-a") == receipt
    assert reopened.find_receipt(created["id"], "python", args, "sha-b") is None
    assert reopened.find_receipt(created["id"], "other-tool", args, "sha-a") is None
    assert reopened.find_receipt(created["id"], "python", {**args, "extra": True}, "sha-a") is None


def test_question_captures_task_version_without_incrementing_and_replays(tasks):
    first = task(tasks)
    waiting = tasks.update(first["id"], status="waiting_question")
    created = question(tasks)
    assert created["task_version"] == waiting["version"]
    assert tasks.get(first["id"]) == waiting
    assert question(tasks) == created
    assert tasks.pending_question("thread") == created
    with pytest.raises(TaskStateError, match="conflicting"):
        question(tasks, question="Changed")
    assert tasks.get_question(created["id"]) == created
    assert tasks.get_question("missing") is None
    assert tasks.pending_answer("run") is None


def test_answer_validation_and_idempotence(tasks):
    task(tasks)
    created = question(tasks, allow_custom=False)
    for selected, custom, match in [(["unknown"], None, "unknown"), (["short", "long"], None, "one"),
                                    ([], "custom", "disabled"), ([], None, "requires")]:
        with pytest.raises(TaskStateError, match=match):
            tasks.answer_question(created["id"], selected, custom)
    assert tasks.get_question(created["id"])["status"] == "pending"
    answered = tasks.answer_question(created["id"], ["long"])
    assert tasks.answer_question(created["id"], ["long", "long"], "  ") == answered
    assert tasks.pending_answer("run") == answered
    with pytest.raises(TaskStateError, match="conflicting"):
        tasks.answer_question(created["id"], ["short"])


def test_concurrent_answers_accept_only_one_value(tasks):
    task(tasks)
    created = question(tasks)

    def answer(option):
        try:
            return tasks.answer_question(created["id"], [option])["answer"]["selected"][0]
        except TaskStateError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(answer, ["short", "long"] * 10))
    assert len(set(answers) - {None}) == 1
    assert tasks.get_question(created["id"])["status"] == "answered"


def test_schema_documents_option_constraints():
    schema = QuestionArgs.model_json_schema()
    assert schema["additionalProperties"] is False
    assert schema["properties"]["options"]["minItems"] == 2
    assert schema["properties"]["options"]["maxItems"] == 3
    assert schema["properties"]["required"]["default"] is True


def test_optional_skip_custom_and_multiselect(tasks):
    task(tasks)
    created = question(tasks, required=False)
    answered = tasks.answer_question(created["id"], [], "  ")
    assert answered["answer"] == {"selected": [], "custom": None}
    args = {key: created[key] for key in ("question", "options", "required", "allow_custom", "multi_select")}
    custom = tasks.create_question("thread", "run", "custom", {**args, "required": True, "multi_select": True})
    answered = tasks.answer_question(custom["id"], ["short", "long"], "  My span  ")
    assert answered["answer"] == {"selected": ["long", "short"], "custom": "My span"}


def test_exactly_one_worker_claims_answer_and_queue_clears(tasks):
    task(tasks)
    created = question(tasks)
    tasks.answer_question(created["id"], ["long"])
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(lambda _: EngineeringTaskStore(tasks.store).claim_answer(created["id"]), range(16)))
    assert len([claim for claim in claims if claim]) == 1
    assert tasks.get_question(created["id"])["status"] == "claimed"
    assert tasks.pending_answer("run") is None
    assert tasks.pending_question("thread") is None
    assert tasks.answer_question(created["id"], ["long"])["status"] == "claimed"


def test_stale_answers_and_claims_fail(tasks):
    first = task(tasks)
    created = question(tasks)
    tasks.update(first["id"], objective="New objective")
    with pytest.raises(TaskStateError, match="stale"):
        tasks.answer_question(created["id"], ["long"])
    assert tasks.pending_question("thread") is None
    second = tasks.create_question("thread", "run", "second", {
        "question": "Span?", "options": [{"id": "s", "label": "Short"}, {"id": "l", "label": "Long"}]})
    tasks.answer_question(second["id"], ["s"])
    tasks.update(first["id"], status="completed")
    task(tasks)
    with pytest.raises(TaskStateError, match="stale"):
        tasks.claim_answer(second["id"])


@pytest.mark.parametrize("patch", [
    {"options": [{"id": "a", "label": "A"}]},
    {"options": [{"id": "a", "label": "A"}] * 4},
    {"options": [{"id": "a", "label": "A"}, {"id": "a", "label": "Other"}]},
    {"question": ""}, {"required": "false"}, {"unknown": "field"},
])
def test_question_schema_is_stable_and_strict(tasks, patch):
    task(tasks)
    with pytest.raises(ValidationError):
        question(tasks, **patch)


def test_question_requires_task(tasks):
    with pytest.raises(TaskStateError, match="current"):
        question(tasks)


def test_batch_answers_wait_for_every_question_and_claim_atomically(tasks):
    task(tasks)
    first = question(tasks)
    args = {key: first[key] for key in ("question", "options", "required", "allow_custom", "multi_select")}
    second = tasks.create_question("thread", "run", "second", args)
    assert first["task_version"] == second["task_version"]
    assert tasks.questions_for_run("run") == [first, second]
    tasks.answer_question(first["id"], ["short"])
    assert tasks.answered_batch("run") == []
    assert tasks.claim_answers("run") == []
    assert tasks.get_question(first["id"])["status"] == "answered"
    tasks.answer_question(second["id"], ["long"])
    assert len(tasks.answered_batch("run")) == 2
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(lambda _: EngineeringTaskStore(tasks.store).claim_answers("run"), range(16)))
    assert len([batch for batch in claims if batch]) == 1
    batch = next(batch for batch in claims if batch)
    assert [item["interrupt_id"] for item in batch] == ["interrupt", "second"]
    assert all(item["status"] == "claimed" for item in batch)
    assert tasks.answered_batch("run") == [] and tasks.claim_answers("run") == []
    # A later native turn in the same run is a separate batch.
    third = tasks.create_question("thread", "run", "third", args)
    tasks.answer_question(third["id"], ["short"])
    assert [item["id"] for item in tasks.claim_answers("run")] == [third["id"]]


def test_stale_batch_cannot_partially_claim(tasks):
    first_task = task(tasks)
    created = question(tasks)
    tasks.answer_question(created["id"], ["short"])
    tasks.update(first_task["id"], status="paused")
    with pytest.raises(TaskStateError, match="stale"):
        tasks.claim_answers("run")
    assert tasks.get_question(created["id"])["status"] == "answered"
