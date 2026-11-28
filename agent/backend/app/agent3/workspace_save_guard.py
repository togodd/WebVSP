"""Fail closed after an explicit workspace save whose durable outcome is unknown."""
from __future__ import annotations

import re
from typing import Any

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage

from app.agent3.models import ToolResult

SAVE_TOOL = "workspace_save_candidate"
SAVE_GUARD_REASON = "workspace_save_unconfirmed"


def _display_path(path: str) -> str:
    # It is a user-chosen path, not Markdown or an instruction to the renderer.
    text = " ".join(path.splitlines())
    return re.sub(r"([\\`*_{}\[\]()<>#+.!|~])", r"\\\1", text)


class WorkspaceSaveGuard(AgentMiddleware):
    def __init__(self, request_text: str, previous_events=()):
        super().__init__()
        self.english = not any("\u3400" <= ch <= "\u9fff" for ch in request_text)
        self.receipt: dict[str, Any] | None = None
        for event in previous_events:
            payload = event.payload
            if event.type == "tool_result" and payload.get("tool") == SAVE_TOOL and payload.get("ok") is False:
                self.observe(payload.get("data"))
        self.stopped = False

    def observe(self, data: Any) -> None:
        if (self.receipt is None and isinstance(data, dict) and data.get("durability_status") == "unknown"
                and data.get("effect_state") == "unknown" and isinstance(data.get("path"), str) and data["path"]):
            self.receipt = {key: data.get(key) for key in ("path", "code", "expected_sha256")}

    def blocked_result(self, call_id: str) -> ToolResult | None:
        if self.receipt is None:
            return None
        message = ("A previous save in this turn could not be verified. No new write was attempted."
                   if self.english else "本轮已有一次保存未能核验；这次工具未执行，不会自动再次写入。")
        return ToolResult(call_id=call_id, ok=False, error=message, data={
            "code": "WORKSPACE_SAVE_UNCONFIRMED", "effect_state": "no_change",
            "blocked_by_path": self.receipt["path"], "next_action": "reload_workspace",
        })

    @staticmethod
    def cancel_interrupt(value: Any) -> dict[str, str]:
        message = "The run is stopping because a candidate save could not be verified."
        # LangChain ask_user accepts only respond and parses the same answer shape as
        # _resolve_pending_on_resume. No user/UI answer is recorded for this stop.
        if isinstance(value, dict) and value.get("name") == "ask_user":
            import json

            return {"type": "respond", "message": json.dumps({"selected": [], "custom": message})}
        return {"type": "reject", "message": message}

    @hook_config(can_jump_to=["end"])
    def before_model(self, state, runtime):
        if self.receipt is None:
            return None
        self.stopped = True
        path = self.receipt["path"]
        label = _display_path(path)
        message = (f"Persistence for **{label}** could not be confirmed. The file may already be saved; "
                   "I won't write again in this turn. Reopen the workspace and check that file before retrying."
                   if self.english else f"**{label}** 的持久化尚未确认。文件可能已经保存，本轮不会再自动写入。"
                   "请重新打开工作区核对该文件，再决定是否重试。")
        return {"jump_to": "end", "messages": [AIMessage(content=message, response_metadata={
            "webvsp_runtime_notice": {"reason": SAVE_GUARD_REASON, "path": path,
                                      "receipt_code": self.receipt["code"]},
        })]}
