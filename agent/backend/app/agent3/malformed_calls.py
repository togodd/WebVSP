"""Reject incomplete provider JSON before tool dispatch."""
from __future__ import annotations

import json
from uuid import uuid4

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, ToolMessage

_STREAM_ARGUMENTS = "webvsp_stream_tool_arguments"
MALFORMED_TOOL_CALL = "MALFORMED_TOOL_CALL"


def complete_model_tool_calls(message: AIMessage) -> AIMessage:
    """Parse the complete wire arguments instead of LangChain's streaming preview."""
    extra = dict(message.additional_kwargs)
    raw_calls = extra.pop(_STREAM_ARGUMENTS, None)
    if raw_calls is None:
        return message
    valid, invalid = [], []
    for item in raw_calls:
        function = item.get("function") or {}
        name, call_id = function.get("name"), item.get("id")
        try:
            arguments = json.loads(function.get("arguments"))
        except (ValueError, TypeError, RecursionError):
            arguments = None
        if name and isinstance(arguments, dict):
            valid.append({"name": name, "id": call_id, "args": arguments, "type": "tool_call"})
        else:
            invalid.append({"name": name, "id": call_id, "args": None, "type": "invalid_tool_call"})
    return message.model_copy(update={
        "tool_calls": valid, "invalid_tool_calls": invalid, "additional_kwargs": extra,
    })


class MalformedToolCallsMiddleware(AgentMiddleware):
    def wrap_model_call(self, request, handler):
        response = handler(request)
        seen = {message.tool_call_id for message in request.messages if isinstance(message, ToolMessage)}
        for message in response.result:
            if not isinstance(message, AIMessage):
                continue
            for call in [*message.tool_calls, *message.invalid_tool_calls]:
                if not call.get("id") or call["id"] in seen:
                    call["id"] = f"call_{uuid4().hex}"
                seen.add(call["id"])
            if message.invalid_tool_calls:
                message.additional_kwargs.pop("tool_calls", None)
                for call in message.invalid_tool_calls:
                    call["args"] = "{}"  # A bounded placeholder paired with an error receipt.
        return response

    @hook_config(can_jump_to=["model"])
    def after_model(self, state, runtime):
        message = state["messages"][-1]
        if not isinstance(message, AIMessage) or not message.invalid_tool_calls:
            return None
        error = "Tool arguments must be a complete JSON object."
        data = {"code": MALFORMED_TOOL_CALL, "effect_state": "no_change"}
        replies = [
            ToolMessage(content=json.dumps({"ok": False, "summary": error, "data": data}),
                        name=call.get("name") or "unknown", tool_call_id=call["id"], status="error",
                        artifact={"ok": False, "data": data})
            for call in message.invalid_tool_calls
        ]
        return {"messages": replies, **({"jump_to": "model"} if not message.tool_calls else {})}
