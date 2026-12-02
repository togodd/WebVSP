"""Helpers for tests that run queued turns to completion."""
from __future__ import annotations

import time


TERMINAL = ("assistant_message", "error", "approval_requested", "run_state")


def wait_for_events(client, thread_id: str, kind: str | None = None,
                    timeout: float = 10.0, settle: float = 0.3, after: int = 0) -> list[dict]:
    """Wait until the run produced a terminal event.

    The thread is idle before the worker starts, so status alone is not a signal; wait
    for an assistant message, an error, or an approval request.
    """
    deadline = time.time() + timeout
    last: list[dict] = []
    while time.time() < deadline:
        payload = client.get(f"/api/agent3/threads/{thread_id}").json()
        last = payload["events"]
        types = [event["type"] for event in last if event["seq"] > after]
        if kind and kind in types:
            return last
        if "assistant_message" in types or "error" in types or "approval_requested" in types:
            time.sleep(settle)
            return client.get(f"/api/agent3/threads/{thread_id}").json()["events"]
        time.sleep(0.05)
    return last


def run_turn(client, thread_id: str, text: str, timeout: float = 10.0) -> list[dict]:
    """Run one turn and return only the events it produced."""
    before = client.get(f"/api/agent3/threads/{thread_id}").json()["thread"]["last_seq"]
    response = client.post(f"/api/agent3/threads/{thread_id}/turns", json={"text": text})
    assert response.status_code == 202, response.text
    events = wait_for_events(client, thread_id, timeout=timeout, after=before)
    return [event for event in events if event["seq"] > before]


def model_call(name, args, available):
    """Translate scripted legacy actions only when the bound surface is consolidated."""
    from app.agent3.model_tools import ACTIONS
    from app.agent3.tools import exposed_name
    if name in available:
        return {"name":name,"args":args}
    for facade, actions in ACTIONS.items():
        for action,target in actions.items():
            if facade in available and name in {target,exposed_name(target)}:
                return {"name":facade,"args":{"action":action,**args}}
    return {"name":name,"args":args}


def platform_calls(calls):
    """Emit the public typed vocabulary from scripted service-level test intents."""
    from app.agent3.model_tools import ACTIONS, DIRECT
    available = set(ACTIONS) | set(DIRECT)
    return [{**call, **model_call(call['name'], call.get('args') or {}, available)} for call in calls]


def tool_then_answer_model(tool_name: str, args: dict | None = None,
                            answer: str = "done"):
    """A deterministic chat model: one tool call, then a final answer."""
    from typing import Any

    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage, ToolMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    class _Model(BaseChatModel):
        available: set[str] = set()

        @property
        def _llm_type(self) -> str:
            return "tool-then-answer"

        def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
            self.available={tool['function']['name'] if isinstance(tool,dict) else tool.name for tool in tools}
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
            if messages and isinstance(messages[-1].content, str) and messages[-1].content.startswith("<runtime_data>\n"):
                messages = messages[:-1]
            # Only the message right after a tool result means "the tool just ran";
            # an older ToolMessage from a previous turn must not end this turn.
            saw_tool = bool(messages) and isinstance(messages[-1], ToolMessage)
            if saw_tool:
                reply = AIMessage(content=answer)
            else:
                reply = AIMessage(content="", tool_calls=platform_calls([{
                    **model_call(tool_name,args or {},self.available), "id": "call_test_1",
                }]))
            return ChatResult(generations=[ChatGeneration(message=reply)])

    return _Model()


def answer_model(answer: str = "ok"):
    """A deterministic model that answers without calling a tool."""
    from typing import Any

    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    class _Model(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "answer-only"

        def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=answer))])

    return _Model()
