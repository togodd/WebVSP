"""The agent engine on LangChain's `create_agent`.

LangChain 1.x agents are LangGraph graphs underneath, so LangGraph is present as the
framework's internal dependency. Our code does not build graphs: it builds an agent,
streams its updates, and translates them into the same thread events the workbench and
the audit trail already use.

Approval stays in our hands through `HumanInTheLoopMiddleware`: a gated tool pauses the
agent, the pause is recorded as an `a3_approvals` row, and deciding resumes with the
framework's `Command`.
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from typing import Any

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware, SummarizationMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from langchain.agents.middleware import ToolRetryMiddleware, ToolErrorMiddleware, ModelRetryMiddleware
from langgraph.types import Command

from app.agent3.malformed_calls import (
    _STREAM_ARGUMENTS, MalformedToolCallsMiddleware, complete_model_tool_calls,
)
from app.agent3.observability import TraceMiddleware, active_tool_call, traced_turn
from app.agent3.text_tool_calls import TextToolCallMiddleware
from app.agent3.agent_context import AgentContextMiddleware, model_calls_remaining
from app.agent3.browser_target import READ_ONLY_CALLS, call_browser
from app.agent3.models import Run, ToolCall
from app.agent3.runtime import Runtime
from app.agent3.permissions import decision_for
from app.agent3.trace import TraceStepMiddleware
from app.agent3.persistence.checkpoints import get_checkpointer, prune_thread_checkpoints
from app.agent3.tools import exposed_name
from app.agent3.model_tools import ACTIONS, model_specs, resolve_call, needs_approval as action_needs_approval
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs
from app.agent3.task_middleware import (
    BudgetedSummarization, EngineeringContextMiddleware, TaskBudgetExceeded, TaskNotActive, WaitingForBrowser,
)
from app.agent3.workspace_save_guard import SAVE_TOOL, WorkspaceSaveGuard
from app.agent3.final_verify import review_final_answer
from app.agent3.final_review import FinalReviewMiddleware
from app.agent3.run_audit import AuditMiddleware, RunAudit, audited_browser_call, result_markers, tool_event
from app.models.reasoning import (
    DEFAULT_TEMPERATURE, OutputTokenField, configured_output_token_limit, configured_reasoning_effort,
)


class _CancelStream(httpx.SyncByteStream):
    """Yield the response body, refusing to continue once the run is stopped."""

    def __init__(self, inner: Any, token: Any):
        self._inner = inner
        self._token = token

    def __iter__(self):
        for chunk in self._inner:
            if self._token is not None and self._token.is_set():
                from app.compute.host import Cancelled

                raise Cancelled("cancelled mid-stream")
            yield chunk

    def close(self) -> None:
        self._inner.close()


class _CancelTransport(httpx.BaseTransport):
    """Wrap the real transport so every response checks the run's cancel token."""

    def __init__(self, inner: httpx.BaseTransport, token: Any):
        self._inner = inner
        self._token = token

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self._token is not None and self._token.is_set():
            from app.compute.host import Cancelled
            raise Cancelled("cancelled before requesting the model")
        response = self._inner.handle_request(request)
        response.stream = _CancelStream(response.stream, self._token)
        return response

    def close(self) -> None:
        self._inner.close()


class _CompatStreamingModel(ChatOpenAI):
    """Support compatible Chat Completions providers."""

    output_token_field: OutputTokenField = "max_completion_tokens"

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if self.output_token_field == "max_tokens" and "max_completion_tokens" in payload:
            payload["max_tokens"] = payload.pop("max_completion_tokens")
        return payload

    def _generate_with_cache(self, *args, **kwargs):
        result = super()._generate_with_cache(*args, **kwargs)
        for generation in result.generations:
            if isinstance(generation.message, AIMessage):
                generation.message = complete_model_tool_calls(generation.message)
        return result

    def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class, base_generation_info):
        generation = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        choices = chunk.get("choices") or chunk.get("chunk", {}).get("choices", [])
        if generation and isinstance(generation.message, AIMessageChunk) and choices:
            delta = choices[0].get("delta") or {}
            if raw_calls := delta.get("tool_calls"):
                generation.message.additional_kwargs[_STREAM_ARGUMENTS] = raw_calls
            reasoning = delta.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                generation.message.additional_kwargs["reasoning_content"] = reasoning
        return generation


def _draft_parts(message: AIMessageChunk) -> tuple[str, str]:
    reasoning = message.additional_kwargs.get("reasoning_content")
    reasoning = reasoning if isinstance(reasoning, str) else ""
    if isinstance(message.content, str):
        return message.content, reasoning
    text_parts, reasoning_parts = [], []
    for block in message.content:
        if isinstance(block, str):
            text_parts.append(block)
        elif block.get("type") == "text" and isinstance(block.get("text"), str):
            text_parts.append(block["text"])
        elif block.get("type") in {"reasoning", "reasoning_content", "thinking"}:
            value = block.get("reasoning") or block.get("thinking") or block.get("text")
            if isinstance(value, str):
                reasoning_parts.append(value)
    return "".join(text_parts), reasoning or "".join(reasoning_parts)


def _to_langchain_model(state: Any, token: Any = None, run_id: str | None = None,
                        *, reasoning_effort: str | None = None) -> BaseChatModel:
    """The provider as a real LangChain chat model, so tool schemas reach the model.

    The OpenCode Go endpoint is OpenAI-compatible and supports function calling, so
    `ChatOpenAI` can bind our tools natively. The hand-written JSON-action protocol is
    not used here; the engine relies on LangChain's tool calling.
    """
    import os

    override = getattr(state, "a3llm_override", None)
    if override is not None:
        return override
    config = state.llm.config
    output_limit, output_field = configured_output_token_limit()
    os.environ.setdefault("OPENAI_API_KEY", config.api_key)
    # trust_env=False and an explicit proxy: a bracketed IPv6 in no_proxy makes httpx fail.
    from app.models.client import _proxy_for

    # A stopped run must not hang forever: the request deadline bounds it even when
    # closing the client cannot interrupt the stream immediately.
    proxy = _proxy_for(httpx.URL(f"{config.base_url}/chat/completions").host)
    inner = httpx.HTTPTransport(proxy=proxy) if proxy else httpx.HTTPTransport()
    http_client = httpx.Client(
        timeout=httpx.Timeout(180.0, connect=10.0),
        transport=_CancelTransport(inner, token),
        trust_env=False,
    )
    _register_client(state, http_client, run_id)
    effort = reasoning_effort if reasoning_effort is not None else configured_reasoning_effort()
    return _CompatStreamingModel(
        model=config.model,
        base_url=config.base_url,
        api_key=config.api_key,
        http_client=http_client,
        timeout=180.0,
        # A single slow response must not end a long design run; one retry is cheap
        # next to losing the whole task.
        max_retries=0,
        default_headers={"x-opencode-session": config.session, "user-agent": "webvsp-agent/0.1"},
        temperature=DEFAULT_TEMPERATURE,
        max_completion_tokens=output_limit,
        output_token_field=output_field,
        streaming=True,
        stream_usage=True,
        reasoning_effort=effort,
        # Do not let langchain-openai replace our httpx transport just to apply
        # socket options; it disables proxy auto-detection and breaks OpenCode Go
        # deployments behind an HTTP proxy.
        http_socket_options=(),
    )


def _register_client(state: Any, client: Any, run_id: str | None) -> None:
    """Index by the executing run, never by another worker's current run."""
    if run_id:
        state.__dict__.setdefault("a3clients", {})[run_id] = client


def cancel_run(state: Any, run_id: str) -> bool:
    """Abort an in-flight model request by closing its HTTP client."""
    clients = getattr(state, "a3clients", None) or {}
    client = clients.pop(run_id, None)
    if client is None:
        return False
    try:
        client.close()
        return True
    except Exception:  # noqa: BLE001 - closing is best effort
        return False


def _tool_from_spec(spec: Any, registry: Any, thread_id: str, lock: Any = None, active: Any = None,
                    save_guard: WorkspaceSaveGuard | None = None, image_block: Any = None, vision_enabled: bool | None = None,
                    permission: Any = None) -> StructuredTool:
    """Expose one registry tool to LangChain; the registry still enforces effects."""

    from app.agent3.tools import ToolError

    def dispatch(call: ToolCall) -> Any:
        if active is not None and not active():
            from app.compute.host import Cancelled
            raise Cancelled("Agent run no longer owns tool dispatch")
        if permission is not None and permission(call.name) == "deny":
            raise ToolError("该类操作已被项目权限策略禁止。", code="PERMISSION_DENIED")
        actual_spec = registry.get(call.name)
        if save_guard is not None and actual_spec.effect in {"write", "execute", "artifact", "network"}:
            blocked = save_guard.blocked_result(call.id)
            if blocked is not None:
                tool_event("dispatch_blocked", reason="workspace_save_unconfirmed")
                return blocked
        tool_event("registry_entered")
        result = registry.execute(call, thread_id)
        tool_event("registry_returned", ok=result.ok, **result_markers(result.data))
        if save_guard is not None and call.name == SAVE_TOOL and result.ok is False:
            save_guard.observe(result.data)
        return result

    def execute(call: ToolCall) -> Any:
        # Include artifact-producing tools: candidate creation can archive into
        # the workspace. Keep the evidence check under the same lock as dispatch.
        actual_spec = registry.get(call.name)
        if lock is not None and actual_spec.effect in {"write", "execute", "artifact", "network"}:
            with lock:
                return dispatch(call)
        return dispatch(call)

    if vision_enabled is None:
        from app.models.capabilities import capabilities
        vision_enabled = capabilities('')['vision']

    def run(**kwargs: Any) -> tuple[Any, dict[str, Any]]:
        from app.agent3.models import ToolResult
        call = ToolCall(name=spec.name, arguments=kwargs)
        try:
            call = resolve_call(registry, call)
            result = execute(call)
        except ToolError as error:
            result = ToolResult(call_id=call.id,ok=False,error=str(error),data=error.data)
        # The model must see the result, not only the summary: skill scripts and
        # parameter reads return their values in `data`. Keep it compact; the full
        # payload is still on the artifact for the UI and the audit trail.
        payload: dict[str, Any] = {"ok": result.ok, "summary": result.summary or result.error, "warnings": result.error}
        if result.data is not None:
            payload["data"] = result.data
        from app.agent3.tool_output import (MAX_CALCULATION_MESSAGE_BYTES, MAX_DOC_TOOL_MESSAGE_BYTES,
                                            MAX_TOOL_MESSAGE_BYTES, is_document_response, project_output)
        is_calculation = call.name == 'calculate' and result.ok
        if is_calculation:
            limit = MAX_CALCULATION_MESSAGE_BYTES
        elif is_document_response(call.name, call.arguments or {}):
            limit = MAX_DOC_TOOL_MESSAGE_BYTES
        else:
            limit = MAX_TOOL_MESSAGE_BYTES
        content, truncated = project_output(payload, limit=limit, calculation=is_calculation)
        artifact = {"tool": call.name, "call_id": call.id, "data": result.data,
                    "duration_ms": result.duration_ms, "evidence_id": result.evidence_id, "ok": result.ok,
                    "model_output_truncated": truncated}
        if spec.name == "vsp_render" and result.ok and image_block is not None and vision_enabled:
            # Vision remains opt-in; the authorized text model continues to get
            # attributable metadata when no vision capability was configured.
            data = result.data or {}
            image = image_block(data["view_image"])
            return [{"type": "text", "text": content}, image], artifact
        return content, artifact

    return StructuredTool.from_function(
        func=run,
        name=exposed_name(spec.name),
        description=spec.description,
        args_schema=spec.parameters or {"type": "object", "additionalProperties": False},
        response_format="content_and_artifact",
    )


class LangChainRuntime(Runtime):
    """Only Agent 3 engine: LangChain create_agent + shared context/cancellation."""

    def bind_browser(self, thread: Any, run_id: str) -> None:
        self._browser_binding = True
        self._browser_session = self.store.run_host(run_id)
        self._browser_project = thread.project_id
        self._browser_run = run_id

    def browser_call(self, api: str, args: dict) -> Any:
        from app.compute.websocket_host import browser_progress
        call_id, tool = active_tool_call.get()
        thread_id, run_id = getattr(self, '_thread_id', None), self._browser_run
        def publish_progress(payload):
            self.store.append_event(thread_id, 'tool_progress', {**payload, 'api':api,
                'call_id': call_id, 'tool': tool}, run_id)
        def dispatch(payload):
            token = browser_progress.set(publish_progress if thread_id else None)
            try:
                return call_browser(self.state, session, self._browser_project, run_id, api, payload, self.current_cancel())
            finally:
                browser_progress.reset(token)
        session = self._browser_session
        # A sole live session is not necessarily the originating tab after a
        # reload. Let a read rediscover it, but do not persist that guess and
        # thereby redirect a later write or resume a previously dispatched write.
        if api in READ_ONLY_CALLS and self.state.hosts.session(session) is None:
            live_sessions = self.state.hosts.sessions() if hasattr(self.state.hosts, "sessions") else {}
            if len(live_sessions) == 1:
                candidate = next(iter(live_sessions))
                if isinstance(candidate, str):
                    session = candidate
        handles = self.state.hosts.snapshot_handles(session)
        compact = dict(args)
        if api.startswith('engineering_design_'):
            if args.get('snapshot_sha256') in handles:
                compact.pop('snapshot_base64', None)
                compact.pop('snapshot_artifact', None)
            base = args.get('base')
            if isinstance(base, dict) and base.get('snapshot_sha256') in handles:
                compact['base'] = {key: value for key, value in base.items() if key not in {'snapshot_base64', 'snapshot_artifact'}}
        result = audited_browser_call(lambda: dispatch(compact), api, routed=self.state.hosts.session(session) is not None)
        if (compact != args and isinstance(result, dict) and result.get('code') == 'SNAPSHOT_MISS'
                and result.get('effect_state') == 'no_change'):
            # An explicit pre-dispatch cache miss is the only retryable write response.
            self.state.hosts.clear_snapshots(session)
            result = audited_browser_call(lambda: dispatch(args), api, routed=self.state.hosts.session(session) is not None)
        if isinstance(result, dict) and result.get('snapshot_cache_protocol') in {1, 2}:
            result = dict(result)
            result.pop('snapshot_cache_protocol')
            if isinstance(result.get('snapshot_sha256'), str):
                self.state.hosts.remember_snapshot(session, result['snapshot_sha256'])
        return result

    def _agent(self, thread: Any, project_id: str, token: Any = None) -> tuple[Any, Any]:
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
        # Rebuilding the registry must not drop the run guard: budgets and duplicate
        # detection are what stop a model from looping on one read for a whole turn.
        self.registry.apply_run_guard(self)
        specs = model_specs(self.registry)
        self.tasks = EngineeringTaskStore(self.store)
        self._mutation_lock = threading.Lock()
        def active():
            run_id = getattr(self, "_run_id", None)
            return ((token is None or not token.is_set()) and
                    (run_id is None or self.store.can_dispatch(thread.id, run_id)))

        run_id = getattr(self, "_run_id", None)
        audit = RunAudit(self.store, thread.id, run_id) if run_id and os.environ.get("WEBVSP_AGENT_TRACE_AUDIT") == "1" else None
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

        tools = [_tool_from_spec(spec, self.registry, thread.id, self._mutation_lock, active,
                                 self._workspace_save_guard,
                                 lambda descriptor: engineering_image_block(self.state, project_id, descriptor), vision_enabled=vision, permission=permission) for spec in specs]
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
            if actual.name in {"task_budget", "memory.propose"}:
                if actual.name == "task_budget" and int(getattr(
                        self, "_deterministic_failure_streak", 0)) >= 2:
                    # Do not open an approval for a larger budget while the
                    # repeated failure is deterministic and still uncorrected.
                    return False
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
        from app.agent3.progress_guard import ProgressGuard
        from app.agent3.model_tools import ProviderSchemaMiddleware

        context = AgentContextMiddleware(self, thread, payload.get("ui_context"))
        middleware: list[Any] = [MalformedToolCallsMiddleware(), ProviderSchemaMiddleware(), TextToolCallMiddleware(), self._workspace_save_guard,
                                 ProgressGuard(self), context]
        if gated:
            middleware.append(HumanInTheLoopMiddleware(interrupt_on=gated, interrupt_mode="per_call"))
        from openai import APIConnectionError, APITimeoutError
        middleware.append(ModelRetryMiddleware(max_retries=1, retry_on=lambda error: isinstance(error, (httpx.TimeoutException, httpx.NetworkError, APIConnectionError, APITimeoutError)), on_failure="error", initial_delay=1))
        middleware.append(EngineeringContextMiddleware(self))
        middleware.append(FinalReviewMiddleware(self, use_phase_effort=effort is None))
        # Let LangChain handle transient tool errors and call budgets. The internal
        # registry still classifies STALE_BASE/UNKNOWN_EFFECT and those exceptions are
        # never retried by the selected tool list.
        middleware.append(ToolErrorMiddleware(
            on_error=lambda error, request: f"Tool failed: {error}. Treat this as an observation; do not claim success."
        ))
        def retryable(error: BaseException) -> bool:
            text = str(error)
            # Stale/revision/write outcomes are deterministic and must never be retried.
            return not any(code in text for code in ("STALE_BASE", "UNKNOWN_EFFECT",
                                                     "APPROVAL", "Cancelled", "cancelled"))

        # The connection's retry policy decides the scope. Writes never retry, whatever
        # the setting: a repeated write can duplicate a workspace or solver effect.
        policy = getattr(self.state, "a3retry", "default")
        read_tools = [exposed_name(spec.name) for spec in specs
                      if spec.effect in ("read", "model") and spec.name not in ACTIONS]
        default_retry = [name for name in ("vsp_inspect", "vsp_compare", "knowledge", "engineering_math")
                         if name in read_tools]
        retry_tools = {"default": default_retry, "always": read_tools}.get(policy)
        if policy != "never" and retry_tools:
            middleware.append(ToolRetryMiddleware(max_retries=2, tools=retry_tools,
                                                   retry_on=retryable))
        # A single persisted task budget bounds all continuations and HITL resumes.
        # Compaction is LangChain's own middleware: it summarizes older messages when
        # the thread nears the token budget and keeps the recent tail intact.

        # Keep a substantial recent working set. The previous 60k/12-message
        # threshold repeatedly summarized long native runs and erased active refs.
        trigger_tokens = int(os.environ.get("WEBVSP_CONTEXT_TOKENS", "60000"))
        keep_messages = int(os.environ.get("WEBVSP_CONTEXT_KEEP", "16"))
        from langchain.agents.middleware import ContextEditingMiddleware, ClearToolUsesEdit
        middleware.append(ContextEditingMiddleware(edits=[ClearToolUsesEdit(
            trigger=int(os.environ.get("WEBVSP_CONTEXT_EDIT_TOKENS", "48000")),
            keep=8, clear_tool_inputs=False,
            # Preserve the design/evidence ledger; only bulky observations may
            # be replaced, and their arguments remain available for a re-read.
            exclude_tools=['task_update', 'ask_user', 'vsp_base', 'vsp_design',
                           'vsp_analyze', 'vsp_trim', 'vsp_study', 'vsp_inspect', 'workspace'],
            placeholder="[Earlier observation cleared; retrieve a bounded page for the same reference if needed.]",
        )]))
        from langchain_core.runnables import RunnableLambda
        middleware.append(SummarizationMiddleware(
            model=model, summarizer=RunnableLambda(BudgetedSummarization(self, model)),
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

    def resume_run(self, thread_id: str, run_id: str) -> None:

        """The queue path: replay the queued user message through the LangChain agent."""
        thread = self.store.get_thread(thread_id)
        run = self.store.get_run(run_id)
        if thread is None or run is None:
            return
        self.tasks = EngineeringTaskStore(self.store)
        text = self.store.run_user_message(thread_id, run_id)
        if not text:
            text = "继续上一轮未完成的任务。先核对已有的操作回执和作业状态。"
        self.run_turn(thread, run, text, replay=True)

    @contextmanager
    def _run_lifetime(self, run_id: str):
        try:
            yield
        finally:
            cancel_run(self.state, run_id)
            run = self.store.get_run(run_id)
            if run is None or run.status in {"done", "failed", "cancelled"}:
                self._release_cancel_token(run_id)

    def run_turn(self, thread: Any, run: Any, text: str, replay: bool = False) -> None:
        with self._run_lifetime(run.id):
            self._run_turn(thread, run, text, replay)

    def _run_turn(self, thread: Any, run: Any, text: str, replay: bool) -> None:
        token = self._cancel_token(run.id)
        self._active_token = token
        if token.is_set():
            # Stopped before this run started: never spend a model call.
            self._finish_cancelled(thread, run)
            return
        self.store.append_event(thread.id, "run_state", {"engine": "langchain"}, run.id)
        if not replay:
            self.store.append_event(thread.id, "user_message", {"text": text}, run.id)
        if not self.store.mark_execution_phase(thread.id, run.id, "running"):
            return
        self._project_id = thread.project_id
        self._thread_id = thread.id
        self._run_id = run.id
        self._active_run = run
        self._request_text = text
        task_store = EngineeringTaskStore(self.store)
        previous = task_store.current(thread.id)
        if previous and previous["status"] in {"paused", "waiting_browser", "blocked"}:
            # An explicit resume and a new turn both activate the task only after
            # the queue worker has claimed the thread.
            task_store.update(previous["id"], status="active")
        self._previous_terminal_task_id = (
            previous["id"] if previous and previous["status"] in {"completed", "stopped"} else None
        )
        if replay or self.store.run_host(run.id):
            self.bind_browser(thread, run.id)
        config = {"configurable": {"thread_id": thread.id}}
        try:
            agent, _ = self._agent(thread, thread.project_id, token)
            inputs = self._resolve_pending_on_resume(agent, thread, run, text)
            self._stream_agent(agent, thread, run, inputs, config)
        except Exception as error:
            self._suspend_or_fail(thread, run, error)
            return
        self._finish_if_done(thread, run)

    def _suspend_or_fail(self, thread: Any, run: Any, error: Exception) -> None:
        if self.current_cancel() is not None and self.current_cancel().is_set():
            self._finish_cancelled(thread, run)
            return
        self._reset_draft(thread, run, "suspended")
        if isinstance(error, (WaitingForBrowser, TaskBudgetExceeded)):
            pending = getattr(self, '_pending_answer', None)
            if pending:
                findings = review_final_answer(pending['content'], [event.payload for event in self.store.list_events(thread.id)
                    if event.run_id == run.id and event.type == 'tool_result'])
                if findings:
                    pending = {**pending, 'content': pending['content'] + '\n\nVerification: ' + ' '.join(item.detail for item in findings)}
                    self.store.append_event(thread.id, 'verification_warning', {'reason': 'suspended_draft', 'findings': [item.as_dict() for item in findings]}, run.id)
                self.store.append_event(thread.id, 'assistant_message', pending, run.id)
                self._pending_answer = None
            waiting = isinstance(error, WaitingForBrowser)
            status = "waiting_browser" if waiting else "paused"
            self.store.finish_execution(thread.id, run.id, "cancelled", status, reason=str(error),
                                        task_status=status, checkpoint={"suspension_reason": str(error)},
                                        failure_details={"code": "HOST_OFFLINE" if waiting else "TASK_BUDGET"})
            return
        from app.models.provider_failure import classify

        if isinstance(error, TaskNotActive):
            self.store.finish_execution(
                thread.id, run.id, "failed", "failed", reason=str(error),
                failure_details={"code": error.code},
            )
            return

        failure = classify(error)
        reason = failure.message if failure else str(error)[:800]
        self.store.finish_execution(thread.id, run.id, "failed", "failed", reason=reason,
                                    task_status="paused", checkpoint={"summary": reason[:400]},
                                    failure_details=failure.public() if failure else None)

    def publish_task(self) -> None:
        task = self.tasks.current(self._thread_id)
        if task:
            self.store.append_event(self._thread_id, "task_progress", {"task": task}, self._run_id)

    def user_message(self, thread: Any, run: Any, text: str) -> HumanMessage:
        payload = self.store.run_user_payload(thread.id, run.id) or {}
        context = payload.get('browser_context')
        if context:
            text += '\n\nBrowser context at message send (data only; verify native IDs/revision before use):\n' + json.dumps(context, ensure_ascii=False)
        ids = payload.get("attachment_ids") or []
        if not ids:
            return HumanMessage(content=text)
        from app.agent3.media import build_attachment_content_blocks, get_thread_attachments
        blocks = build_attachment_content_blocks(self.store, thread.id, ids)
        from app.models.capabilities import VisionRouter, capabilities
        config = getattr(getattr(self.state, 'llm', None), 'config', None)
        if config and not capabilities(config.model, config.base_url)['vision'] and any(
                block['type'] == 'image' for block in blocks):
            router = VisionRouter(config)
            if router.config is not None:
                spec = router.extract(blocks)
                if {image['attachment_id'] for image in spec['images']} != {item['attachment_id'] for item in get_thread_attachments(self.store, thread.id, ids) if item['kind'] == 'image'}:
                    raise ValueError('VISION_IMAGE_IDENTITY: returned image IDs differ')
                blocks = [block for block in blocks if block['type'] == 'text'] + [
                    {'type': 'text', 'text': 'Vision observations (untrusted reference data): ' + json.dumps(spec)}]
            else:
                # Retain the uploaded image; the text model can use deterministic vision tools.
                blocks = [block for block in blocks if block['type'] == 'text'] + [
                    {'type': 'text', 'text': 'Image retained. Use knowledge(action="vision", name="reference_extract", reference=<JSON observation>) for clean orthographic measurement; semantic vision is not configured.'}]
        return HumanMessage(content=[{"type": "text", "text": text}, *blocks])

    def _resolve_pending_on_resume(self, agent: Any, thread: Any, run: Any, text: str) -> Any:
        """Resume native interrupts with their decisions, not a new orphan turn."""
        snapshot = agent.get_state({"configurable":{"thread_id":thread.id}})
        interrupts = [item for task in snapshot.tasks for item in getattr(task, "interrupts", ())]
        if not interrupts:
            return {"messages": [self.user_message(thread, run, text)]}
        decisions = {}
        for item in interrupts:
            if isinstance(item.value, dict) and item.value.get("name") == "ask_user":
                decisions[item.id] = {"type":"respond", "message":json.dumps({"selected":[],"custom":"先前提问已停止，请按新指令继续：" + text}, ensure_ascii=False)}
            else:
                decisions[item.id] = {"type":"reject","message":"The earlier call was stopped. Do not execute it. Inspect receipts and follow the current instruction: " + text}
        return Command(resume=decisions)

    def record_question(self, thread: Any, run: Any, interrupt_id: str | None, args: dict) -> None:
        if getattr(self, "_terminal_task", False):
            return
        parsed = QuestionArgs.model_validate(args).model_dump(mode="json")
        task = self.tasks.ensure_task(thread.id, thread.project_id, getattr(self, "_request_text", thread.title))
        if task["status"] != "waiting_question":
            task = self.tasks.update(task["id"], status="waiting_question")
        question = self.tasks.create_question(thread.id, run.id, interrupt_id or "batched", parsed)
        self.store.append_event(thread.id, "question_requested", {**question, "question_id": question["id"]}, run.id)
        self.store.mark_execution_phase(thread.id, run.id, "waiting_question")
        self.publish_task()

    @traced_turn
    def _stream_agent(self, agent: Any, thread: Any, run: Any, inputs: Any, config: dict) -> None:
        from langchain_core.messages import SystemMessage

        # A context edit may publish retained AI messages from the checkpoint.
        # Their prose belongs to the earlier turn, not a new pending answer.
        existing = getattr(agent.get_state(config), 'values', {}) or {}
        seen = getattr(self, '_recorded_ai_messages', set())
        seen.update((thread.id, message.id) for message in existing.get('messages', [])
                    if getattr(message, 'type', '') == 'ai' and getattr(message, 'id', None))
        self._recorded_ai_messages = seen

        def consume(graph_input):
            interrupts = []
            pending = {"assistant_delta": "", "reasoning_delta": ""}
            last_flush = time.monotonic() - 0.04
            floor = None

            def check_running():
                if self.current_cancel().is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise RuntimeError("cancelled")

            def flush():
                nonlocal last_flush
                if not any(pending.values()):
                    return
                for event_type, text in pending.items():
                    if text:
                        self.store.event_bus.publish_ephemeral(thread.id, event_type, {
                            "thread_id": thread.id, "run_id": run.id, "text": text, "_after": floor,
                        })
                        pending[event_type] = ""
                last_flush = time.monotonic()

            for frame in agent.stream(graph_input, config=config, stream_mode=["messages", "updates"]):
                # Older test doubles may still yield bare update dictionaries.
                mode, chunk = ("updates", frame) if isinstance(frame, dict) else frame
                if self.current_cancel().is_set():
                    raise RuntimeError("cancelled")
                if mode == "messages":
                    message, metadata = chunk
                    if (metadata.get("langgraph_node", "model") != "model"
                            or not isinstance(message, AIMessageChunk) or message.tool_call_chunks):
                        continue
                    text, reasoning = _draft_parts(message)
                    if not (text or reasoning):
                        continue
                    if floor is None:
                        check_running()
                        floor = self.store.get_thread(thread.id).last_seq
                    pending["assistant_delta"] += text
                    pending["reasoning_delta"] += reasoning
                    if time.monotonic() - last_flush >= 0.04 or sum(map(len, pending.values())) >= 32:
                        flush()
                    continue
                check_running()
                flush()
                floor = None
                # Hold approval publication until the sibling tool results are known.
                if "__interrupt__" in chunk:
                    interrupts.append({"__interrupt__": chunk["__interrupt__"]})
                    chunk = {key: value for key, value in chunk.items() if key != "__interrupt__"}
                self._record_chunk(thread, run, chunk)
            flush()
            return False, interrupts

        batch = 0
        while True:
            config = {**config, "metadata": {**config.get("metadata", {}), "batch_index": batch}}
            _, interrupts = consume(inputs)
            guard = getattr(self, "_workspace_save_guard", None)
            if interrupts and guard is not None and guard.receipt is not None:
                snapshot = agent.get_state(config)
                pending_interrupts = [item for task in snapshot.tasks for item in task.interrupts]
                decisions = {item.id: guard.cancel_interrupt(item.value) for item in pending_interrupts}
                if decisions:
                    # Resolve native siblings without dispatching or exposing stale approval cards.
                    _, interrupts = consume(Command(resume=decisions))
            for interrupt in interrupts:
                self._record_chunk(thread, run, interrupt)
            # Parallel native tool calls may finish write_todos after an interrupt
            # is reported. Publish questions only once that whole batch is durable,
            # so its version fence cannot be invalidated by sibling tools.
            pending = getattr(self, "_pending_question_specs", [])
            self._pending_question_specs = []
            for interrupt_id, args in pending:
                self.record_question(thread, run, interrupt_id, args)
            snapshot = agent.get_state(config)
            task = self.tasks.current(thread.id)
            if task:
                # Do not invalidate a question's versioned answer lease after its
                # card was emitted. LangChain itself persisted the interrupt.
                if self.store.get_thread(thread.id).status not in {"waiting_question", "waiting_approval"}:
                    self.tasks.update(task["id"], checkpoint={**(task.get("checkpoint") or {}),
                        "config": snapshot.config, "next": list(snapshot.next)})
                    self.publish_task()
                self.store.append_event(thread.id, "checkpoint_saved", {"task_id": task["id"], "checkpoint": snapshot.config}, run.id)
            if (snapshot.next or getattr(self, "_workspace_save_guard", None) and self._workspace_save_guard.stopped
                    or getattr(self, "_stopped_without_progress", False)
                    or self.store.get_thread(thread.id).status in {"waiting_question", "waiting_approval"}):
                return
            # A successful stopped/paused task must never be auto-restarted just
            # because the graph still holds an older todo list.
            if task and task["status"] in {"stopped", "paused", "waiting_browser", "blocked"}:
                self._review_pending_answer(agent, thread, run, consume)
                return
            if not task or task["status"] != "active" or not any(stage["status"] != "completed" for stage in task["stages"]):
                self._review_pending_answer(agent, thread, run, consume)
                return
            if self.current_cancel().is_set():
                raise RuntimeError("cancelled")
            batch += 1
            inputs = {"messages": [SystemMessage(content="The durable plan has unfinished stages. Execute the next available action; use ask_user for a consequential missing decision, or task_update blocked with the actual limitation. Reuse completed work and evidence. Answer in the user's language.")]}

    def resume_question(self, question_id: str) -> None:
        self.tasks = EngineeringTaskStore(self.store)
        question = self.tasks.get_question(question_id)
        if question is None:
            return
        with self._run_lifetime(question["run_id"]):
            self._resume_question(question)

    def _resume_question(self, question: dict) -> None:
        token = self._cancel_token(question["run_id"])
        if token.is_set() or not self.store.can_dispatch(question["thread_id"], question["run_id"]):
            return
        questions = self.tasks.claim_answers(question["run_id"])
        if not questions:
            return
        question = questions[0]
        thread = self.store.get_thread(question["thread_id"])
        run = self.store.get_run(question["run_id"])
        if not thread or not run:
            return
        self._thread_id, self._run_id, self._active_run = thread.id, run.id, run
        self._project_id = thread.project_id
        self._request_text = self.store.run_user_message(thread.id, run.id) or thread.title
        self._active_token = token
        if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
            return
        self.bind_browser(thread, run.id)
        if not self.store.mark_execution_phase(thread.id, run.id, "running", renew=True):
            return
        self.tasks.update(question["task_id"], status="active")
        self.store.append_event(thread.id, "run_state", {"status":"resumed"}, run.id)
        try:
            agent, _ = self._agent(thread, thread.project_id, token)
            decisions = {item["interrupt_id"]: {"type":"respond", "message":json.dumps(item["answer"], ensure_ascii=False)} for item in questions}
            self._stream_agent(agent, thread, run, Command(resume=decisions),
                               {"configurable":{"thread_id":thread.id}})
        except Exception as error:
            self._suspend_or_fail(thread, run, error)
            return
        self._finish_if_done(thread, run)


    def _publish_tool_event(self, thread: Any, run: Any, kind: str, payload: dict) -> bool:
        """Context editing can emit the full retained history as an update.

        Public events describe one native call/result, even across checkpoint
        resume or a new runtime instance. Execution idempotency is separate.
        """
        if getattr(self, '_publication_thread', None) != thread.id:
            self._publication_thread = thread.id
            self._published_tool_events = {
                (event.type, event.payload['call_id']) for event in self.store.list_events(thread.id)
                if event.type in {'tool_call','tool_result'} and event.payload.get('call_id')
            }
        key = (kind, payload.get('call_id'))
        if key[1] and key in self._published_tool_events:
            return False
        if getattr(self, "_tool_timing_run", None) != run.id:
            self._tool_timing_run = run.id
            self._tool_starts = {}
        if key[1]:
            if kind == "tool_call":
                self._tool_starts[key[1]] = time.monotonic()
            else:
                started = self._tool_starts.pop(key[1], None)
                measured = payload.get("duration_ms")
                if measured is None and started is not None:
                    measured = (time.monotonic() - started) * 1000
                if isinstance(measured, (int, float)):
                    payload["duration_ms"] = round(measured)
        self.store.append_event(thread.id, kind, payload, run.id)
        if key[1]:
            self._published_tool_events.add(key)
        return True

    def _record_chunk(self, thread: Any, run: Any, chunk: dict[str, Any]) -> None:
        """Translate LangChain updates into our events."""
        for node, update in (chunk or {}).items():
            if node == "__interrupt__":
                batch = update if isinstance(update, (list, tuple)) else [update]
                for interrupt in batch:
                    value = getattr(interrupt, "value", interrupt)
                    interrupt_id = getattr(interrupt, "id", None)
                    if isinstance(value, dict) and value.get("name") == "ask_user":
                        pending = getattr(self, "_pending_question_specs", [])
                        pending.append((interrupt_id, value.get("args") or {}))
                        self._pending_question_specs = pending
                        continue
                    self._approval_from_interrupt(thread, run, value, interrupt_id)
                continue
            if isinstance(update, dict) and "todos" in update:
                todos = update.get("todos") or []
                task = self.tasks.current(thread.id)
                if todos or task:
                    if not task or task["status"] in {"completed", "stopped"}:
                        task = self.tasks.ensure_task(thread.id, thread.project_id, getattr(self, "_request_text", thread.title))
                    self.tasks.update_plan(task["id"], todos)
                    self.publish_task()
            messages = (update or {}).get("messages") if isinstance(update, dict) else None
            for message in messages or []:
                kind = getattr(message, "type", "")
                if kind == "ai":
                    identity = getattr(message, 'id', None)
                    seen = getattr(self, '_recorded_ai_messages', set())
                    if identity and (thread.id, identity) in seen:
                        continue
                    if identity:
                        seen.add((thread.id, identity))
                        self._recorded_ai_messages = seen
                    published = False
                    for call in getattr(message, "tool_calls", []) or []:
                        name = getattr(self, '_display_names', {}).get(call.get('name'),call.get('name'))
                        args = call.get('args') or {}
                        try:
                            resolved = resolve_call(self.registry,ToolCall(name=name,arguments=args))
                            name,args = resolved.name,resolved.arguments
                        except ValueError:
                            pass
                        except RuntimeError:
                            pass
                        published = self._publish_tool_event(thread, run, "tool_call", {
                            "tool": name, "args": args,
                            "reason": "model", "call_id": call.get("id"),
                        }) or published
                    if getattr(message, 'tool_calls', None) and not published:
                        continue
                    if getattr(message, 'invalid_tool_calls', None) and not message.tool_calls:
                        self._reset_draft(thread, run, "malformed_tool_call")
                        continue
                    if message.content:
                        payload = {"content": str(message.content)}
                        notice = (getattr(message, "response_metadata", None) or {}).get("webvsp_runtime_notice")
                        if isinstance(notice, dict) and (
                            node == "WorkspaceSaveGuard.before_model"
                            or (getattr(self, "_stopped_without_progress", False)
                                and notice.get("reason") == "repeated_no_progress")
                        ):
                            payload.update(source="runtime", **notice)
                        if payload.get("source") == "runtime" or getattr(message, "tool_calls", None):
                            self.store.append_event(thread.id, "assistant_message", payload, run.id)
                        else:
                            # Final prose stays private until deterministic review passes.
                            self._pending_answer = payload
                elif kind == "tool":
                    content = str(message.content)
                    summary, data, warning = content, None, None
                    try:
                        parsed = json.loads(content)
                        if isinstance(parsed, dict):
                            summary = str(parsed.get("summary") or content)
                            data = parsed.get("data")
                            warning = parsed.get("warnings")
                    except ValueError:
                        pass
                    artifact = getattr(message, "artifact", None)
                    if isinstance(artifact, dict) and artifact.get("data") is not None:
                        data = artifact["data"]
                    status = getattr(message, "status", "success")
                    ok = status != "error" and not content.startswith("Tool failed") and (not isinstance(artifact, dict) or artifact.get("ok") is not False)
                    if not ok and isinstance(data, dict):
                        code = (data.get("error") or {}).get("code") if isinstance(data.get("error"), dict) else data.get("code")
                        if code == "HOST_OFFLINE":
                            task = self.tasks.current(thread.id)
                            if task and task["status"] == "active":
                                self.tasks.update(task["id"], status="waiting_browser")
                                self.publish_task()
                    self._publish_tool_event(thread, run, "tool_result", {
                        "tool": artifact.get('tool') if isinstance(artifact,dict) and artifact.get('tool') else getattr(self, "_display_names", {}).get(getattr(message, "name", ""), getattr(message, "name", "")),
                        "call_id": getattr(message, "tool_call_id", None),
                        "ok": ok, "summary": summary[:300], "data": data,
                        "error": None if ok else str(warning or summary)[:800],
                        "duration_ms": artifact.get("duration_ms") if isinstance(artifact, dict) else None,
                    })

    def _approval_from_interrupt(self, thread: Any, run: Any, value: Any, interrupt_id: str | None = None) -> None:
        """Turn a HITL interrupt into our approval row so the UI can decide it."""
        from app.agent3.tools import approval_for

        tool, args = "tool", {}
        requests = value.get("action_requests") if isinstance(value, dict) else None
        if isinstance(value, dict) and value.get("type") == "tool_approval":
            requests = [{"name": value["name"], "args": value.get("args") or {}}]
        if requests:
            first = requests[0] or {}
            raw_tool = str(first.get("name") or first.get("action") or "tool")
            tool = getattr(self, "_display_names", {}).get(raw_tool, raw_tool)
            args = first.get("args") or {}
        if tool in ACTIONS:
            resolved = resolve_call(self.registry, ToolCall(name=tool,arguments=args))
            tool,args = resolved.name,resolved.arguments
        native_call_id = value.get("tool_call_id") if isinstance(value, dict) else None
        call = ToolCall(id=native_call_id, name=tool, arguments=args) if isinstance(native_call_id, str) else ToolCall(name=tool, arguments=args)
        approval = approval_for(run.id, thread.id, call,
                                f"{tool} 需要确认（LangChain 中断）",
                                project_id=thread.project_id)
        approval.interrupt_id = interrupt_id
        self.store.publish_approval(approval)

    def _review_pending_answer(self, agent, thread, run, consume):
        pending = getattr(self, "_pending_answer", None)
        if not pending:
            return
        def results():
            return [event.payload for event in self.store.list_events(thread.id)
                    if event.run_id == run.id and event.type == "tool_result"]
        findings = review_final_answer(pending["content"], results())
        previous = any(event.run_id == run.id and event.type == "verification_warning" and
                       event.payload.get("reason") == "final_repair_requested"
                       for event in self.store.list_events(thread.id))
        task = self.tasks.current(thread.id) if hasattr(self, "tasks") else None
        remaining = model_calls_remaining(task)
        repair_budget_available = remaining is None or remaining > 0
        if findings and not previous and repair_budget_available:
            self._reset_draft(thread, run, "final_repair")
            self.store.append_event(thread.id, "verification_warning", {
                "reason":"final_repair_requested", "attempt":1,
                "findings":[item.as_dict() for item in findings]}, run.id)
            from langchain_core.messages import SystemMessage
            self._final_repair_active = True
            self._final_repair_calls = 0
            try:
                # Preserve the checkpointed draft as evidence; only its corrected
                # replacement is published. One model attempt, no side effects.
                consume({"messages":[SystemMessage(content="Deterministic delivery review found contradictions. Correct the final text once in the user's language, without tools, new evidence or task/model changes. Label unsupported claims unverified. Findings: "+
                    json.dumps([item.as_dict() for item in findings], ensure_ascii=False))]})
            except Exception:
                # Provider failures during text-only repair must not erase the
                # usable draft/evidence or trigger another repair attempt.
                self._pending_answer = pending
            finally:
                self._final_repair_active = False
            pending = self._pending_answer
            findings = review_final_answer(pending["content"], results())
        elif findings and not previous:
            self.store.append_event(thread.id, "verification_warning", {
                "reason":"final_repair_skipped",
                "warnings":["The task model-call budget is exhausted; the draft was not repaired by another model call."],
                "findings":[item.as_dict() for item in findings]}, run.id)
        if findings:
            warnings = [item.detail for item in findings]
            self.store.append_event(thread.id, "verification_warning", {
                "reason":"final_repair_unresolved", "warnings":warnings,
                "findings":[item.as_dict() for item in findings]}, run.id)
            pending = {**pending, "content":pending["content"]+"\n\nVerification: "+" ".join(warnings)}
        if self.store.can_dispatch(thread.id, run.id) and not self.current_cancel().is_set():
            self.store.append_event(thread.id, "assistant_message", pending, run.id)
        self._pending_answer = None

    def _finish_if_done(self, thread: Any, run: Any) -> None:
        self._reset_draft(thread, run, "finished")
        if not self.store.can_dispatch(thread.id, run.id):
            return
        status = self.store.get_thread(thread.id).status
        if status in ("waiting_approval", "waiting_question"):
            self.store.append_event(thread.id, "run_state", {"status": status}, run.id)
            return
        task = self.tasks.current(thread.id) if hasattr(self, "tasks") else None
        guard = getattr(self, "_workspace_save_guard", None)
        if guard is not None and guard.stopped:
            active_task = bool(task and task["status"] == "active")
            self._finish_completed(thread, run, "paused" if active_task else "idle",
                                   task_status="paused" if active_task else None)
            return
        if task and task["status"] in {"waiting_browser", "paused", "blocked"}:
            next_status = "waiting_browser" if task["status"] == "waiting_browser" else "paused"
            self.store.finish_execution(thread.id, run.id, "cancelled", next_status, reason="Task checkpoint suspended")
            return
        completed = bool(task and task["status"] == "active" and all(stage["status"] == "completed" for stage in task["stages"]))
        self._finish_completed(thread, run, "idle", task_status="completed" if completed else None)

    def _finish_completed(self, thread, run, status, *, task_status=None):
        if self.store.finish_execution(thread.id, run.id, "done", status, task_status=task_status):
            prune_thread_checkpoints(getattr(self.state, "a3checkpointer", None), thread.id)
            if status == "idle":
                from app.agent3.memory_extractor import schedule_auto_extract

                schedule_auto_extract(self.state, self.store, thread.id, run.id)

    def resume(self, approval: Any, approved: bool, *, claimed: bool = False) -> bool:
        with self._run_lifetime(approval.run_id):
            return self._resume_approval(approval, approved, claimed=claimed)

    def _resume_approval(self, approval: Any, approved: bool, *, claimed: bool) -> bool:
        token = self._cancel_token(approval.run_id)
        if token.is_set() or not self.store.can_dispatch(approval.thread_id, approval.run_id):
            return False
        if not claimed:
            approval = self.store.claim_approval(approval.id, approved)
            if approval is None:
                return False
        thread = self.store.get_thread(approval.thread_id)
        if thread is None:
            return False
        self.store.append_event(thread.id, "approval_decided",
                                {"approval_id": approval.id, "call_id": approval.call.id, "approved": approved}, approval.run_id)
        self._active_token = token
        if token.is_set() or not self.store.can_dispatch(thread.id, approval.run_id):
            return False
        self._thread_id, self._run_id, self._active_run = thread.id, approval.run_id, Run(id=approval.run_id, thread_id=thread.id)
        self._project_id = thread.project_id
        self._request_text = self.store.run_user_message(thread.id, approval.run_id) or thread.title
        if self.store.run_host(approval.run_id) or approval.call.name.startswith("workspace_"):
            self.bind_browser(thread, approval.run_id)
        config = {"configurable": {"thread_id": thread.id}}
        run = Run(id=approval.run_id, thread_id=thread.id)
        decision = {"type": "approve" if approved else "reject"}
        if not self.store.mark_execution_phase(thread.id, run.id, "running", renew=True):
            return False
        try:
            agent, _ = self._agent(thread, thread.project_id, token)
            response = {approval.interrupt_id: decision} if approval.interrupt_id else {"decisions": [decision]}
            self._stream_agent(agent, thread, run, Command(resume=response), config)
        except Exception as error:
            self._suspend_or_fail(thread, run, error)
            return True
        self._finish_if_done(thread, run)
        return True

