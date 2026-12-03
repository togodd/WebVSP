"""Recover provider-emitted tool calls that arrive as DSML text, not tool_calls."""
from __future__ import annotations

import json
import re
from typing import Any
from uuid import uuid4

from langchain.agents.middleware import AgentMiddleware, ModelResponse
from langchain_core.messages import AIMessage


_INVOKE = re.compile(
    r'<[\uff5c|]DSML[\uff5c|]\s*invoke\s+name="([^"]+)">(.*?)</[\uff5c|]DSML[\uff5c|]\s*invoke>',
    re.DOTALL,
)
_PARAMETER = re.compile(
    r'<[\uff5c|]DSML[\uff5c|]\s*parameter\s+name="([^"]+)"\s+string="(true|false)">'
    r'(.*?)</[\uff5c|]DSML[\uff5c|]\s*parameter>',
    re.DOTALL,
)
_CALLS = re.compile(
    r'<[\uff5c|]DSML[\uff5c|]\s*(calls|tool_calls|function_calls)>.*?</[\uff5c|]DSML[\uff5c|]\s*\1>',
    re.DOTALL,
)


def parse_dsml_tool_calls(content: str, allowed_names: set[str] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Return visible prose and tool calls from the provider's textual fallback.

    ``allowed_names`` is the current model request's tool surface, not the
    registry's full surface. Stale markup therefore cannot invoke a tool that
    approval or budget middleware intentionally withheld.
    """
    calls: list[dict[str, Any]] = []
    for match in _INVOKE.finditer(content):
        name, body = match.group(1), match.group(2)
        if allowed_names is not None and name not in allowed_names:
            continue
        args: dict[str, Any] = {}
        valid = True
        cursor = 0
        for parameter in _PARAMETER.finditer(body):
            key, is_string, raw = parameter.groups()
            if body[cursor:parameter.start()].strip() or key in args:
                valid = False
                break
            cursor = parameter.end()
            value: Any = raw
            if is_string == "false" or raw.lstrip().startswith(("{", "[")):
                try:
                    value = json.loads(raw)
                except json.JSONDecodeError:
                    valid = False
                    break
            args[key] = value
        if valid and not body[cursor:].strip():
            calls.append({
                "name": name,
                "args": args,
                "id": f"call_{uuid4().hex[:24]}",
                "type": "tool_call",
            })
    if not calls:
        return content, []
    return _CALLS.sub("", content).strip(), calls


class TextToolCallMiddleware(AgentMiddleware):
    """Normalize DSML text calls before LangGraph decides the turn is complete."""

    def wrap_model_call(self, request, handler):
        response = handler(request)
        allowed = {
            tool.get("function", {}).get("name") if isinstance(tool, dict) else getattr(tool, "name", None)
            for tool in request.tools or []
        }
        allowed.discard(None)
        result = []
        for message in response.result:
            if not isinstance(message, AIMessage) or getattr(message, "tool_calls", None):
                result.append(message)
                continue
            content = message.content
            if not isinstance(content, str) or "DSML" not in content:
                result.append(message)
                continue
            prose, calls = parse_dsml_tool_calls(content, allowed)
            if not calls:
                result.append(message)
                continue
            result.append(message.model_copy(update={
                "content": prose,
                "tool_calls": calls,
                "additional_kwargs": {
                    **(message.additional_kwargs or {}),
                    "webvsp_recovered_text_tool_calls": len(calls),
                },
            }))
        return ModelResponse(result=result, structured_response=response.structured_response)
