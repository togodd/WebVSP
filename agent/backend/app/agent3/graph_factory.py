"""Compose the graph with approval, tool dispatch and budget middleware."""
from __future__ import annotations

import threading
from typing import Any

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import (
    HumanInTheLoopMiddleware,
    ModelRetryMiddleware,
    SummarizationMiddleware,
    ToolErrorMiddleware,
    ToolRetryMiddleware,
)

from app.agent3.agent_context import AgentContextMiddleware
from app.agent3.malformed_calls import (
    MalformedToolCallsMiddleware,
)
from app.agent3.model_factory import _to_langchain_model
from app.agent3.model_tools import (
    ACTIONS,
    CONTEXT_PRESERVE_TOOLS,
    DEFAULT_RETRY_TOOLS,
    model_specs,
    resolve_call,
)
from app.agent3.model_tools import (
    needs_approval as action_needs_approval,
)
from app.agent3.models import ToolCall
from app.agent3.observability import TraceMiddleware
from app.agent3.permissions import decision_for
from app.agent3.persistence.checkpoints import get_checkpointer
from app.agent3.pinned_guard import PinnedParamGuardMiddleware
from app.agent3.run_audit import AuditMiddleware, RunAudit
from app.agent3.task_middleware import TaskBudgetMiddleware
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs
from app.agent3.tool_adapter import BreakerState, _tool_from_spec
from app.agent3.tools import exposed_name
from app.agent3.trace import TraceStepMiddleware
from app.agent3.workspace_save_guard import SAVE_TOOL, WorkspaceSaveGuard
from app.config import (
    context_edit_tokens,
    context_keep_messages,
    context_tokens,
    trace_audit_enabled,
)
from app.models.reasoning import (
    configured_reasoning_effort,
)


def build_agent(self, thread: Any, project_id: str, token: Any = None) -> tuple[Any, Any]:
    self._thread_id = thread.id
    self._project_id = project_id
    self._request_text = getattr(self, "_request_text", thread.title)
    saver = get_checkpointer(self.state, self.store.path.parent)
    from app.agent3.tools_impl import build_registry

    run_id = getattr(self, "_run_id", None)
    payload = (self.store.run_user_payload(thread.id, run_id) or {}) if run_id else {}
    effort = payload.get("reasoning_effort")
    effective_effort = effort if effort is not None else configured_reasoning_effort()
    if run_id:
        self.store.append_event(thread.id, "run_state", {
            "tool_surface": "platform-v4",
            "reasoning_effort": effective_effort or "provider_default",
        }, run_id)
    self.registry = build_registry(self, project_id)
    specs = model_specs(self.registry)
    self.tasks = EngineeringTaskStore(self.store)
    self._mutation_lock = threading.Lock()
    def active():
        run_id = getattr(self, "_run_id", None)
        return ((token is None or not token.is_set()) and
                (run_id is None or self.store.can_dispatch(thread.id, run_id)))

    run_id = getattr(self, "_run_id", None)
    audit = RunAudit(self.store, thread.id, run_id) if run_id and trace_audit_enabled() else None
    if audit is not None:
        audit.emit("runtime_ready", tool_count=len(specs), browser_bound=bool(getattr(self, "_browser_binding", False)))
    receipts = self.store.run_tool_results(thread.id, run_id, SAVE_TOOL) if run_id else ()
    self._workspace_save_guard = WorkspaceSaveGuard(getattr(self, "_request_text", ""), receipts)
    from app.agent3.media import engineering_image_block
    from app.models.capabilities import capabilities
    connection=getattr(getattr(self.state,'llm',None),'config',None)
    vision=capabilities(getattr(connection,'model',''),getattr(connection,'base_url',''))['vision']
    def permission(tool):
        decision = decision_for(self.store.get_permission_policy(project_id), tool)
        if decision == "deny" and run_id:
            self.store.append_audit(thread.id, run_id, "permission_denied", {"tool": tool})
        return decision

    breaker = BreakerState()
    image_fn = lambda descriptor: engineering_image_block(self.state, project_id, descriptor)  # noqa: E731
    tools = [_tool_from_spec(spec, self.registry, thread.id, self._mutation_lock, active,
                             self._workspace_save_guard,
                             image_fn,
                             vision_enabled=vision, permission=permission, breaker=breaker) for spec in specs]
    # Events and receipts keep the readable registry spelling.
    self._display_names = {exposed_name(spec.name): spec.name for spec in specs}
    granted = self.store.granted_tools(project_id, thread.id)

    def needs_approval(spec, request):
        from app.agent3.tools import ToolError

        call = ToolCall(name=spec.name, arguments=request.tool_call.get("args") or {})
        try:
            actual = resolve_call(self.registry, call)
        except ToolError:
            return False
        decision = decision_for(self.store.get_permission_policy(project_id), actual.name)
        # Budget edits have their own user-confirmed spending control.
        if actual.name == "memory.propose":
            return action_needs_approval(self.registry, call, granted)
        if decision != "ask" or actual.name in granted:
            return False
        from app.agent3.permissions import TOOL_DOMAINS

        return TOOL_DOMAINS.get(actual.name) == "isolated_modeling" or action_needs_approval(
            self.registry, call, granted,
        )

    gated = {exposed_name(spec.name): {"allowed_decisions": ["approve", "reject"],
             "when": lambda request, spec=spec: needs_approval(spec, request)} for spec in specs}
    def valid_question(request):
        try:
            QuestionArgs.model_validate(request.tool_call.get("args") or {})
            return True
        except ValueError:
            return False  # The tool reports validation feedback for repair.
    gated["ask_user"] = {"allowed_decisions": ["respond"], "when": valid_question}
    model = _to_langchain_model(self.state, token, run_id, reasoning_effort=effective_effort)
    from app.agent3.model_tools import ProviderSchemaMiddleware

    fallback_pinned = (
        self.store.latest_thread_pinned_parms(thread.id)
        if hasattr(self.store, "latest_thread_pinned_parms")
        else None
    )
    ui_ctx = payload.get("ui_context")
    active_pinned = (ui_ctx.get("pinned_parms") if isinstance(ui_ctx, dict) else None) or fallback_pinned
    context = AgentContextMiddleware(
        self,
        thread,
        ui_ctx,
        fallback_pinned_parms=fallback_pinned,
        vision_enabled=vision,
        image_block=image_fn,
    )
    middleware: list[Any] = [MalformedToolCallsMiddleware(), ProviderSchemaMiddleware(),
                             self._workspace_save_guard, context]
    if gated:
        middleware.append(HumanInTheLoopMiddleware(interrupt_on=gated, interrupt_mode="per_call"))
    if active_pinned:
        middleware.append(PinnedParamGuardMiddleware(self, active_pinned, breaker=breaker))
    budget = TaskBudgetMiddleware(self, audit)
    middleware.append(budget)
    from openai import (
        APIConnectionError,
        APIStatusError,
        APITimeoutError,
        InternalServerError,
        RateLimitError,
    )

    def _retryable_model_error(error: BaseException) -> bool:
        if isinstance(
            error,
            (httpx.TimeoutException, httpx.NetworkError, APIConnectionError, APITimeoutError, RateLimitError, InternalServerError),
        ):
            return True
        if isinstance(error, APIStatusError):
            return getattr(error, "status_code", None) in {429, 500, 502, 503, 504}
        return False

    middleware.append(ModelRetryMiddleware(
        max_retries=2,
        retry_on=_retryable_model_error,
        on_failure="error",
        initial_delay=1.0,
        backoff_factor=2.0,
    ))
    # Let LangChain handle transient tool errors and call budgets. The internal
    # registry still classifies STALE_BASE/UNKNOWN_EFFECT and those exceptions are
    # never retried by the selected tool list.
    middleware.append(ToolErrorMiddleware(
        on_error=lambda error, request: f"Tool failed: {error}. Treat this as an observation; do not claim success."
    ))
    def retryable(error: BaseException) -> bool:
        text = str(error)
        # Stale/revision/write/render-artifact outcomes are deterministic and must never be retried.
        return not any(code in text for code in ("STALE_BASE", "UNKNOWN_EFFECT", "NON_READ_NO_RETRY",
                                                 "APPROVAL", "Cancelled", "cancelled"))

    # The connection's retry policy decides the scope. Writes never retry, whatever
    # the setting: a repeated write can duplicate a workspace or solver effect.
    policy = getattr(self.state, "a3retry", "default")
    # Only retry strictly read-only tools (never write/execute/ledger mutation facades).
    pure_read_facades = {"vsp_inspect", "vsp_compare"}
    read_tools = [
        exposed_name(spec.name) for spec in specs
        if spec.name in pure_read_facades or (spec.effect == "read" and spec.name not in ACTIONS and spec.name != "ask_user")
    ]
    default_retry = [name for name in DEFAULT_RETRY_TOOLS if name in read_tools]
    retry_tools = {"default": default_retry, "always": read_tools}.get(policy)
    if policy != "never" and retry_tools:
        middleware.append(ToolRetryMiddleware(max_retries=2, tools=retry_tools,
                                               retry_on=retryable))
    # A single persisted task budget bounds all continuations and HITL resumes.
    # Compaction is LangChain's own middleware: it summarizes older messages when
    # the thread nears the token budget and keeps the recent tail intact.

    # Keep a substantial working set before compacting. Deep engineering runs
    # across complex .vsp3 models routinely reach 55k-80k tokens before final
    # ledger closure; compacting at 60k erased completed analysis/save state.
    trigger_tokens = context_tokens()
    keep_messages = context_keep_messages()
    from langchain.agents.middleware import ClearToolUsesEdit, ContextEditingMiddleware
    middleware.append(ContextEditingMiddleware(edits=[ClearToolUsesEdit(
        trigger=context_edit_tokens(),
        keep=8, clear_tool_inputs=True,
        # Preserve the design/evidence ledger and compact edits; clear bulky older
        # tool outputs AND inputs (e.g. 10 KB vsp_python scripts) to bound context
        # and prevent copy-paste repetition loops while keeping the last 8 intact.
        exclude_tools=list(CONTEXT_PRESERVE_TOOLS),
        placeholder="[Earlier observation cleared; retrieve a bounded page for the same reference if needed.]",
    )]))
    from langchain_core.runnables import RunnableLambda
    middleware.append(SummarizationMiddleware(
        model=model, summarizer=RunnableLambda(lambda messages: budget.summarize(model, messages)),
        trigger=("tokens", trigger_tokens),
        keep=("messages", keep_messages),
    ))
    # Place audit after guards: a native approval rejection or replay is not a
    # handler dispatch. Model attempts are observed inside LangChain model retry.
    if audit is not None:
        middleware.append(AuditMiddleware(audit))
    if run_id:
        middleware.append(TraceStepMiddleware(self.store, thread.id, run_id))
    middleware.append(TraceMiddleware())
    agent = create_agent(
        model,
        tools=tools,
        system_prompt=context.system_prompt,
        middleware=middleware,
        checkpointer=saver,
    )
    return agent, saver
