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
import threading
from typing import Any

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware, SummarizationMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.tools import StructuredTool
from langchain.agents.middleware import ToolRetryMiddleware, ToolErrorMiddleware, ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent3.models import Run, ToolCall
from app.agent3.runtime import Runtime


AGENT_PROMPT = """You are the WebVSP engineering agent working on the open project.

- Read before you claim: use model.read_params / model.inspect for model values.
- kb.search is documentation only; cite the returned source and page.
- Use verifier.run before saying a result is verified; report.build packages what
  exists and never fills gaps.
- Tools that change something ask the user first; never claim a write happened unless
  a tool result says so.
- If the request is ambiguous, ask one short question instead of guessing.
"""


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
        response = self._inner.handle_request(request)
        response.stream = _CancelStream(response.stream, self._token)
        return response


def _to_langchain_model(state: Any, token: Any = None) -> BaseChatModel:
    """The provider as a real LangChain chat model, so tool schemas reach the model.

    The OpenCode Go endpoint is OpenAI-compatible and supports function calling, so
    `ChatOpenAI` can bind our tools natively. The hand-written JSON-action protocol is
    not used here; the engine relies on LangChain's tool calling.
    """
    import os

    from langchain_openai import ChatOpenAI

    override = getattr(state, "a3llm_override", None)
    if override is not None:
        return override
    config = state.llm.config
    os.environ.setdefault("OPENAI_API_KEY", config.api_key)
    # trust_env=False and an explicit proxy: a bracketed IPv6 in no_proxy makes httpx fail.
    from app.models.client import _proxy_for

    # A stopped run must not hang forever: the request deadline bounds it even when
    # closing the client cannot interrupt the stream immediately.
    proxy = _proxy_for(httpx.URL(f"{config.base_url}/chat/completions").host)
    inner = httpx.HTTPTransport(proxy=proxy) if proxy else httpx.HTTPTransport()
    http_client = httpx.Client(
        timeout=httpx.Timeout(30.0, connect=10.0),
        transport=_CancelTransport(inner, token),
        trust_env=False,
    )
    _register_client(state, http_client)
    return ChatOpenAI(
        model=config.model,
        base_url=config.base_url,
        api_key=config.api_key,
        http_client=http_client,
        timeout=30.0,
        max_retries=0,
        default_headers={"x-opencode-session": config.session, "user-agent": "webvsp-agent/0.1"},
        temperature=0.1,
    )


def _register_client(state: Any, client: Any) -> None:
    """Remember the HTTP client of the active run so /stop can close it mid-stream."""
    clients = getattr(state, "a3clients", None)
    if clients is None:
        clients = {}
        state.a3clients = clients
    run_id = getattr(state, "a3current_run", None)
    if run_id:
        clients[run_id] = client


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


def _args_model(spec: Any) -> Any:
    """Build a pydantic model from the tool's JSON schema so the model sees real args."""
    from typing import Any as AnyType

    from pydantic import Field, create_model

    schema = spec.parameters or {}
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    mapping = {"string": str, "number": float, "integer": int, "boolean": bool,
               "object": dict, "array": list}
    fields: dict[str, tuple[Any, Any]] = {}
    for name, rule in properties.items():
        python_type = mapping.get((rule or {}).get("type", "string"), AnyType)
        default = ... if name in required else None
        fields[name] = (python_type, Field(default, description=(rule or {}).get("description", "")))
    if not fields:
        return None
    return create_model(f"{spec.name.replace('.', '_')}_args", **fields)


def _tool_from_spec(spec: Any, registry: Any, thread_id: str, events: list) -> StructuredTool:
    """Expose one registry tool to LangChain; the registry still enforces effects."""

    def run(**kwargs: Any) -> tuple[str, dict[str, Any]]:
        call = ToolCall(name=spec.name, arguments=kwargs)
        events.append({"kind": "call", "tool": spec.name, "args": kwargs})
        result = registry.execute(call, thread_id)
        events.append({"kind": "result", "tool": spec.name, "result": result})
        if not result.ok:
            raise RuntimeError(result.error or "tool failed")
        content = json.dumps({"summary": result.summary, "warnings": result.error},
                             ensure_ascii=False)[:4000]
        artifact = {"tool": spec.name, "call_id": call.id, "data": result.data,
                    "duration_ms": result.duration_ms, "evidence_id": result.evidence_id}
        return content, artifact

    return StructuredTool.from_function(
        func=run,
        name=spec.name,
        description=spec.description,
        args_schema=_args_model(spec),
        response_format="content_and_artifact",
    )


class LangChainRuntime(Runtime):
    """Only Agent 3 engine: LangChain create_agent + shared context/cancellation."""

    def _agent(self, thread: Any, project_id: str, token: Any = None) -> tuple[Any, Any]:
        # One persistent checkpointer for the process: conversation state survives a
        # restart, so the model keeps the thread's history instead of starting blank.
        saver = getattr(self.state, "a3checkpointer", None)
        if saver is None:
            saver = InMemorySaver()
            self.state.a3checkpointer = saver
        from app.agent3.tools_impl import build_registry

        self.registry = build_registry(self, project_id)
        specs = self.registry.specs()
        events: list[dict[str, Any]] = []
        tools = [_tool_from_spec(spec, self.registry, thread.id, events) for spec in specs]
        # A tool the user already allowed for this thread (or project) is not gated again.
        granted = self.store.granted_tools(project_id, thread.id)
        gated = {spec.name: True for spec in specs
                 if self.registry.needs_approval(spec) and spec.name not in granted}
        model = _to_langchain_model(self.state, token)
        middleware: list[Any] = []
        if gated:
            middleware.append(HumanInTheLoopMiddleware(interrupt_on=gated))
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

        middleware.append(ToolRetryMiddleware(max_retries=2,
                                               tools=["analysis.status", "kb.search"],
                                               retry_on=retryable))
        middleware.append(ModelCallLimitMiddleware(run_limit=24, exit_behavior="end"))
        middleware.append(ToolCallLimitMiddleware(run_limit=40, exit_behavior="continue"))
        # Compaction is LangChain's own middleware: it summarizes older messages when
        # the thread nears the token budget and keeps the recent tail intact.
        import os

        trigger_tokens = int(os.environ.get("WEBVSP_CONTEXT_TOKENS", "60000"))
        keep_messages = int(os.environ.get("WEBVSP_CONTEXT_KEEP", "12"))
        middleware.append(SummarizationMiddleware(
            model=model,
            trigger=("tokens", trigger_tokens),
            keep=("messages", keep_messages),
        ))
        agent = create_agent(
            model,
            tools=tools,
            system_prompt=AGENT_PROMPT,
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
        text = ""
        for event in reversed(self.store.list_events(thread_id)):
            if event.type == "user_message":
                text = str(event.payload.get("text", ""))
                break
        self.run_turn(thread, run, text, replay=True)

    def run_turn(self, thread: Any, run: Any, text: str, replay: bool = False) -> None:

        token = self._cancel_token(run.id)
        self._active_token = token
        if token.is_set():
            # Stopped before this run started: never spend a model call.
            self._finish_cancelled(thread, run)
            return
        self.store.append_event(thread.id, "run_state", {"engine": "langchain"}, run.id)
        self.state.a3current_run = run.id
        if not replay:
            self.store.append_event(thread.id, "user_message", {"text": text}, run.id)
        self.store.set_thread_status(thread.id, "running")
        self._project_id = thread.project_id
        agent, _ = self._agent(thread, thread.project_id, token)
        config = {"configurable": {"thread_id": thread.id}}
        try:
            for chunk in agent.stream({"messages": [HumanMessage(content=text)]},
                                      config=config, stream_mode="updates"):
                self._record_chunk(thread, run, chunk)
        except Exception as error:  # noqa: BLE001 - a failed run is an event
            token = self._cancel_token(run.id)
            if token.is_set():
                self._finish_cancelled(thread, run)
                return
            self.store.append_event(thread.id, "error", {"message": str(error)[:800]}, run.id)
            self.store.finish_run(run.id, "failed", str(error)[:800])
            self.store.set_thread_status(thread.id, "failed")
            return
        self._finish_if_done(thread, run)

    def _record_chunk(self, thread: Any, run: Any, chunk: dict[str, Any]) -> None:
        """Translate LangChain updates into our events."""
        for node, update in (chunk or {}).items():
            if node == "__interrupt__":
                batch = update if isinstance(update, (list, tuple)) else [update]
                for interrupt in batch:
                    value = getattr(interrupt, "value", interrupt)
                    approval_id, tool, args = self._approval_from_interrupt(thread, run, value)
                    self.store.append_event(thread.id, "approval_requested", {
                        "approval_id": approval_id, "tool": tool, "args": args,
                        "framework": "langchain",
                    }, run.id)
                    self.store.set_thread_status(thread.id, "waiting_approval")
                continue
            messages = (update or {}).get("messages") if isinstance(update, dict) else None
            for message in messages or []:
                kind = getattr(message, "type", "")
                if kind == "ai":
                    for call in getattr(message, "tool_calls", []) or []:
                        self.store.append_event(thread.id, "tool_call", {
                            "tool": call.get("name"), "args": call.get("args"),
                            "reason": "model", "call_id": call.get("id"),
                        }, run.id)
                    if message.content:
                        self.store.append_event(thread.id, "assistant_message",
                                                {"content": str(message.content)}, run.id)
                elif kind == "tool":
                    self.store.append_event(thread.id, "tool_result", {
                        "tool": getattr(message, "name", ""), "ok": True,
                        "summary": str(message.content)[:300], "data": None,
                    }, run.id)

    def _approval_from_interrupt(self, thread: Any, run: Any, value: Any) -> tuple[str, str, dict]:
        """Turn a HITL interrupt into our approval row so the UI can decide it."""
        from app.agent3.tools import approval_for

        tool, args = "tool", {}
        requests = value.get("action_requests") if isinstance(value, dict) else None
        if requests:
            first = requests[0] or {}
            tool = str(first.get("name") or first.get("action") or "tool")
            args = first.get("args") or {}
        approval = approval_for(run.id, thread.id, ToolCall(name=tool, arguments=args),
                                f"{tool} 需要确认（LangChain 中断）",
                                project_id=thread.project_id)
        self.store.save_approval(approval)
        return approval.id, tool, args

    def _finish_if_done(self, thread: Any, run: Any) -> None:
        if self.store.get_thread(thread.id).status == "waiting_approval":
            return
        self.store.finish_run(run.id, "done")
        self.store.set_thread_status(thread.id, "idle")

    def resume(self, approval: Any, approved: bool) -> bool:
        claimed = self.store.claim_approval(approval.id, approved)
        if claimed is None:
            return False
        thread = self.store.get_thread(approval.thread_id)
        if thread is None:
            return False
        self.store.append_event(thread.id, "approval_decided",
                                {"approval_id": approval.id, "approved": approved}, approval.run_id)
        agent, _ = self._agent(thread, thread.project_id, self._cancel_token(approval.run_id))
        config = {"configurable": {"thread_id": thread.id}}
        decision = {"type": "approve"} if approved else {"type": "reject"}
        try:
            for chunk in agent.stream(Command(resume={"decisions": [decision]}),
                                      config=config, stream_mode="updates"):
                self._record_chunk(thread, Run(id=approval.run_id, thread_id=thread.id), chunk)
        except Exception as error:  # noqa: BLE001
            self.store.append_event(thread.id, "error", {"message": str(error)[:500]}, approval.run_id)
            return True
        self.store.finish_run(approval.run_id, "done")
        self.store.set_thread_status(thread.id, "idle")
        return True

