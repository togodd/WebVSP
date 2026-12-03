"""Bound malformed model arguments without changing executable calls or old rows."""

from __future__ import annotations

import json
from collections import defaultdict
from hashlib import sha256

from langchain.agents.middleware import AgentMiddleware, ModelResponse, hook_config
from langchain_core.messages import AIMessage, RemoveMessage, ToolMessage
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph.message import REMOVE_ALL_MESSAGES

MALFORMED_TOOL_CALL = "MALFORMED_TOOL_CALL"
_MAX_INVALID_ARGUMENT_CHARS = 512
_REPAIR = "Resend valid JSON with only the required fields. Split a long operation into smaller batches."


def _omitted_chars(args: str | None) -> int:
    if not args:
        return 0
    # A previously sanitized call already records how many original characters
    # were omitted. Retain that count across checkpoints and summary requests.
    if len(args) <= _MAX_INVALID_ARGUMENT_CHARS and args.startswith('{"_truncated_chars":'):
        try:
            value = json.loads(args).get("_truncated_chars")
            if type(value) is int and value >= 0:
                return value
        except (ValueError, AttributeError):
            pass
    return len(args)


def bounded_invalid_calls(message: AIMessage, occupied_ids=()) -> AIMessage:
    if not message.invalid_tool_calls:
        return message

    occupied = set(occupied_ids) | {call["id"] for call in message.tool_calls if call.get("id")}
    bounded = []
    duplicates = defaultdict(list)
    for index, call in enumerate(message.invalid_tool_calls):
        original_id = call.get("id")
        name = call.get("name") or "unknown"
        call_id = original_id
        if not call_id or call_id in occupied:
            seed = f"{message.id}:{original_id}:{name}:{index}".encode()
            fingerprint = sha256(seed).hexdigest()[:20]
            call_id = f"malformed_{fingerprint}"
            while call_id in occupied:
                call_id += "_"
        occupied.add(call_id)
        args = json.dumps({"_truncated_chars": _omitted_chars(call.get("args"))}, separators=(",", ":"))
        replacement = {**call, "id": call_id, "args": args, "error": "Malformed or truncated tool arguments."}
        bounded.append(replacement)
        duplicates[original_id].append((call.get("args"), replacement))

    additional = message.additional_kwargs
    provider_calls = additional.get("tool_calls")
    if isinstance(provider_calls, list):
        copies = []
        matched = defaultdict(int)
        for item in provider_calls:
            if isinstance(item, dict) and isinstance(function := item.get("function"), dict):
                signature = (item.get("id"), function.get("arguments"))
                candidates = [replacement for raw, replacement in duplicates.get(signature[0], [])
                              if raw == signature[1]]
                if candidates:
                    offset = min(matched[signature], len(candidates) - 1)
                    replacement = candidates[offset]
                    matched[signature] += 1
                    item = {**item, "id": replacement["id"],
                            "function": {**function, "arguments": replacement["args"]}}
            copies.append(item)
        additional = {**additional, "tool_calls": copies}
    if bounded == message.invalid_tool_calls and additional == message.additional_kwargs:
        return message
    return message.model_copy(update={"invalid_tool_calls": bounded, "additional_kwargs": additional})


_STREAM_ARGUMENTS = "webvsp_stream_tool_arguments"


def complete_model_tool_calls(message: AIMessage) -> AIMessage:
    """Use complete wire JSON. LangChain repairs partial JSON for streaming UI use."""
    raw_calls = message.additional_kwargs.get(_STREAM_ARGUMENTS)
    if raw_calls is None:
        return bounded_invalid_calls(message)
    extra = {key: value for key, value in message.additional_kwargs.items() if key != _STREAM_ARGUMENTS}
    valid, invalid = [], []
    for item in raw_calls:
        function = item.get("function") or {}
        name = function.get("name") or ""
        call_id = item.get("id")
        args = function.get("arguments")
        try:
            parsed = json.loads(args) if args else {}
        except (ValueError, TypeError, RecursionError):
            parsed = None
        if name and isinstance(parsed, dict):
            valid.append({"name": name, "id": call_id, "args": parsed, "type": "tool_call"})
        else:
            invalid.append({"name": name, "id": call_id, "args": args, "type": "invalid_tool_call"})
    completed = message.model_copy(update={
        "tool_calls": valid, "invalid_tool_calls": invalid, "additional_kwargs": extra,
    })
    return bounded_invalid_calls(completed)


def _diagnostic(call):
    tool = call.get("name") or "unknown"
    data = {"ok": False, "tool": tool, "code": MALFORMED_TOOL_CALL,
            "_truncated_chars": _omitted_chars(call.get("args")), "next_action": _REPAIR}
    return ToolMessage(content=json.dumps(data, separators=(",", ":")), name=tool,
                       tool_call_id=call["id"], status="error",
                       artifact={"ok": False, "tool": tool, "data": data})


def bounded_tool_history(messages):
    """Pair each malformed call with one JSON receipt, including legacy histories."""
    history = []
    index = 0
    while index < len(messages):
        message = messages[index]
        index += 1
        if not isinstance(message, AIMessage) or not message.invalid_tool_calls:
            history.append(message)
            continue
        message = bounded_invalid_calls(message)
        history.append(message)
        diagnostics = {call["id"]: _diagnostic(call) for call in message.invalid_tool_calls}
        seen = set()
        while index < len(messages) and isinstance(reply := messages[index], ToolMessage):
            index += 1
            if repair := diagnostics.get(reply.tool_call_id):
                if reply.tool_call_id in seen:
                    continue
                seen.add(reply.tool_call_id)
                if reply.content != repair.content or reply.artifact != repair.artifact:
                    reply = repair.model_copy(update={"id": reply.id})
            history.append(reply)
        history.extend(reply for call_id, reply in diagnostics.items() if call_id not in seen)
    return history


class MalformedToolCallsMiddleware(AgentMiddleware):
    def before_model(self, state, runtime):
        original = state["messages"]
        bounded = bounded_tool_history(original)
        if bounded != original:
            return {"messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), *bounded]}
        return None

    def wrap_model_call(self, request, handler):
        messages = bounded_tool_history(request.messages)
        if messages != request.messages:
            request = request.override(messages=messages)
        response = handler(request)
        prior_ids = {message.tool_call_id for message in messages if isinstance(message, ToolMessage)}
        bounded = bounded_tool_history([
            bounded_invalid_calls(message, prior_ids) if isinstance(message, AIMessage) else message
            for message in response.result
        ])
        if bounded != response.result:
            return ModelResponse(result=bounded, structured_response=response.structured_response)
        return response

    @hook_config(can_jump_to=["model"])
    def after_model(self, state, runtime):
        latest = next((item for item in reversed(state["messages"]) if isinstance(item, AIMessage)), None)
        if latest and latest.invalid_tool_calls and not latest.tool_calls:
            # A rejected-only batch has no ToolNode edge. Retry through the
            # normal model budget, progress guard and provider admission path.
            return {"jump_to": "model"}
        return None


def _bounded_checkpoint(value):
    if isinstance(value, AIMessage):
        return bounded_invalid_calls(value)
    if isinstance(value, dict):
        return {key: _bounded_checkpoint(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_bounded_checkpoint(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_bounded_checkpoint(item) for item in value)
    return value


class BoundedCheckpointSerializer(JsonPlusSerializer):
    """Bound graph state and pending writes on read/write, keeping old rows intact."""

    def dumps_typed(self, obj):
        return super().dumps_typed(_bounded_checkpoint(obj))

    def loads_typed(self, data):
        return _bounded_checkpoint(super().loads_typed(data))
