"""Event-sourced, zero-LangChain native Python Agent Loop for WebVSP (v5).

Persists turn messages, tool calls/results, approvals, and questions directly in
`agent.db` (`a3_messages`, `a3_events`, `a3_approvals`, `a3_task_questions`).
"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Any

from app.agent3.context_assembler import (
    ContextBudgetExceededError,
    assemble_messages,
    maybe_compact_history,
    preflight_check_context_budget,
)
from app.agent3.engine_executor import EngineExecutor, build_engine_executor
from app.agent3.governance import (
    check_pinned_parms_drift,
    evaluate_policy,
    format_pinned_conflicts_reason,
)
from app.agent3.models import Run, ToolCall, ToolResult
from app.agent3.provider_client import cancel_run, stream_chat_completion
from app.agent3.provider_config import (
    ModelBindingError,
    resolve_context_budget,
    resolve_run_llm_config,
)
from app.agent3.run_audit import active_audit_sink, active_tool_call
from app.agent3.runtime import Runtime
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs
from app.agent3.tools import approval_for
from app.agent3.toolset_v5 import build_v5_registry, openai_tool_schemas
from app.compute.host import Cancelled
from app.config import agent_max_steps

_MAX_TOOL_RESULT_CHARS = 32_000
_PRIORITY_DATA_KEYS = (
    "candidate_ref",
    "snapshot_ref",
    "base_ref",
    "script_ref",
    "snapshot_sha256",
    "artifact_ref",
    "artifact_id",
    "evidence_map",
    "results_by_analysis",
    "metrics",
    "digest",
    "view_image",
    "model_receipt",
    "model_identity",
    "geometry_audit",
    "seam_audit",
    "slice_audit",
    "blueprint_diff",
    "anomalies",
    "products",
    "files_written",
    "path",
    "durability_status",
    "runtime",
    "ledger_updated",
    "ledger_version",
    "code",
    "error",
    "errors",
    "diagnostic",
    "next_action",
    "total",
    "next_offset",
    "sets",
    "stdout",
    "batch",
)


def _compact_geometry_row(item: dict[str, Any], tier: int) -> dict[str, Any]:
    """Progressively slim an inspection geometry entry while ALWAYS preserving id/name/type."""
    base = {k: item[k] for k in ("id", "name", "type") if k in item}
    if tier >= 3:
        return base
    if item.get("parent_id"):
        base["parent_id"] = item["parent_id"]
    if "bbox" in item:
        base["bbox"] = item["bbox"]
    if tier >= 2:
        return base
    if "origin" in item:
        base["origin"] = item["origin"]
    raw_sum = item.get("summary")
    if isinstance(raw_sum, dict):
        slim_sum = {
            k: raw_sum[k]
            for k in ("dimensions", "stored_mass_kg", "copies", "symmetry", "control_count")
            if k in raw_sum
        }
        if slim_sum:
            base["summary"] = slim_sum
    return base


def _compact_list_to_budget(key: str, val: list[Any], remaining: int) -> tuple[Any, str | None]:
    """Compact an oversized list into `remaining` JSON chars without dropping geometry IDs."""
    if key in {"geometries", "parts"} and val and all(isinstance(x, dict) and "id" in x for x in val):
        tier_notes = (
            (1, "Detailed wing panels/fuselage stations compacted to fit budget; call vsp_inspect(candidate_ref=..., geometry_id=...) or use smaller limit/offset for full station arrays."),
            (2, "Geometry rows compacted to id/name/type/bbox to fit budget; call vsp_inspect(candidate_ref=..., geometry_id=...) or use smaller limit/offset for details."),
            (3, "Geometry rows compacted to id/name/type to fit budget; call vsp_inspect(candidate_ref=..., geometry_id=...) or use smaller limit/offset for details."),
        )
        for tier, note in tier_notes:
            candidate = [_compact_geometry_row(x, tier) for x in val]
            if len(json.dumps({key: candidate}, ensure_ascii=False, default=str)) <= remaining:
                return candidate, note
        # Even id/name/type for every item exceeded budget: keep as many leading rows as fit.
        prefix: list[Any] = []
        used = len(json.dumps({key: []}, ensure_ascii=False)) + 160
        for row in (_compact_geometry_row(x, 3) for x in val):
            piece = len(json.dumps(row, ensure_ascii=False, default=str)) + 2
            if used + piece > remaining:
                break
            prefix.append(row)
            used += piece
        if prefix:
            prefix.append({
                "_truncated": True,
                "shown": len(prefix),
                "total": len(val),
                "hint": "Call vsp_inspect with smaller limit/offset to read remaining geometries.",
            })
            return prefix, "Only a prefix of geometry IDs fit in budget; paginate with smaller limit/offset."

    if val and remaining >= 512:
        prefix = []
        used = len(json.dumps({key: []}, ensure_ascii=False)) + 160
        for item in val:
            piece = len(json.dumps(item, ensure_ascii=False, default=str)) + 2
            if used + piece > remaining:
                break
            prefix.append(item)
            used += piece
        if prefix:
            prefix.append(f"[{len(val) - len(prefix)} more items omitted — paginate with smaller limit/offset or read artifact_ref if present]")
            return prefix, None

    return f"[{len(val)} items truncated — paginate with smaller limit/offset or read artifact_ref if present]", None


def _compact_tool_payload(result: ToolResult) -> str:
    """Serialize a ToolResult to bounded, valid JSON while preserving key summary fields and artifact refs."""
    payload: dict[str, Any] = {"ok": result.ok, "summary": result.summary}
    if result.error:
        payload["error"] = result.error
    if result.data is not None:
        payload["data"] = result.data

    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= _MAX_TOOL_RESULT_CHARS:
        return text

    slim: dict[str, Any] = {"ok": result.ok, "summary": result.summary[:800]}
    if result.error:
        slim["error"] = result.error[:1600]

    if isinstance(result.data, dict):
        slim_data: dict[str, Any] = {}
        compaction_notes: list[str] = []
        remaining = _MAX_TOOL_RESULT_CHARS - len(json.dumps(slim, ensure_ascii=False)) - 320
        ordered_keys = [k for k in _PRIORITY_DATA_KEYS if k in result.data] + [
            k for k in result.data if k not in _PRIORITY_DATA_KEYS
        ]
        for key in ordered_keys:
            if remaining <= 128:
                break
            val = result.data[key]
            encoded = json.dumps({key: val}, ensure_ascii=False, default=str)
            if len(encoded) <= remaining:
                slim_data[key] = val
                remaining -= len(encoded)
                continue
            if isinstance(val, str):
                cap = max(64, min(remaining - len(key) - 48, 8000))
                truncated = val[:cap] + "…[truncated]"
                entry = json.dumps({key: truncated}, ensure_ascii=False)
                if len(entry) <= remaining:
                    slim_data[key] = truncated
                    remaining -= len(entry)
            elif isinstance(val, list):
                compacted_val, note = _compact_list_to_budget(key, val, remaining)
                entry = json.dumps({key: compacted_val}, ensure_ascii=False, default=str)
                if len(entry) <= remaining:
                    slim_data[key] = compacted_val
                    remaining -= len(entry)
                    if note:
                        compaction_notes.append(note)
            elif isinstance(val, dict):
                if key == "vehicle_summary" and "geometries" in val and "geometries" in result.data:
                    trimmed_vs = {k: v for k, v in val.items() if k != "geometries"}
                    entry = json.dumps({key: trimmed_vs}, ensure_ascii=False, default=str)
                    if len(entry) <= remaining:
                        slim_data[key] = trimmed_vs
                        remaining -= len(entry)
                        continue
                tag = f"{{dict with {len(val)} keys truncated — read artifact_ref for full data}}"
                slim_data[key] = tag
                remaining -= len(json.dumps({key: tag}, ensure_ascii=False))
        if compaction_notes and remaining > 80:
            note_text = " ".join(compaction_notes)
            if len(json.dumps({"compaction_note": note_text}, ensure_ascii=False)) <= remaining:
                slim_data["compaction_note"] = note_text
        slim["data"] = slim_data

    out = json.dumps(slim, ensure_ascii=False, default=str)
    if len(out) <= _MAX_TOOL_RESULT_CHARS:
        return out
    return json.dumps(
        {
            "ok": result.ok,
            "summary": result.summary[:400],
            **({"error": result.error[:800]} if result.error else {}),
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
        if self._token.is_set() or not any(self._pending.values()):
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

    def discard_for_retry(self) -> None:
        self._pending = {kind: "" for kind in self._pending}
        self._store.event_bus.publish_ephemeral(
            self._thread_id,
            "stream_reset",
            {"thread_id": self._thread_id, "run_id": self._run_id, "reason": "provider_retry"},
        )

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


def _is_live_canvas_blank(
    browser_ctx: dict[str, Any] | None,
    ui_ctx: dict[str, Any] | None,
) -> bool:
    """True only when the bound live viewport explicitly reports 0 geometries and is not dirty."""
    if not isinstance(browser_ctx, dict) or browser_ctx.get("geometry_count") != 0:
        return False
    if isinstance(ui_ctx, dict) and ui_ctx.get("dirty") is True:
        return False
    return True


class NativeRuntime(Runtime):
    """Zero-LangChain event-sourced agent runtime with full browser/native execution parity."""

    def __init__(self, state: Any, store: Any):
        super().__init__(state, store)
        self._executor = build_engine_executor(self)
        self._browser_executor = self._executor.browser
        self._live_canvas_blank = False
        self._apply_live_requires_blank_base = False
        self._live_applied_runs: set[str] = set()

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

    def _refresh_live_canvas_blank(
        self,
        run_id: str,
        browser_context: dict[str, Any] | None,
        ui_context: dict[str, Any] | None,
    ) -> bool:
        """Re-verify with the bound live browser that the canvas is still provably blank right now."""
        if (
            not self._live_canvas_blank
            or run_id in self._live_applied_runs
            or not self.has_live_browser()
            or (isinstance(ui_context, dict) and ui_context.get("dirty") is True)
        ):
            self._live_canvas_blank = False
            return False
        try:
            from app.agent3.design.live_contracts import BrowserModel

            raw = self.browser_call("engineering_model_inspect", {})
            model = BrowserModel.model_validate(raw)
        except Exception:  # noqa: BLE001 - fail closed into approval on any live-check failure
            self._live_canvas_blank = False
            return False
        if len(model.geometries) != 0:
            self._live_canvas_blank = False
            return False
        if isinstance(browser_context, dict):
            bc_epoch = browser_context.get("model_epoch")
            if isinstance(bc_epoch, str) and bc_epoch and model.identity.modelEpoch != bc_epoch:
                self._live_canvas_blank = False
                return False
            bc_rev = browser_context.get("model_revision")
            if isinstance(bc_rev, int) and not isinstance(bc_rev, bool) and model.context.engineRevision != bc_rev:
                self._live_canvas_blank = False
                return False
        return True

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

    def _turn_context(
        self, thread_id: str, run_id: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None, list[str]]:
        """Read exact turn metadata for `run_id`, preferring fresh UI context from resume/approval/question."""
        payload = self.store.run_user_payload(thread_id, run_id) or {}
        fresh_ui = (
            self.store.latest_run_ui_context(thread_id, run_id)
            if hasattr(self.store, "latest_run_ui_context")
            else None
        )
        ui_ctx = fresh_ui if isinstance(fresh_ui, dict) else (
            payload.get("ui_context") if isinstance(payload.get("ui_context"), dict) else None
        )
        if ui_ctx is None:
            pinned = self.store.latest_thread_pinned_parms(thread_id)
            if pinned:
                ui_ctx = {"pinned_parms": pinned}
        browser_ctx = payload.get("browser_context") if isinstance(payload.get("browser_context"), dict) else None
        effort = payload.get("reasoning_effort") if isinstance(payload.get("reasoning_effort"), str) else None
        att_ids = [str(a) for a in (payload.get("attachment_ids") or []) if isinstance(a, str)]
        return ui_ctx, browser_ctx, effort, att_ids

    def _maybe_pause_for_pinned_drift(
        self,
        thread: Any,
        run: Any,
        tc_id: str,
        tc_name: str,
        tc_args: dict[str, Any],
        result: ToolResult,
        ui_context: dict[str, Any] | None,
    ) -> bool:
        """If a 3D `run_python` candidate drifted any user-pinned parameter, stash and pause for approval."""
        if (
            not result.ok
            or tc_name != "run_python"
            or not isinstance(result.data, dict)
            or result.data.get("runtime") == "engineering"
        ):
            return False
        cand_ref = result.data.get("candidate_ref")
        conflicts = check_pinned_parms_drift(self, thread.project_id, cand_ref, ui_context)
        if not conflicts:
            return False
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

    def _stash_pending_pinned_result(self, thread_id: str, project_id: str, tc_id: str, result: ToolResult) -> None:
        task = self.tasks.ensure_task(thread_id, project_id, getattr(self, "_request_text", "design"), run_id=self._run_id)
        self.tasks.save_kv_receipt(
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
        saved = self.tasks.pop_kv_receipt(task["id"], f"pinned_pending:{tc_id}")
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

        if not self.store.mark_execution_phase(thread.id, run.id, "running"):
            return
        self.store.append_event(
            thread.id,
            "run_state",
            {"status": "running", "engine": "native_v5"},
            run.id,
        )

        self._project_id = thread.project_id
        self._thread_id = thread.id
        self._run_id = run.id
        self._active_run = run
        self.tasks = EngineeringTaskStore(self.store)

        ui_ctx, browser_ctx, effort, att_ids = self._turn_context(thread.id, run.id)
        text = self.store.run_user_message(thread.id, run.id)
        is_resume_prompt = not bool(text)
        if is_resume_prompt:
            text = "Continue the unfinished task. Verify existing files and state first."
        self._request_text = text

        task = self.tasks.ensure_task(thread.id, thread.project_id, text, run_id=run.id)
        if task["status"] in {"paused", "waiting_browser", "blocked", "completed"}:
            task = self.tasks.update(task["id"], status="active")
        self.store.append_event(thread.id, "task_progress", {"task": task}, run.id)

        self.bind_browser(thread, run.id)
        self._settle_dangling_tool_calls(
            thread.id,
            run.id,
            "Earlier pending tool call was interrupted before this new instruction.",
        )

        msg_meta: dict[str, Any] = {}
        if att_ids:
            msg_meta["attachment_ids"] = att_ids
        if is_resume_prompt:
            msg_meta["is_resume_prompt"] = True
        self.store.append_message(
            thread.id,
            "user",
            text,
            run_id=run.id,
            metadata=msg_meta or None,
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

            audit_tok = active_audit_sink.set(
                lambda kind, payload: self.store.append_audit(thread.id, run.id, kind, payload)
            )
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
                self._live_canvas_blank = _is_live_canvas_blank(browser_ctx, ui_ctx) and (run.id not in self._live_applied_runs)
                registry = build_v5_registry(self, thread.project_id)
                self.registry = registry

                call = approval.call
                refusal_code = "USER_DENIED"
                is_pinned_override = isinstance(call.arguments, dict) and "pinned_conflicts" in call.arguments
                decision, denial = evaluate_policy(
                    self.store,
                    thread.project_id,
                    thread.id,
                    call.name,
                    call.arguments,
                    live_canvas_blank=self._live_canvas_blank,
                )
                if approved and decision == "deny":
                    approved, reason = False, denial
                    refusal_code = "POLICY_DENIED"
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
                            result = registry.execute(call, thread.id, approval=approval)
                        finally:
                            active_tool_call.reset(tool_ctx_tok)
                        if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                            raise Cancelled("cancelled during approval execution")
                        if self._maybe_pause_for_pinned_drift(
                            thread,
                            run,
                            call.id,
                            call.name,
                            call.arguments if isinstance(call.arguments, dict) else {},
                            result,
                            ui_ctx,
                        ):
                            return True
                else:
                    if is_pinned_override:
                        self._pop_pending_pinned_result(thread.id, call.id)
                        code = "PINNED_PARM_REJECTED" if refusal_code == "USER_DENIED" else refusal_code
                        deny_msg = reason or "User rejected modification of pinned parameter(s). Keep locked parameters intact."
                        result = ToolResult(
                            call_id=call.id,
                            ok=False,
                            error=f"{code}: {deny_msg}",
                            summary=deny_msg,
                            data={
                                "code": code,
                                "pinned_conflicts": call.arguments.get("pinned_conflicts"),
                            },
                        )
                    else:
                        deny_msg = reason or "User denied this action."
                        result = ToolResult(
                            call_id=call.id,
                            ok=False,
                            error=f"{refusal_code}: {deny_msg}",
                            summary=deny_msg,
                            data={"code": refusal_code, "effect_state": "no_change"},
                        )

                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise Cancelled("cancelled during approval execution")

                self._record_tool_result(thread, run, call.name, result)
                if (
                    result.ok
                    and call.name == "fs_write"
                    and isinstance(call.arguments, dict)
                    and str(call.arguments.get("action") or "").strip().lower() in {"apply_live", "open_model"}
                ):
                    self._live_applied_runs.add(run.id)
                    self._live_canvas_blank = False
                if self._check_browser_disconnect(thread, run, result):
                    return True
            except Cancelled:
                self._finish_cancelled(thread, run)
                return True
            except Exception as error:  # noqa: BLE001
                self._fail_run(thread, run, error)
                return True
            finally:
                self._live_canvas_blank = False
                active_audit_sink.reset(audit_tok)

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
        last_prompt_tokens = 0
        self._live_canvas_blank = _is_live_canvas_blank(browser_context, ui_context) and (run.id not in self._live_applied_runs)

        audit_tok = active_audit_sink.set(
            lambda kind, payload: self.store.append_audit(thread.id, run.id, kind, payload)
        )
        try:
            run_llm_cfg, run_effort, err_code, err_msg = resolve_run_llm_config(
                self.state, self.store, run, thread
            )
            if err_code is not None:
                if err_code == "NO_MODEL_CONFIGURED" and callable(
                    getattr(self.state, "a3native_client_override", None)
                ):
                    run_llm_cfg = self.state.llm.config
                else:
                    raise ModelBindingError(err_code, err_msg or "当前会话绑定的模型不可用，请重新选择模型。")
            assert run_llm_cfg is not None
            self._active_run_llm_config = run_llm_cfg
            from app.models.client import clamp_reasoning_effort

            effective_effort = clamp_reasoning_effort(
                reasoning_effort or run_effort,
                run_llm_cfg.model,
                run_llm_cfg.thinking_protocol,
            )
            budget = resolve_context_budget(
                run_llm_cfg.context_window,
                run_llm_cfg.max_output_tokens,
            )

            last_prompt_tokens = self.store.latest_thread_prompt_tokens(
                thread.id,
                expected_model=run_llm_cfg.model,
                expected_provider_id=run_llm_cfg.provider_id,
                expected_connection_uid=run_llm_cfg.connection_uid,
            )
            if resume_pending_tools:
                paused = self._execute_dangling_tools(
                    thread,
                    run,
                    registry,
                    token,
                    ui_context=ui_context,
                    browser_context=browser_context,
                )
                if paused:
                    return

            max_steps = agent_max_steps()
            cur_run = self.store.get_run(run.id)
            cur_step = cur_run.step if cur_run else 0
            while cur_step < max_steps:
                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise Cancelled("run cancelled")

                compacted = maybe_compact_history(
                    self.state,
                    self.store,
                    thread.id,
                    thread.project_id,
                    run.id,
                    token=token,
                    last_prompt_tokens=last_prompt_tokens,
                    llm_config=run_llm_cfg,
                )
                if compacted:
                    last_prompt_tokens = 0

                wire_messages = assemble_messages(
                    self.state,
                    self.store,
                    thread.id,
                    thread.project_id,
                    ui_context=ui_context,
                    browser_context=browser_context,
                    has_live_browser=self.has_live_browser(),
                    last_prompt_tokens=last_prompt_tokens,
                    llm_config=run_llm_cfg,
                )
                wire_messages = preflight_check_context_budget(
                    wire_messages, tool_schemas, budget
                )

                step_num = self.store.increment_run_step(run.id)
                cur_step = step_num
                deltas = _DeltaBuffer(self.store, thread.id, run.id, token)

                t0 = time.perf_counter()
                try:
                    response = stream_chat_completion(
                        self.state,
                        wire_messages,
                        tool_schemas,
                        token=token,
                        run_id=run.id,
                        project_id=thread.project_id,
                        reasoning_effort=effective_effort,
                        on_delta=deltas.on_delta,
                        on_retry=deltas.discard_for_retry,
                        llm_config=run_llm_cfg,
                    )
                except Exception as llm_err:  # noqa: BLE001
                    deltas.flush()
                    if not isinstance(llm_err, Cancelled):
                        err_ms = round((time.perf_counter() - t0) * 1000)
                        self.store.append_event(
                            thread.id,
                            "model_step",
                            {
                                "step": step_num,
                                "title": "LLM",
                                "status": "error",
                                "duration_ms": err_ms,
                                "error": str(llm_err)[:400],
                            },
                            run.id,
                        )
                    raise
                deltas.flush()
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise Cancelled("run cancelled after model response")

                usage = response.usage or {}
                prompt_tokens = int(usage.get("input_tokens") or 0)
                completion_tokens = int(usage.get("output_tokens") or 0)
                cached_tokens = int(usage.get("cached_tokens") or 0)
                reasoning_tokens = int(usage.get("reasoning_tokens") or 0)
                if prompt_tokens > 0:
                    last_prompt_tokens = prompt_tokens

                content_out = response.content
                if (
                    not response.tool_calls
                    and not (content_out or "").strip()
                    and not (response.reasoning_content or "").strip()
                ):
                    fr = response.finish_reason or "unknown"
                    content_out = (
                        f"The model returned an empty response (finish_reason={fr}) with no text or tool calls. "
                        "Please retry or provide a more specific instruction."
                    )

                self.store.append_message(
                    thread.id,
                    "assistant",
                    content_out,
                    run_id=run.id,
                    reasoning_content=response.reasoning_content or None,
                    tool_calls=response.tool_calls or None,
                    metadata={
                        "model": response.model,
                        "requested_model": run_llm_cfg.model,
                        "provider_id": run_llm_cfg.provider_id,
                        "connection_uid": run_llm_cfg.connection_uid,
                        "finish_reason": response.finish_reason,
                        "usage": usage,
                    },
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
                if content_out:
                    self.store.append_event(
                        thread.id,
                        "assistant_message",
                        {"content": content_out},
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
                    browser_context=browser_context,
                )
                if paused:
                    return

            self._reset_draft(thread, run, "max_steps")
            self.store.finish_execution(
                thread.id,
                run.id,
                "cancelled",
                "paused",
                reason=f"Reached single-turn step limit ({max_steps} steps). Progress is saved in /work and the database; click Resume to continue.",
                task_status="paused",
            )
        except Cancelled:
            self._finish_cancelled(thread, run)
        except Exception as error:  # noqa: BLE001
            self._fail_run(thread, run, error)
        finally:
            self._live_canvas_blank = False
            self._apply_live_requires_blank_base = False
            active_audit_sink.reset(audit_tok)

    def _execute_dangling_tools(
        self,
        thread: Any,
        run: Any,
        registry: Any,
        token: Any,
        *,
        ui_context: dict[str, Any] | None,
        browser_context: dict[str, Any] | None = None,
    ) -> bool:
        """Execute remaining unanswered tool calls from the latest assistant turn. Returns True if paused."""
        pending = self.store.dangling_tool_calls(thread.id)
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
                {
                    "tool": tc_name,
                    "args": tc_args,
                    "reason": "model",
                    "call_id": tc_id,
                },
                run.id,
            )

            if parse_error:
                err_res = ToolResult(call_id=tc_id, ok=False, error=str(parse_error), summary=str(parse_error)[:240])
                self._record_tool_result(thread, run, tc_name, err_res)
                continue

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
                task = self.tasks.ensure_task(thread.id, thread.project_id, getattr(self, "_request_text", thread.title), run_id=run.id)
                if task["status"] != "waiting_question":
                    task = self.tasks.update(task["id"], status="waiting_question")
                question = self.tasks.create_question(thread.id, run.id, tc_id, parsed_q)
                if not self.store.mark_execution_phase(thread.id, run.id, "waiting_question"):
                    raise Cancelled("run stopped before question pause")
                self.store.append_event(thread.id, "question_requested", {**question, "question_id": question["id"]}, run.id)
                self.store.append_event(thread.id, "task_progress", {"task": task}, run.id)
                self.store.append_event(thread.id, "run_state", {"status": "waiting_question"}, run.id)
                return True

            is_apply_live_call = (
                tc_name == "fs_write"
                and str(tc_args.get("action") or "").strip().lower() == "apply_live"
            )
            if is_apply_live_call and self._live_canvas_blank:
                self._refresh_live_canvas_blank(run.id, browser_context, ui_context)

            decision, reason = evaluate_policy(
                self.store,
                thread.project_id,
                thread.id,
                tc_name,
                tc_args,
                live_canvas_blank=self._live_canvas_blank,
            )
            if decision == "deny":
                self.store.append_audit(
                    thread.id,
                    run.id,
                    "permission_denied",
                    {"tool": tc_name, "call_id": tc_id, "reason": reason},
                )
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
                    reason or f"Approval required for {tc_name}",
                    project_id=thread.project_id,
                )
                approval.interrupt_id = tc_id
                if not self.store.publish_approval(approval):
                    raise Cancelled("run stopped before approval pause")
                self.store.append_event(thread.id, "run_state", {"status": "waiting_approval"}, run.id)
                return True

            requires_blank_base = bool(
                is_apply_live_call
                and self._live_canvas_blank
                and evaluate_policy(
                    self.store,
                    thread.project_id,
                    thread.id,
                    tc_name,
                    tc_args,
                    live_canvas_blank=False,
                )[0] == "ask"
            )
            tool_ctx_tok = active_tool_call.set((tc_id, tc_name))
            self._apply_live_requires_blank_base = requires_blank_base
            try:
                result = registry.execute(ToolCall(id=tc_id, name=tc_name, arguments=tc_args), thread.id)
            finally:
                self._apply_live_requires_blank_base = False
                active_tool_call.reset(tool_ctx_tok)
            if not result.ok and is_apply_live_call and isinstance(result.data, dict) and result.data.get("code") == "APPROVAL_REQUIRED":
                self._live_canvas_blank = False
            if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                raise Cancelled("cancelled during tool execution")

            if self._maybe_pause_for_pinned_drift(
                thread, run, tc_id, tc_name, tc_args, result, ui_context
            ):
                return True

            self._record_tool_result(thread, run, tc_name, result)
            if result.ok and tc_name == "inspect_live" and isinstance(result.data, dict):
                gcount = result.data.get("geometry_count")
                if isinstance(gcount, int):
                    if gcount == 0 and run.id not in self._live_applied_runs and not (
                        isinstance(ui_context, dict) and ui_context.get("dirty") is True
                    ):
                        self._live_canvas_blank = True
                    elif gcount > 0:
                        self._live_canvas_blank = False
            if (
                result.ok
                and tc_name == "fs_write"
                and str(tc_args.get("action") or "").strip().lower() in {"apply_live", "open_model"}
            ):
                self._live_applied_runs.add(run.id)
                self._live_canvas_blank = False
            if self._check_browser_disconnect(thread, run, result):
                return True

        return False

    def _record_tool_result(
        self,
        thread: Any,
        run: Any,
        tool_name: str,
        result: ToolResult,
    ) -> None:
        compact_text = _compact_tool_payload(result)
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
        task_status = "completed" if status == "idle" else None
        if self.store.finish_execution(thread.id, run.id, "done", status, task_status=task_status):
            if status == "idle":
                from app.agent3.memory_extractor import schedule_auto_extract

                schedule_auto_extract(
                    self.state,
                    self.store,
                    thread.id,
                    run.id,
                    llm_config=getattr(self, "_active_run_llm_config", None),
                )

    def _fail_run(self, thread: Any, run: Any, error: Exception) -> None:
        if self.current_cancel() is not None and self.current_cancel().is_set():
            self._finish_cancelled(thread, run)
            return
        self._reset_draft(thread, run, "failed")
        from app.models.provider_failure import classify

        if isinstance(error, (ModelBindingError, ContextBudgetExceededError)):
            reason = str(error)[:800]
            failure_details: dict[str, Any] | None = {"code": error.code, "message": reason}
        else:
            failure = classify(error)
            reason = failure.message if failure else str(error)[:800]
            failure_details = failure.public() if failure else None
        self.store.finish_execution(
            thread.id,
            run.id,
            "failed",
            "failed",
            reason=reason,
            task_status="paused",
            checkpoint={"summary": reason[:400]},
            failure_details=failure_details,
        )
