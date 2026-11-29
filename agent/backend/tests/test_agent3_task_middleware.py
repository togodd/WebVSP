"""Task budgets and successful receipt reuse around actual LangChain tool messages."""
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage

from app.agent3.store import AgentStore
from app.agent3.task_middleware import EngineeringContextMiddleware, TaskBudgetExceeded
from app.agent3.task_state import EngineeringTaskStore


@pytest.fixture
def context(tmp_path):
    store = AgentStore.__new__(AgentStore)
    store.path = tmp_path / "agent.sqlite3"
    store.vec_enabled = False
    from app.agent3.persistence.schema import SCHEMA
    with store._connect(load_vec=False) as connection:
        connection.executescript(SCHEMA)
    tasks = EngineeringTaskStore(store)
    task = tasks.ensure_task("thread", "project", "Analyze wing")
    published = []
    owner = SimpleNamespace(store=store, _thread_id="thread", _run_id="run", _browser_binding=True,
                            publish_task=lambda: published.append(True))
    middleware = EngineeringContextMiddleware(owner)
    return SimpleNamespace(tasks=tasks, task=task, middleware=middleware, published=published)


def loaded_skill(name):
    data = {"name": name, "version": "1.0.0", "digest": "a" * 16}
    return ToolMessage(content=json.dumps({"ok": True, "data": data}),
                       tool_call_id=f"skill-{name}", name="skill_load",
                       artifact={"ok": True, "tool": "skill_load", "data": data})


def request(call_id="call1", model_ref="model-a", skills=("vspaero-result-audit",)):
    return SimpleNamespace(tool_call={"id": call_id, "name": "analysis_submit",
                                      "args": {"model_ref": model_ref, "kind": "alpha_sweep"}},
                           state={"messages": [loaded_skill(name) for name in skills]})


def success(req):
    data = {"run_id": "solver-run", "artifact_ids": ["artifact-a"]}
    content = json.dumps({"ok": True, "summary": "Started", "data": data})
    return ToolMessage(content=content, tool_call_id=req.tool_call["id"], name="analysis_submit",
                       artifact={"ok": True, "tool": "analysis_submit", "data": data})


def test_success_receipt_reuses_result_without_spending_again(context):
    called = []

    def handler(req):
        called.append(req.tool_call["id"])
        return success(req)

    first = context.middleware.wrap_tool_call(request(), handler)
    replay = context.middleware.wrap_tool_call(request(), handler)
    assert called == ["call1"]
    assert replay.content == first.content and replay.tool_call_id == "call1"
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 1
    assert context.tasks.get(context.task["id"])["evidence_refs"] == ["solver-run"]
    assert replay.artifact["data"] == first.artifact["data"]


def test_high_impact_tools_stay_hidden_until_their_skill_is_loaded(context):
    def model_request(skills):
        tools = [SimpleNamespace(name=name) for name in
                 ("design_candidate_create", "design_candidate_apply", "analysis_submit", "model_inspect")]
        return SimpleNamespace(state={"messages": [loaded_skill(name) for name in skills]}, tools=tools,
                               override=lambda **kwargs: SimpleNamespace(tools=kwargs["tools"]))

    initial = context.middleware._phase_request(model_request(()))
    # Creation stays discoverable (the forward-design entry point) but its own gate
    # refuses the call until vsp-parameters is loaded; edit/apply remain omitted.
    assert {tool.name for tool in initial.tools} == {"design_candidate_create", "model_inspect"}
    parameters = context.middleware._phase_request(model_request(("vsp-parameters",)))
    assert {tool.name for tool in parameters.tools} == {"design_candidate_create", "design_candidate_apply", "model_inspect"}
    both = context.middleware._phase_request(model_request(("vsp-parameters", "vspaero-result-audit")))
    assert {tool.name for tool in both.tools} == {"design_candidate_create", "design_candidate_apply", "analysis_submit", "model_inspect"}


def test_new_call_with_same_model_ref_is_checked_by_analysis_tool(context):
    calls = []

    def handler(req):
        calls.append(req.tool_call["id"])
        return success(req)

    context.middleware.wrap_tool_call(request(), handler)
    context.middleware.wrap_tool_call(request("call2"), handler)
    assert calls == ["call1", "call2"]
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 2


def test_verified_reuse_does_not_spend_another_analysis(context):
    def reused(req):
        result = success(req)
        result.artifact["data"]["reused"] = True
        return result

    context.middleware.wrap_tool_call(request(), success)
    reused_result = context.middleware.wrap_tool_call(request("reuse"), reused)
    assert reused_result.artifact["data"]["reused"]
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 1
    assert context.middleware.wrap_tool_call(request("reuse"), lambda _: pytest.fail("already delivered")).artifact == reused_result.artifact


def test_budget_refusal_and_unknown_reservation_are_error_messages(context):
    context.tasks.reserve_usage(context.task["id"], "analysis", "run:reserved")
    context.tasks.finalize_usage(context.task["id"], "analysis", "run:reserved", "unknown")
    unknown = context.middleware.wrap_tool_call(request("reserved"), lambda _: pytest.fail("must not retry"))
    assert unknown.status == "error"
    assert json.loads(unknown.content)["code"] == "OUTCOME_UNKNOWN"
    task = context.tasks.get(context.task["id"])
    context.tasks.update(task["id"], budget={**task["budget"], "analysis_limit": 1})
    exhausted = context.middleware.wrap_tool_call(request("new"), lambda _: pytest.fail("over budget"))
    assert exhausted.status == "error"
    assert json.loads(exhausted.content)["code"] == "TASK_BUDGET"


def test_failed_analysis_consumes_attempt_without_success_receipt(context):
    def failed(req):
        return ToolMessage(content=json.dumps({"ok": False, "summary": "offline"}),
                           artifact={"ok": False}, tool_call_id=req.tool_call["id"])

    result = context.middleware.wrap_tool_call(request(), failed)
    assert json.loads(result.content)["ok"] is False
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 1
    assert context.tasks.find_receipt(context.task["id"], "analysis_submit", request().tool_call["args"], "run:call1") is None
    assert not context.tasks.reserve_usage(context.task["id"], "analysis", "run:call1")["acquired"]


def test_unknown_effect_never_retries_same_operation(context):
    def failed(_):
        raise RuntimeError("connection lost after submit")

    with pytest.raises(RuntimeError, match="connection lost"):
        context.middleware.wrap_tool_call(request(), failed)
    repeated = context.middleware.wrap_tool_call(request(), lambda _: pytest.fail("must not retry"))
    assert json.loads(repeated.content)["code"] == "OUTCOME_UNKNOWN"
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 1


@pytest.mark.parametrize("status", ["paused", "stopped", "waiting_browser", "blocked", "waiting_question", "completed"])
@pytest.mark.parametrize("tool", ["analysis_submit", "design_candidate_analyze"])
def test_inactive_task_cannot_execute_analysis(context, status, tool):
    context.tasks.update(context.task["id"], status=status)
    req = request()
    req.tool_call["name"] = tool
    result = context.middleware.wrap_tool_call(req, lambda _: pytest.fail("suspended analysis executed"))
    assert result.status == "error" and result.artifact["ok"] is False
    assert json.loads(result.content)["code"] == "TASK_NOT_ACTIVE"
    assert json.loads(result.content)["task_status"] == status
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 0


def test_native_approval_happens_before_analysis_reservation(context):
    from langchain.agents import create_agent
    from langchain.agents.middleware import HumanInTheLoopMiddleware
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langchain_core.tools import StructuredTool
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    class AnalysisModel(BaseChatModel):
        @property
        def _llm_type(self):
            return "approval-regression"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, **kwargs):
            if any(isinstance(message, ToolMessage) and message.name == "analysis_submit"
                   for message in messages):
                response = AIMessage(content="Done")
            else:
                response = AIMessage(content="", tool_calls=[{
                    "name": "analysis_submit", "id": "native-analysis", "args": {"model_ref": "m"}}])
            return ChatResult(generations=[ChatGeneration(message=response)])

    calls = []

    def analyze(model_ref: str):
        calls.append(model_ref)
        return json.dumps({"ok": True, "summary": "Started"}), {"ok": True, "data": {"run_id": "native-run"}}

    tool = StructuredTool.from_function(analyze, name="analysis_submit", description="Analyze a snapshot",
                                        response_format="content_and_artifact")
    graph = create_agent(AnalysisModel(), tools=[tool], checkpointer=InMemorySaver(), middleware=[
        HumanInTheLoopMiddleware(interrupt_on={"analysis_submit": {"allowed_decisions": ["approve"]}},
                                interrupt_mode="per_call"), context.middleware])
    config = {"configurable": {"thread_id": "thread"}}
    first = graph.invoke({"messages": [HumanMessage(content="Analyze"),
                                       loaded_skill("vspaero-result-audit")]}, config=config)
    assert calls == []
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 0
    interrupt = first["__interrupt__"][0]
    graph.invoke(Command(resume={interrupt.id: {"type": "approve"}}), config=config)
    assert calls == ["m"]
    assert context.tasks.get(context.task["id"])["budget"]["analysis_used"] == 1


def test_model_attempts_are_nonrefundable_and_exhaustion_is_explicit(context):
    task = context.task
    context.tasks.update(task["id"], budget={**task["budget"], "model_limit": 2})
    assert context.middleware.wrap_model_call(None, lambda _: "answer") == "answer"

    def failed(_):
        raise RuntimeError("model disconnected")

    with pytest.raises(RuntimeError, match="model disconnected"):
        context.middleware.wrap_model_call(None, failed)
    assert context.tasks.get(task["id"])["budget"]["model_used"] == 2
    with pytest.raises(TaskBudgetExceeded):
        context.middleware.wrap_model_call(None, lambda _: pytest.fail("over budget"))


def test_first_design_or_analysis_call_requires_the_matching_skill(context):
    calls = []

    def handler(req):
        calls.append(req.tool_call["name"])
        return ToolMessage(content=json.dumps({"ok": True}), tool_call_id=req.tool_call["id"],
                           name=req.tool_call["name"])

    def design(state):
        return SimpleNamespace(tool_call={"id": "d1", "name": "design_candidate_create",
                                          "args": {"base_ref": "base"}}, state=state)

    blocked = context.middleware.wrap_tool_call(design({"messages": []}), handler)
    assert blocked.status == "error" and json.loads(blocked.content)["code"] == "SKILL_REQUIRED"
    assert calls == []
    allowed = context.middleware.wrap_tool_call(design({"messages": [loaded_skill("vsp-parameters")]}), handler)
    assert allowed.status == "success" and calls == ["design_candidate_create"]

    def edit(state):
        return SimpleNamespace(tool_call={"id": "d2", "name": "design_component_edit",
                                          "args": {"candidate_ref": "c1"}}, state=state)

    analysis = context.middleware.wrap_tool_call(
        SimpleNamespace(tool_call={"id": "a1", "name": "design_candidate_analyze", "args": {"candidate_ref": "c1"}},
                        state={"messages": []}), handler)
    assert analysis.status == "error" and json.loads(analysis.content)["skill"] == "vspaero-result-audit"
