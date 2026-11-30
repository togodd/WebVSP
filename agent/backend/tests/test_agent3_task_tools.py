"""Task tools preserve thread/project scope and leave planning/HITL to LangChain."""
from types import SimpleNamespace

import pytest

from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.agent3.task_tools import register_task_tools
from app.agent3.tools import Registry


@pytest.fixture
def setup(tmp_path):
    store = AgentStore.__new__(AgentStore)
    store.path = tmp_path / "agent.sqlite3"
    store.vec_enabled = False
    events = []
    store.append_event = lambda *args: events.append(args)
    tasks = EngineeringTaskStore(store)
    runtime = SimpleNamespace(store=store, tasks=tasks, _thread_id="thread", _active_run=SimpleNamespace(id="run"))
    registry = Registry()
    register_task_tools(registry, runtime, "project")
    return SimpleNamespace(store=store, tasks=tasks, runtime=runtime, registry=registry, events=events)


def execute(setup, name, args=None):
    return setup.registry.execute(ToolCall(name=name, arguments=args or {}), "thread")


def create(setup, complete=False):
    return setup.tasks.ensure_task("thread", "project", "Check the wing", [
        {"content": "Read model", "status": "completed" if complete else "in_progress"}])


def test_registration_and_context_before_native_todos(setup):
    assert {spec.name for spec in setup.registry.specs()} == {"task_context", "task_update", "task_budget", "ask_user",
                                                            "calculate", "tail_sizing", "atmosphere"}
    assert execute(setup, "task_context").data == {"task": None}
    budget = setup.registry.get("task_budget")
    assert budget.effect == "write" and budget.approval == "once"
    assert setup.registry.needs_approval(budget)
    for name in ("task_context", "task_update", "ask_user", "calculate", "tail_sizing"):
        assert not setup.registry.needs_approval(setup.registry.get(name))
    assert setup.registry.get("ask_user").parameters["properties"]["options"]["minItems"] == 2


def test_calculate_needs_no_task_or_approval(setup):
    result = execute(setup, "calculate", {"expression": "b**2 / AR", "variables": {"b": 12, "AR": 8}})
    assert result.ok and result.data["value"] == 18
    assert setup.tasks.current("thread") is None and setup.events == []
    invalid = execute(setup, "calculate", {"expression": "open('secret')"})
    assert not invalid.ok and invalid.data["code"] == "CALCULATION_ERROR"


def test_context_returns_current_task_without_mutation(setup):
    task = create(setup)
    assert execute(setup, "task_context").data == {"task": task}
    assert setup.events == []
    assert setup.tasks.current("thread") == task


def test_task_update_preserves_plan_and_emits_progress(setup):
    task = create(setup)
    checkpoint = {"checkpoint_id": "native-checkpoint", "checkpoint_ns": ""}
    result = execute(setup, "task_update", {"task_id": task["id"], "expected_version": task["version"],
                     "objective": "Check wing loading", "constraints": ["Span <= 12 m"],
                     "evidence_refs": ["artifact:lift"], "checkpoint": checkpoint})
    assert result.ok
    changed = result.data["task"]
    assert changed["stages"] == task["stages"] and changed["version"] == task["version"] + 1
    assert changed["checkpoint"] == checkpoint and changed["evidence_refs"] == ["artifact:lift"]
    assert setup.events == [("thread", "task_progress", {"task": changed}, "run")]
    # A stale version is rebased on the current one instead of failing: write_todos
    # and usage receipts move the version between the model's read and its patch.
    rebased = execute(setup, "task_update", {"task_id": task["id"], "expected_version": task["version"], "status": "active"})
    assert rebased.ok and "concurrent" in rebased.summary and rebased.data["note"]
    assert rebased.data["rebased_from"] == task["version"]
    assert rebased.data["rebased_to"] == changed["version"]
    assert rebased.data["result_version"] == changed["version"] + 1
    assert rebased.data["task"]["stages"] == task["stages"]
    assert rebased.data["task"]["status"] == "active"
    assert [event[1] for event in setup.events] == ["task_progress", "task_progress"]


def test_task_updates_reject_plan_and_budget_fields(setup):
    task = create(setup)
    for patch in ({"budget": {"model_limit": 999}}, {"status": "waiting_question"}, {}, {"objective": None}):
        result = execute(setup, "task_update", {"task_id": task["id"], **patch})
        assert not result.ok
    assert setup.tasks.current("thread") == task and setup.events == []


def test_incomplete_task_cannot_complete_and_blocked_requires_summary(setup):
    task = create(setup)
    result = execute(setup, "task_update", {"task_id": task["id"], "status": "completed"})
    assert not result.ok and result.data["code"] == "TASK_INCOMPLETE"
    for summary in (None, " "):
        args = {"task_id": task["id"], "status": "blocked"}
        if summary is not None:
            args["summary"] = summary
        result = execute(setup, "task_update", args)
        assert not result.ok and result.data["code"] == "TASK_BLOCKER_REQUIRED"
    result = execute(setup, "task_update", {"task_id": task["id"], "status": "blocked", "summary": "Need solver results"})
    assert result.ok and result.data["task"]["checkpoint"]["summary"] == "Need solver results"
    assert result.data["task"]["status"] == "blocked"


def test_completed_task_warns_without_evidence_and_rejects_later_changes(setup):
    task = create(setup, complete=True)
    result = execute(setup, "task_update", {"task_id": task["id"], "status": "completed", "summary": "Checks complete"})
    assert result.ok and "warning" in result.data
    assert result.data["task"]["status"] == "completed"
    later = execute(setup, "task_update", {"task_id": task["id"], "objective": "New task"})
    assert not later.ok and later.data["code"] == "TASK_FINISHED"


def test_completed_task_with_evidence_has_no_warning(setup):
    task = create(setup, complete=True)
    result = execute(setup, "task_update", {"task_id": task["id"], "status": "completed", "evidence_refs": ["run:verified"]})
    assert result.ok and "warning" not in result.data


def test_task_scope_rejects_other_threads_projects_and_history(setup):
    task = create(setup)
    foreign = setup.tasks.ensure_task("other", "project", "Other")
    result = execute(setup, "task_update", {"task_id": foreign["id"], "status": "active"})
    assert not result.ok and result.data["code"] == "TASK_SCOPE_MISMATCH"
    setup.runtime._thread_id = "foreign-project"
    setup.tasks.ensure_task("foreign-project", "elsewhere", "Other")
    result = execute(setup, "task_context")
    assert not result.ok and result.data["code"] == "TASK_SCOPE_MISMATCH"
    setup.runtime._thread_id = "thread"
    setup.tasks.update(task["id"], status="completed")
    setup.tasks.ensure_task("thread", "project", "Next")
    result = execute(setup, "task_update", {"task_id": task["id"], "status": "active"})
    assert not result.ok and result.data["code"] == "TASK_SCOPE_MISMATCH"


def test_budget_preserves_usage_enforces_caps_and_compares_version(setup):
    task = create(setup)
    setup.tasks.reserve_usage(task["id"], "analysis", "call")
    # Content changes advance CAS version; metering a model/tool call does not.
    version = setup.tasks.update(task["id"], constraints=["Updated scope"])["version"]
    for patch in ({"analysis_limit": 0}, {"analysis_limit": 51}, {"model_limit": 501}, {}, {"analysis_limit": 20, "reason": " "}):
        result = execute(setup, "task_budget", {"task_id": task["id"], "reason": "Need another sweep", **patch})
        assert not result.ok
    stale = execute(setup, "task_budget", {"task_id": task["id"], "expected_version": 1, "reason": "More work", "analysis_limit": 20})
    assert not stale.ok and "stale" in stale.error
    result = execute(setup, "task_budget", {"task_id": task["id"], "expected_version": version, "reason": "More work", "analysis_limit": 20, "model_limit": 200})
    assert result.ok
    budget = result.data["task"]["budget"]
    assert {key:budget[key] for key in ("analysis_limit","analysis_used","model_limit","model_used")} == {"analysis_limit": 20, "analysis_used": 1, "model_limit": 200, "model_used": 0}
    assert result.data["previous"] == {"analysis_limit": 12, "analysis_used": 1, "model_limit": 96, "model_used": 0}
    assert result.data["changed"] == {"analysis_limit": 20, "model_limit": 200}
    assert result.data["reason"] == "More work"
    assert setup.events[-1][1] == "task_progress"


def test_ask_user_placeholder_has_no_side_effects(setup):
    task = create(setup)
    result = execute(setup, "ask_user", {"question": "Which span?", "options": [
        {"id": "s", "label": "Short"}, {"id": "l", "label": "Long"}], "required": False})
    assert not result.ok and result.data["code"] == "ASK_USER_INTERRUPT_REQUIRED"
    assert setup.tasks.current("thread") == task
    assert setup.tasks.pending_question("thread") is None and setup.events == []


def test_fallback_store_and_missing_runtime_thread(setup):
    del setup.runtime.tasks
    registry = Registry()
    register_task_tools(registry, setup.runtime, "project")
    assert registry.execute(ToolCall(name="task_context"), "thread").ok
    setup.runtime._thread_id = None
    result = registry.execute(ToolCall(name="task_context"), "thread")
    assert not result.ok and result.data["code"] == "TASK_CONTEXT_REQUIRED"
