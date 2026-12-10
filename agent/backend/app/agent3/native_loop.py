"""Event-sourced, zero-LangChain native Python Agent Loop for WebVSP (v5).

Replaces LangChain's `create_agent`, LangGraph's 937 MB `checkpoints.db`,
8 middleware wrappers, and dual-layer tool facades with a clean single-threaded
loop persisted directly in `agent.db` (`a3_messages` + `a3_events` + `a3_approvals`
+ `a3_task_questions`).
"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Any

from app.agent3.context_assembler import assemble_messages, maybe_compact_history
from app.agent3.engine_executor import EngineExecutor, build_engine_executor
from app.agent3.governance import (
    check_pinned_parms_drift,
    consecutive_error_hint,
    evaluate_policy,
    format_pinned_conflicts_reason,
)
from app.agent3.models import Run, ToolCall, ToolResult
from app.agent3.provider_client import cancel_run, stream_chat_completion
from app.agent3.run_audit import active_tool_call
from app.agent3.runtime import Runtime
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs
from app.agent3.tools import approval_for
from app.agent3.toolset_v5 import build_v5_registry, openai_tool_schemas
from app.compute.host import Cancelled
from app.config import agent_max_steps

_MAX_TOOL_RESULT_CHARS = 16_000
_PRIORITY_DATA_KEYS = (
    "candidate_ref",
    "snapshot_ref",
    "base_ref",
    "script_ref",
    "snapshot_sha256",
    "artifact_ref",
    "artifact_id",
    "view_image",
    "model_identity",
    "code",
    "error",
    "next_action",
    "path",
    "durability_status",
    "runtime",
    "ledger_updated",
    "ledger_version",
)


def _compact_tool_payload(result: ToolResult, *, reflection_hint: str | None = None) -> str:
    """Serialize a ToolResult to guaranteed-valid JSON within `_MAX_TOOL_RESULT_CHARS`."""
    payload: dict[str, Any] = {"ok": result.ok, "summary": result.summary}
    if result.error:
        payload["error"] = result.error
    if result.data is not None:
        payload["data"] = result.data
    if reflection_hint:
        payload["reflection_hint"] = reflection_hint

    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= _MAX_TOOL_RESULT_CHARS:
        return text

    # Build a trimmed, strictly valid JSON object prioritizing render & reference metadata.
    slim: dict[str, Any] = {"ok": result.ok, "summary": result.summary[:600]}
    if result.error:
        slim["error"] = result.error[:1200]
    if reflection_hint:
        slim["reflection_hint"] = reflection_hint[:400]

    if isinstance(result.data, dict):
        slim_data: dict[str, Any] = {}
        remaining = _MAX_TOOL_RESULT_CHARS - len(json.dumps(slim, ensure_ascii=False, default=str)) - 512
        ordered_keys = [k for k in _PRIORITY_DATA_KEYS if k in result.data] + [
            k for k in result.data if k not in _PRIORITY_DATA_KEYS
        ]
        for key in ordered_keys:
            if remaining <= 128:
                break
            val = result.data[key]
            encoded = json.dumps({key: val}, ensure_ascii=False, default=str)
            if len(encoded) <= min(remaining, 3600):
                slim_data[key] = val
                remaining -= len(encoded)
            elif isinstance(val, str):
                cap = max(80, min(remaining - 64, 1200))
                piece = val[:cap] + "…[truncated]"
                slim_data[key] = piece
                remaining -= len(json.dumps({key: piece}, ensure_ascii=False))
            elif isinstance(val, list):
                tag = f"[{len(val)} items truncated]"
                slim_data[key] = tag
                remaining -= len(json.dumps({key: tag}, ensure_ascii=False))
            elif isinstance(val, dict):
                tag = f"{{dict with {len(val)} keys truncated}}"
                slim_data[key] = tag
                remaining -= len(json.dumps({key: tag}, ensure_ascii=False))
            else:
                slim_data[key] = val
                remaining -= len(encoded)
        slim["data"] = slim_data

    out = json.dumps(slim, ensure_ascii=False, default=str)
    if len(out) <= _MAX_TOOL_RESULT_CHARS:
        return out
    # Last-resort guaranteed-valid minimal envelope
    return json.dumps(
        {
            "ok": result.ok,
            "summary": result.summary[:400],
            **({"error": result.error[:800]} if result.error else {}),
            **({"reflection_hint": reflection_hint[:300]} if reflection_hint else {}),
        },
        ensure_ascii=False,
    )


def _extract_artifact_ref(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("candidate_ref", "artifact_ref", "artifact_id", "base_ref", "snapshot_ref"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    view_img = data.get("view_image")
    if isinstance(view_img, dict) and isinstance(view_img.get("artifact_ref"), str):
        return view_img["artifact_ref"]
    return None


class _DeltaBuffer:
    """Coalesce streaming assistant & reasoning deltas cleanly (40ms / 32-char threshold)."""

    def __init__(self, store: Any, thread_id: str, run_id: str, token: Any):
        self._store = store
        self._thread_id = thread_id
        self._run_id = run_id
        self._token = token
        self._pending = {"assistant_delta": "", "reasoning_delta": ""}
        self._last_flush = time.monotonic() - 0.04
        self._floor_seq: int | None = None

    def flush(self) -> None:
        if not any(self._pending.values()):
            return
        for ev_type, piece in self._pending.items():
            if piece:
                self._store.event_bus.publish_ephemeral(
                    self._thread_id,
                    ev_type,
                    {"thread_id": self._thread_id, "run_id": self._run_id, "text": piece, "_after": self._floor_seq},
                )
                self._pending[ev_type] = ""
        self._last_flush = time.monotonic()

    def on_delta(self, text_piece: str, reason_piece: str) -> None:
        if self._token.is_set() or not self._store.can_dispatch(self._thread_id, self._run_id):
            raise Cancelled("run cancelled mid-stream")
        if self._floor_seq is None:
            th_cur = self._store.get_thread(self._thread_id)
            self._floor_seq = th_cur.last_seq if th_cur else 0
        if text_piece:
            self._pending["assistant_delta"] += text_piece
        if reason_piece:
            self._pending["reasoning_delta"] += reason_piece
        if time.monotonic() - self._last_flush >= 0.04 or sum(map(len, self._pending.values())) >= 32:
            self.flush()


class NativeRuntime(Runtime):
    """Zero-LangChain event-sourced agent runtime with full browser/native execution parity."""

    def __init__(self, state: Any, store: Any):
        super().__init__(state, store)
        self._executor = build_engine_executor(self)
        self._browser_executor = self._executor.browser

    @property
    def executor(self) -> EngineExecutor:
        return self._executor

    def bind_browser(self, thread: Any, run_id: str) -> None:
        self._browser_binding = True
        self._browser_session = self.store.run_host(run_id)
        self._browser_project = thread.project_id
        self._browser_run = run_id
        hosts = getattr(self.state, "hosts", None)
        self._started_with_browser = bool(
            self._browser_session
            and hosts is not None
            and hosts.session(self._browser_session) is not None
        )

    def has_live_browser(self) -> bool:
        return bool(getattr(self, "_browser_session", None)) or bool(getattr(self, "_started_with_browser", False))

    def has_isolated_engine(self) -> bool:
        if self.has_live_browser():
            return True
        return bool(self._executor.native is not None and self._executor.mode in {"native", "auto"})

    def browser_call(self, api: str, args: dict[str, Any]):
        return self._browser_executor.request(api, args)

    # ------------------------------------------------------------ run lifecycle

    @contextmanager
    def _run_lifetime(self, run_id: str):
        try:
            yield
        finally:
            cancel_run(self.state, run_id)
            run = self.store.get_run(run_id)
            if run is None or run.status in {"done", "failed", "cancelled"}:
                self._release_cancel_token(run_id)

    def _turn_context(self, thread_id: str, run_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None, list[str]]:
        """Read exact turn metadata for `run_id` without any tail-window limit or stale attachment bleed."""
        payload = self.store.run_user_payload(thread_id, run_id) or {}
        ui_ctx = payload.get("ui_context") if isinstance(payload.get("ui_context"), dict) else None
        if ui_ctx is None:
            pinned = self.store.latest_thread_pinned_parms(thread_id)
            if pinned:
                ui_ctx = {"pinned_parms": pinned}
        browser_ctx = payload.get("browser_context") if isinstance(payload.get("browser_context"), dict) else None
        effort = payload.get("reasoning_effort") if isinstance(payload.get("reasoning_effort"), str) else None
        # Only use attachment_ids explicitly present on THIS run's own user_message (never copied on /resume).
        att_ids = [str(a) for a in (payload.get("attachment_ids") or []) if isinstance(a, str)]
        return ui_ctx, browser_ctx, effort, att_ids

    def _stash_pending_pinned_result(self, thread_id: str, project_id: str, tc_id: str, result: ToolResult) -> None:
        task = self.tasks.ensure_task(thread_id, project_id, getattr(self, "_request_text", "design"))
        self.tasks.save_receipt(
            task["id"],
            f"pinned_pending:{tc_id}",
            {
                "call_id": result.call_id,
                "ok": result.ok,
                "summary": result.summary,
                "data": result.data,
                "error": result.error,
                "duration_ms": result.duration_ms,
            },
        )

    def _pop_pending_pinned_result(self, thread_id: str, tc_id: str) -> ToolResult | None:
        task = self.tasks.current(thread_id)
        if not task:
            return None
        saved = self.tasks.get_receipt(task["id"], f"pinned_pending:{tc_id}")
        if not isinstance(saved, dict):
            return None
        return ToolResult(
            call_id=str(saved.get("call_id") or tc_id),
            ok=bool(saved.get("ok", True)),
            summary=str(saved.get("summary") or ""),
            data=saved.get("data"),
            error=saved.get("error"),
            duration_ms=saved.get("duration_ms"),
        )

    def _settle_dangling_tool_calls(self, thread_id: str, run_id: str, reason: str) -> None:
        """Close any unanswered tool_call_ids from an earlier interrupted turn before appending a new user turn."""
        dangling = self.store.dangling_tool_calls(thread_id)
        for tc in dangling:
            tc_id = str(tc.get("id") or "call_0")
            tc_name = str(tc.get("name") or "tool")
            msg = json.dumps({"ok": False, "summary": reason, "error": reason}, ensure_ascii=False)
            self.store.append_message(
                thread_id,
                "tool",
                msg,
                run_id=run_id,
                tool_call_id=tc_id,
                tool_name=tc_name,
                ok=False,
                metadata={"summary": reason, "settled_dangling": True},
            )

    def _hydrate_legacy_history_if_needed(self, thread_id: str, run_id: str) -> None:
        """If a pre-v5 thread has `a3_events` but zero `a3_messages`, seed a concise summary once."""
        if self.store.list_all_messages(thread_id):
            return
        events = self.store.tail_events(thread_id, 120)
        lines: list[str] = []
        for ev in events:
            if ev.run_id == run_id:
                continue
            p = ev.payload or {}
            if ev.type == "user_message" and p.get("text"):
                lines.append(f"[user] {str(p['text'])[:400]}")
            elif ev.type == "assistant_message" and p.get("content"):
                lines.append(f"[assistant] {str(p['content'])[:400]}")
            elif ev.type == "tool_result":
                lines.append(f"[tool:{p.get('tool')} ok={p.get('ok')}] {str(p.get('summary') or p.get('error') or '')[:200]}")
        if lines:
            self.store.append_message(
                thread_id,
                "summary",
                "Prior conversation history before native runtime upgrade:\n" + "\n".join(lines[-40:]),
                run_id=run_id,
                metadata={"hydrated_from_events": True},
            )

    def resume_run(self, thread_id: str, run_id: str) -> None:
        """Queue entry point for a new user turn or explicit thread resume."""
        thread = self.store.get_thread(thread_id)
        run = self.store.get_run(run_id)
        if thread is None or run is None:
            return
        with self._run_lifetime(run.id):
            self._run_turn(thread, run)

    def _run_turn(self, thread: Any, run: Any) -> None:
        token = self._cancel_token(run.id)
        self._active_token = token
        if token.is_set():
            self._finish_cancelled(thread, run)
            return

        self.store.append_event(thread.id, "run_state", {"engine": "native_v5"}, run.id)
        if not self.store.mark_execution_phase(thread.id, run.id, "running"):
            return

        self._project_id = thread.project_id
        self._thread_id = thread.id
        self._run_id = run.id
        self._active_run = run
        self.tasks = EngineeringTaskStore(self.store)

        ui_ctx, browser_ctx, effort, att_ids = self._turn_context(thread.id, run.id)
        text = self.store.run_user_message(thread.id, run.id)
        if not text:
            text = "继续上一轮未完成的任务。先核对已有的文件和状态。"
        self._request_text = text

        previous = self.tasks.current(thread.id)
        if previous and previous["status"] in {"paused", "waiting_browser", "blocked"}:
            self.tasks.update(previous["id"], status="active")

        self.bind_browser(thread, run.id)
        self._hydrate_legacy_history_if_needed(thread.id, run.id)
        self._settle_dangling_tool_calls(
            thread.id,
            run.id,
            "Earlier pending tool call was interrupted before this new instruction.",
        )

        self.store.append_message(
            thread.id,
            "user",
            text,
            run_id=run.id,
            metadata={"attachment_ids": att_ids} if att_ids else None,
        )

        self._drive_turn(
            thread,
            run,
            token,
            ui_context=ui_ctx,
            browser_context=browser_ctx,
            reasoning_effort=effort,
        )

    def resume_question(self, question_id: str) -> None:
        """Resume a paused run after the user answered `ask_user`."""
        self.tasks = EngineeringTaskStore(self.store)
        question = self.tasks.get_question(question_id)
        if question is None:
            return
        with self._run_lifetime(question["run_id"]):
            token = self._cancel_token(question["run_id"])
            self._active_token = token
            thread = self.store.get_thread(question["thread_id"])
            run = self.store.get_run(question["run_id"])
            if thread is None or run is None:
                return
            try:
                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    return
                questions = self.tasks.claim_answers(run.id)
                if not questions:
                    return
                first = questions[0]
                self._thread_id, self._run_id, self._active_run = thread.id, run.id, run
                self._project_id = thread.project_id
                self._request_text = self.store.run_user_message(thread.id, run.id) or thread.title
                self.bind_browser(thread, run.id)
                if not self.store.mark_execution_phase(thread.id, run.id, "running", renew=True):
                    return
                if first.get("task_id"):
                    self.tasks.update(first["task_id"], status="active")
                self.store.append_event(thread.id, "run_state", {"status": "resumed"}, run.id)

                for item in questions:
                    tc_id = str(item.get("interrupt_id") or "ask_user")
                    ans_json = json.dumps(
                        {"ok": True, "summary": "User answered", "data": item.get("answer")},
                        ensure_ascii=False,
                    )
                    self.store.append_message(
                        thread.id,
                        "tool",
                        ans_json,
                        run_id=run.id,
                        tool_call_id=tc_id,
                        tool_name="ask_user",
                        ok=True,
                        metadata={"summary": "User answered", "data": item.get("answer")},
                    )
                    self.store.append_event(
                        thread.id,
                        "tool_result",
                        {
                            "tool": "ask_user",
                            "call_id": tc_id,
                            "ok": True,
                            "summary": "User answered",
                            "data": item.get("answer"),
                            "error": None,
                        },
                        run.id,
                    )

                ui_ctx, browser_ctx, effort, _ = self._turn_context(thread.id, run.id)
            except Cancelled:
                self._finish_cancelled(thread, run)
                return
            except Exception as error:  # noqa: BLE001
                self._fail_run(thread, run, error)
                return

            self._drive_turn(
                thread,
                run,
                token,
                ui_context=ui_ctx,
                browser_context=browser_ctx,
                reasoning_effort=effort,
                resume_pending_tools=True,
            )

    def resume(self, approval: Any, approved: bool, *, claimed: bool = False, reason: str | None = None) -> bool:
        """Resume a paused run after the user approved or denied a pending tool call."""
        with self._run_lifetime(approval.run_id):
            token = self._cancel_token(approval.run_id)
            self._active_token = token
            if token.is_set() or not self.store.can_dispatch(approval.thread_id, approval.run_id):
                return False
            if not claimed:
                approval = self.store.claim_approval(approval.id, approved)
                if approval is None:
                    return False
            thread = self.store.get_thread(approval.thread_id)
            if thread is None:
                return False
            run = self.store.get_run(approval.run_id) or Run(id=approval.run_id, thread_id=thread.id)

            event_payload: dict[str, Any] = {
                "approval_id": approval.id,
                "call_id": approval.call.id,
                "approved": approved,
            }
            if reason:
                event_payload["reason"] = reason
            self.store.append_event(thread.id, "approval_decided", event_payload, approval.run_id)
            if token.is_set() or not self.store.can_dispatch(thread.id, approval.run_id):
                return False

            try:
                self._thread_id, self._run_id, self._active_run = thread.id, run.id, run
                self._project_id = thread.project_id
                self._request_text = self.store.run_user_message(thread.id, run.id) or thread.title
                self.tasks = EngineeringTaskStore(self.store)
                self.bind_browser(thread, run.id)
                if not self.store.mark_execution_phase(thread.id, run.id, "running", renew=True):
                    return False
                self.store.append_event(thread.id, "run_state", {"status": "resumed"}, run.id)

                ui_ctx, browser_ctx, effort, _ = self._turn_context(thread.id, run.id)
                registry = build_v5_registry(self, thread.project_id)
                self.registry = registry

                call = approval.call
                is_pinned_override = isinstance(call.arguments, dict) and "pinned_conflicts" in call.arguments
                if approved:
                    if is_pinned_override:
                        restored = self._pop_pending_pinned_result(thread.id, call.id)
                        if restored is not None:
                            data = dict(restored.data) if isinstance(restored.data, dict) else {}
                            data["approved_pinned_conflicts"] = call.arguments.get("pinned_conflicts")
                            restored.data = data
                            result = restored
                        else:
                            result = ToolResult(
                                call_id=call.id,
                                ok=True,
                                summary="User approved pinned parameter modification.",
                                data={"approved_pinned_conflicts": call.arguments.get("pinned_conflicts")},
                            )
                    else:
                        tool_ctx_tok = active_tool_call.set((call.id, call.name))
                        try:
                            result = registry.execute(call, thread.id)
                        finally:
                            active_tool_call.reset(tool_ctx_tok)
                else:
                    if is_pinned_override:
                        deny_msg = reason or "User rejected modification of pinned parameter(s). Keep locked parameters intact."
                        result = ToolResult(
                            call_id=call.id,
                            ok=False,
                            error=f"PINNED_PARM_REJECTED: {deny_msg}",
                            summary=deny_msg,
                            data={
                                "code": "PINNED_PARM_REJECTED",
                                "pinned_conflicts": call.arguments.get("pinned_conflicts"),
                            },
                        )
                    else:
                        deny_msg = reason or "User denied this action."
                        result = ToolResult(
                            call_id=call.id,
                            ok=False,
                            error=f"USER_DENIED: {deny_msg}",
                            summary=deny_msg,
                            data={"code": "USER_DENIED"},
                        )

                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise Cancelled("cancelled during approval execution")

                self._record_tool_result(thread, run, call.name, result)
                if self._check_browser_disconnect(thread, run, result):
                    return True
            except Cancelled:
                self._finish_cancelled(thread, run)
                return True
            except Exception as error:  # noqa: BLE001
                self._fail_run(thread, run, error)
                return True

            self._drive_turn(
                thread,
                run,
                token,
                ui_context=ui_ctx,
                browser_context=browser_ctx,
                reasoning_effort=effort,
                resume_pending_tools=True,
            )
            return True

    # ------------------------------------------------------------ core loop

    def _drive_turn(
        self,
        thread: Any,
        run: Any,
        token: Any,
        *,
        ui_context: dict[str, Any] | None = None,
        browser_context: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
        resume_pending_tools: bool = False,
    ) -> None:
        registry = build_v5_registry(self, thread.project_id)
        self.registry = registry
        tool_schemas = openai_tool_schemas(registry)
        recent_errors: list[tuple[str, str]] = []
        prev_turn_sigs: set[tuple[str, str]] = set()
        dup_streak: list[int] = [0]

        try:
            if resume_pending_tools:
                paused = self._execute_dangling_tools(
                    thread,
                    run,
                    registry,
                    token,
                    ui_context=ui_context,
                    recent_errors=recent_errors,
                    prev_turn_sigs=prev_turn_sigs,
                    dup_streak=dup_streak,
                )
                if paused:
                    return

            max_steps = agent_max_steps()
            for _ in range(max_steps):
                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise Cancelled("run cancelled")

                maybe_compact_history(
                    self.state, self.store, thread.id, thread.project_id, run.id, token=token
                )

                wire_messages = assemble_messages(
                    self.state,
                    self.store,
                    thread.id,
                    thread.project_id,
                    ui_context=ui_context,
                    browser_context=browser_context,
                    has_live_browser=self.has_live_browser(),
                )

                # If the model hit consecutive duplicate-call turns or 3 consecutive identical
                # errors (greedy attention copy attractor), temporarily raise sampling temperature
                # while keeping role alternation 100% strict (no synthetic user/assistant turns).
                error_streak_stuck = (
                    len(recent_errors) >= 3
                    and len(set(recent_errors[-3:])) == 1
                )
                bump_temp = dup_streak[0] >= 2 or error_streak_stuck
                if bump_temp:
                    dup_streak[0] = 0
                    if error_streak_stuck:
                        recent_errors.clear()

                step_num = self.store.increment_run_step(run.id)
                deltas = _DeltaBuffer(self.store, thread.id, run.id, token)

                t0 = time.perf_counter()
                response = stream_chat_completion(
                    self.state,
                    wire_messages,
                    tool_schemas,
                    token=token,
                    run_id=run.id,
                    reasoning_effort=reasoning_effort,
                    temperature_override=0.6 if bump_temp else None,
                    on_delta=deltas.on_delta,
                )
                deltas.flush()
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise Cancelled("run cancelled after model response")

                usage = response.usage or {}
                prompt_tokens = int(usage.get("input_tokens") or 0)
                completion_tokens = int(usage.get("output_tokens") or 0)
                cached_tokens = int(usage.get("cached_tokens") or 0)
                reasoning_tokens = int(usage.get("reasoning_tokens") or 0)

                self.store.append_message(
                    thread.id,
                    "assistant",
                    response.content,
                    run_id=run.id,
                    reasoning_content=response.reasoning_content or None,
                    tool_calls=response.tool_calls or None,
                    metadata={"model": response.model, "finish_reason": response.finish_reason, "usage": usage},
                )
                self.store.append_event(
                    thread.id,
                    "model_step",
                    {
                        "step": step_num,
                        "title": response.model or "LLM",
                        "model": response.model,
                        "status": "ok",
                        "duration_ms": round(elapsed_ms),
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "cached_tokens": cached_tokens,
                        "reasoning_tokens": reasoning_tokens,
                        "usage": usage,
                        "tool_call_count": len(response.tool_calls),
                    },
                    run.id,
                )
                self.store.append_audit(
                    thread.id,
                    run.id,
                    "model_step",
                    {
                        "step": step_num,
                        "model": response.model,
                        "duration_ms": round(elapsed_ms),
                        "usage": usage,
                    },
                )
                if response.reasoning_content:
                    self.store.append_event(
                        thread.id,
                        "reasoning",
                        {"content": response.reasoning_content},
                        run.id,
                    )
                if response.content:
                    self.store.append_event(
                        thread.id,
                        "assistant_message",
                        {"content": response.content},
                        run.id,
                    )

                if not response.tool_calls:
                    self._finish_completed(thread, run, "idle")
                    return

                paused = self._execute_dangling_tools(
                    thread,
                    run,
                    registry,
                    token,
                    ui_context=ui_context,
                    recent_errors=recent_errors,
                    prev_turn_sigs=prev_turn_sigs,
                    dup_streak=dup_streak,
                )
                if paused:
                    return

            self._reset_draft(thread, run, "max_steps")
            self.store.finish_execution(
                thread.id,
                run.id,
                "cancelled",
                "paused",
                reason=f"已达到单轮最大步数上限（{max_steps} 步），进度已保存在 /work 与数据库，可直接点击继续。",
                task_status="paused",
            )
        except Cancelled:
            self._finish_cancelled(thread, run)
        except Exception as error:  # noqa: BLE001
            self._fail_run(thread, run, error)

    def _execute_dangling_tools(
        self,
        thread: Any,
        run: Any,
        registry: Any,
        token: Any,
        *,
        ui_context: dict[str, Any] | None,
        recent_errors: list[tuple[str, str]],
        prev_turn_sigs: set[tuple[str, str]] | None = None,
        dup_streak: list[int] | None = None,
    ) -> bool:
        """Execute remaining unanswered tool calls from the latest assistant turn. Returns True if paused."""
        pending = self.store.dangling_tool_calls(thread.id)
        cur_turn_sigs: set[tuple[str, str]] = set()
        turn_had_dup = False
        turn_executed_non_dup = False
        for tc in pending:
            if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                raise Cancelled("cancelled before tool call")

            tc_id = str(tc.get("id") or "call_0")
            tc_name = str(tc.get("name") or "")
            tc_args = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
            parse_error = tc.get("parse_error")

            self.store.append_event(
                thread.id,
                "tool_call",
                {"tool": tc_name, "args": tc_args, "reason": "model", "call_id": tc_id},
                run.id,
            )

            if parse_error:
                err_res = ToolResult(call_id=tc_id, ok=False, error=str(parse_error), summary=str(parse_error)[:240])
                self._record_tool_result(thread, run, tc_name, err_res)
                continue

            # Interactive human clarification (`ask_user`)
            if tc_name == "ask_user":
                try:
                    parsed_q = QuestionArgs.model_validate(tc_args).model_dump(mode="json")
                except Exception as exc:  # noqa: BLE001
                    err_res = ToolResult(
                        call_id=tc_id,
                        ok=False,
                        error=f"Invalid ask_user arguments: {exc}",
                        summary="Invalid ask_user arguments",
                    )
                    self._record_tool_result(thread, run, tc_name, err_res)
                    continue
                if not self.store.mark_execution_phase(thread.id, run.id, "waiting_question"):
                    raise Cancelled("run stopped before question pause")
                task = self.tasks.ensure_task(thread.id, thread.project_id, getattr(self, "_request_text", thread.title))
                if task["status"] != "waiting_question":
                    task = self.tasks.update(task["id"], status="waiting_question")
                question = self.tasks.create_question(thread.id, run.id, tc_id, parsed_q)
                self.store.append_event(thread.id, "question_requested", {**question, "question_id": question["id"]}, run.id)
                self.store.append_event(thread.id, "task_progress", {"task": task}, run.id)
                self.store.append_event(thread.id, "run_state", {"status": "waiting_question"}, run.id)
                return True

            # Permission policy (`allow` / `ask` / `deny`)
            decision, reason = evaluate_policy(self.store, thread.project_id, thread.id, tc_name, tc_args)
            if decision == "deny":
                denied_res = ToolResult(
                    call_id=tc_id,
                    ok=False,
                    error=f"POLICY_DENIED: {reason}",
                    summary=reason or "Denied by project permission policy.",
                    data={"code": "POLICY_DENIED"},
                )
                self._record_tool_result(thread, run, tc_name, denied_res)
                continue
            if decision == "ask":
                approval = approval_for(
                    run.id,
                    thread.id,
                    ToolCall(id=tc_id, name=tc_name, arguments=tc_args),
                    reason or f"{tc_name} 需要确认",
                    project_id=thread.project_id,
                )
                approval.interrupt_id = tc_id
                if not self.store.publish_approval(approval):
                    raise Cancelled("run stopped before approval pause")
                self.store.append_event(thread.id, "run_state", {"status": "waiting_approval"}, run.id)
                return True

            # Break byte-for-byte identical duplicate calls across consecutive turns (or within the
            # same parallel batch) without ever hiding tools or blocking modified retries.
            if prev_turn_sigs is not None:
                cur_sig = (tc_name, json.dumps(tc_args, sort_keys=True, ensure_ascii=False))
                if cur_sig in prev_turn_sigs or cur_sig in cur_turn_sigs:
                    turn_had_dup = True
                    dup_res = ToolResult(
                        call_id=tc_id,
                        ok=False,
                        error=(
                            f"DUPLICATE_CALL: You just executed `{tc_name}` with byte-identical arguments "
                            "and already have its result above. Do NOT repeat the same call — move forward "
                            "to the next step (e.g., build the 3D OpenVSP model with `run_python(runtime='vsp')`, "
                            "run `vsp_render`/`vsp_analyze`, run `al.buildup`, or save the `.vsp3` deliverable)."
                        ),
                        summary=f"Skipped byte-identical duplicate `{tc_name}` call.",
                        data={"code": "DUPLICATE_CALL"},
                    )
                    self._record_tool_result(thread, run, tc_name, dup_res)
                    continue
                cur_turn_sigs.add(cur_sig)
                turn_executed_non_dup = True

            # Execute tool directly
            tool_ctx_tok = active_tool_call.set((tc_id, tc_name))
            try:
                result = registry.execute(ToolCall(id=tc_id, name=tc_name, arguments=tc_args), thread.id)
            finally:
                active_tool_call.reset(tool_ctx_tok)
            if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                raise Cancelled("cancelled during tool execution")

            # Check pinned OpenVSP parameter drift after 3D CAD modeling
            if (
                result.ok
                and tc_name == "run_python"
                and isinstance(result.data, dict)
                and result.data.get("runtime") != "engineering"
            ):
                cand_ref = result.data.get("candidate_ref")
                conflicts = check_pinned_parms_drift(self, thread.project_id, cand_ref, ui_context)
                if conflicts:
                    # Stash the full built ToolResult so approval restores candidate_ref/view_image/stdout intact.
                    self._stash_pending_pinned_result(thread.id, thread.project_id, tc_id, result)
                    approval = approval_for(
                        run.id,
                        thread.id,
                        ToolCall(
                            id=tc_id,
                            name=tc_name,
                            arguments={**tc_args, "pinned_conflicts": conflicts},
                        ),
                        format_pinned_conflicts_reason(conflicts),
                        project_id=thread.project_id,
                    )
                    approval.interrupt_id = tc_id
                    if not self.store.publish_approval(approval):
                        raise Cancelled("run stopped before pinned-parm approval pause")
                    self.store.append_event(thread.id, "run_state", {"status": "waiting_approval"}, run.id)
                    return True

            # Soft reflection hint on 3 identical consecutive errors (never blocks/hides tools,
            # and never false-triggers on successful distinct edits/builds/renders).
            hint: str | None = None
            if not result.ok:
                raw_code = result.data.get("code") if isinstance(result.data, dict) else None
                err_key = str(raw_code or result.error or "error")[:80]
                recent_errors.append((tc_name, f"err:{err_key}"))
                hint = consecutive_error_hint(recent_errors)
            else:
                recent_errors.clear()

            self._record_tool_result(thread, run, tc_name, result, reflection_hint=hint)
            if self._check_browser_disconnect(thread, run, result):
                return True

        if prev_turn_sigs is not None:
            if cur_turn_sigs:
                prev_turn_sigs.clear()
                prev_turn_sigs.update(cur_turn_sigs)
        if dup_streak is not None:
            if turn_had_dup and not turn_executed_non_dup:
                dup_streak[0] += 1
            elif turn_executed_non_dup:
                dup_streak[0] = 0

        return False

    def _record_tool_result(
        self,
        thread: Any,
        run: Any,
        tool_name: str,
        result: ToolResult,
        *,
        reflection_hint: str | None = None,
    ) -> None:
        compact_text = _compact_tool_payload(result, reflection_hint=reflection_hint)
        art_ref = _extract_artifact_ref(result.data)
        self.store.append_message(
            thread.id,
            "tool",
            compact_text,
            run_id=run.id,
            tool_call_id=result.call_id,
            tool_name=tool_name,
            artifact_ref=art_ref,
            ok=result.ok,
            metadata={"summary": result.summary[:300], "duration_ms": result.duration_ms},
        )
        self.store.append_event(
            thread.id,
            "tool_result",
            {
                "tool": tool_name,
                "call_id": result.call_id,
                "ok": result.ok,
                "summary": result.summary[:300],
                "data": result.data,
                "error": None if result.ok else (result.error or result.summary)[:800],
                "duration_ms": result.duration_ms,
            },
            run.id,
        )
        self.store.append_audit(
            thread.id,
            run.id,
            "tool_result",
            {
                "tool": tool_name,
                "call_id": result.call_id,
                "ok": result.ok,
                "duration_ms": result.duration_ms,
                "artifact_ref": art_ref,
                **({"error": (result.error or "")[:300]} if not result.ok else {}),
            },
        )

    def _check_browser_disconnect(self, thread: Any, run: Any, result: ToolResult) -> bool:
        if result.ok or not isinstance(result.data, dict):
            return False
        code = (
            result.data.get("error", {}).get("code")
            if isinstance(result.data.get("error"), dict)
            else result.data.get("code")
        )
        if not self.has_live_browser() or code not in {"HOST_OFFLINE", "ISOLATED_INTERRUPTED"}:
            return False
        reason = (
            "Browser disconnected during isolated work. Completed artifacts remain available; rerun after reconnecting."
            if code == "ISOLATED_INTERRUPTED"
            else "Live WebVSP browser tab disconnected. Reconnect the browser tab and resume."
        )
        self._reset_draft(thread, run, "suspended")
        self.store.finish_execution(
            thread.id,
            run.id,
            "cancelled",
            "waiting_browser",
            reason=reason,
            task_status="waiting_browser",
            checkpoint={"suspension_reason": reason},
            failure_details={"code": code},
        )
        return True

    def _finish_completed(self, thread: Any, run: Any, status: str) -> None:
        self._reset_draft(thread, run, "finished")
        if self.store.finish_execution(thread.id, run.id, "done", status):
            if status == "idle":
                from app.agent3.memory_extractor import schedule_auto_extract

                schedule_auto_extract(self.state, self.store, thread.id, run.id)

    def _fail_run(self, thread: Any, run: Any, error: Exception) -> None:
        if self.current_cancel() is not None and self.current_cancel().is_set():
            self._finish_cancelled(thread, run)
            return
        self._reset_draft(thread, run, "failed")
        from app.models.provider_failure import classify

        failure = classify(error)
        reason = failure.message if failure else str(error)[:800]
        self.store.finish_execution(
            thread.id,
            run.id,
            "failed",
            "failed",
            reason=reason,
            task_status="paused",
            checkpoint={"summary": reason[:400]},
            failure_details=failure.public() if failure else None,
        )
