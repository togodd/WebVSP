"""Project graph streaming updates to durable and ephemeral thread events."""
from __future__ import annotations

import json
import time
from typing import Any

from langchain_core.messages import AIMessageChunk
from langgraph.types import Command

from app.agent3.model_factory import _draft_parts
from app.agent3.model_tools import resolve_call
from app.agent3.models import ToolCall
from app.agent3.observability import traced_turn
from app.agent3.task_middleware import TaskBudgetExceeded, WaitingForBrowser


class EventProjector:
    @traced_turn
    def _stream_agent(self, agent: Any, thread: Any, run: Any, inputs: Any, config: dict) -> None:
        # A context edit may publish retained AI messages from the checkpoint.
        # Their prose belongs to the earlier turn.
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
            return interrupts

        try:
            interrupts = consume(inputs)
            guard = getattr(self, "_workspace_save_guard", None)
            if interrupts and guard is not None and guard.receipt is not None:
                snapshot = agent.get_state(config)
                pending_interrupts = [item for task in snapshot.tasks for item in task.interrupts]
                decisions = {item.id: guard.cancel_interrupt(item.value) for item in pending_interrupts}
                if decisions:
                    # Resolve native siblings without dispatching or exposing stale approval cards.
                    interrupts = consume(Command(resume=decisions))
            for interrupt in interrupts:
                self._record_chunk(thread, run, interrupt)
            # Publish questions after the sibling tool results so their version fences stay valid.
            pending = getattr(self, "_pending_question_specs", [])
            self._pending_question_specs = []
            for interrupt_id, args in pending:
                self.record_question(thread, run, interrupt_id, args)
        except (TaskBudgetExceeded, WaitingForBrowser):
            self._save_checkpoint(agent, thread, run, config)
            raise
        self._save_checkpoint(agent, thread, run, config)

    def _save_checkpoint(self, agent, thread, run, config):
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

    def _publish_tool_event(self, thread: Any, run: Any, kind: str, payload: dict) -> bool:
        """Context editing can emit the full retained history as an update.

        Public events describe one native call/result, even across checkpoint
        resume or a new runtime instance. Execution idempotency is separate.
        """
        if getattr(self, '_publication_thread', None) != thread.id:
            self._publication_thread = thread.id
            if hasattr(self.store, "published_tool_call_keys"):
                self._published_tool_events = self.store.published_tool_call_keys(thread.id)
            else:
                self._published_tool_events = {
                    (event.type, event.payload['call_id']) for event in self.store.list_events(thread.id)
                    if event.type in {'tool_call', 'tool_result'} and event.payload.get('call_id')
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
                        if isinstance(notice, dict) and node == "WorkspaceSaveGuard.before_model":
                            payload.update(source="runtime", **notice)
                        self.store.append_event(thread.id, "assistant_message", payload, run.id)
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
                        had_browser = bool(
                            getattr(self, "_started_with_browser", False)
                            or getattr(self, "_browser_session", None)
                        )
                        if had_browser and code in {"HOST_OFFLINE", "ISOLATED_INTERRUPTED"}:
                            if code == "ISOLATED_INTERRUPTED":
                                self._interrupted_run = run.id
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
