"""Event-sourced, zero-LangChain native Python Agent Loop for WebVSP (v5).

Replaces LangChain's `create_agent`, LangGraph's 937 MB `checkpoints.db`,
8 middleware wrappers, and dual-layer tool facades with a clean single-threaded
loop persisted directly in `agent.db` (`a3_messages` + `a3_events` + `a3_approvals`
+ `a3_task_questions`).
"""
from __future__ import annotations

import difflib
import json
import re
import time
from collections import deque
from contextlib import contextmanager
from typing import Any

from app.agent3 import delivery
from app.agent3.context_assembler import assemble_messages, maybe_compact_history
from app.agent3.design.visual_delivery import duplicate_build_feedback
from app.agent3.effects import Effect, task_limits
from app.agent3.engine_executor import EngineExecutor, build_engine_executor
from app.agent3.engineering_python import detect_python_runtime
from app.agent3.fs_tools import checked_candidate
from app.agent3.governance import (
    check_pinned_parms_drift,
    consecutive_error_hint,
    evaluate_policy,
    format_pinned_conflicts_reason,
)
from app.agent3.models import Run, ToolCall, ToolResult
from app.agent3.provider_client import cancel_run, stream_chat_completion
from app.agent3.run_audit import active_audit_sink, active_tool_call
from app.agent3.runtime import Runtime
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs
from app.agent3.tools import ToolError, approval_for
from app.agent3.toolset_v5 import build_v5_registry, openai_tool_schemas
from app.compute.host import Cancelled
from app.config import agent_max_steps

_MAX_TOOL_RESULT_CHARS = 32_000
_PRIORITY_DATA_KEYS = (
    "candidate_ref",
    "snapshot_ref",
    "base_ref",
    "script_ref",
    "snapshot_ref",
    "snapshot_sha256",
    "errors",
    "diagnostic",
    "artifact_ref",
    "artifact_id",
    "evidence_map",
    "results_by_analysis",
    "citation_note",
    "metrics",
    "batch",
    "digest",
    "view_image",
    "model_receipt",
    "model_identity",
    "visual_check",
    "visual_progress",
    "geometry_audit",
    "seam_audit",
    "slice_audit",
    "blueprint_diff",
    "anomalies",
    "products",
    "files_written",
    "stdout",
    "code",
    "error",
    "next_action",
    "path",
    "durability_status",
    "runtime",
    "ledger_updated",
    "ledger_version",
)


def _truncate_json_str(val: str, max_json_len: int) -> str:
    """Truncate a string so its JSON-encoded length is strictly <= `max_json_len`."""
    suffix = "…[truncated]"
    if len(json.dumps(val, ensure_ascii=False)) <= max_json_len:
        return val
    budget = max(24, max_json_len - len(json.dumps(suffix, ensure_ascii=False)))
    lo, hi = 0, min(len(val), budget)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(json.dumps(val[:mid] + suffix, ensure_ascii=False)) <= max_json_len:
            lo = mid
        else:
            hi = mid - 1
    return val[:lo] + suffix


def _slim_value(val: Any, budget: int) -> Any:
    """Proportionally slim nested lists/dicts (especially `vsp_analyze` batch results) strictly within `budget`."""
    budget = max(48, budget)
    raw = json.dumps(val, ensure_ascii=False, default=str)
    if len(raw) <= budget:
        return val
    if isinstance(val, str):
        return _truncate_json_str(val, budget)
    if isinstance(val, list):
        if not val:
            return val
        max_items = min(len(val), 12)
        per_item = max(120, (budget - 48) // max(1, max_items))
        kept: list[Any] = []
        used = 2
        for item in val[:max_items]:
            avail = budget - used - 36
            if avail < 64 and kept:
                break
            item_cap = max(64, min(per_item, avail))
            if isinstance(item, dict):
                compact_item: dict[str, Any] = {}
                item_used = 2
                priority_item_keys = [
                    ik
                    for ik in (
                        "analysis",
                        "name",
                        "status",
                        "ok",
                        "code",
                        "artifact_ref",
                        "artifact_id",
                        "evidence",
                        "convergence",
                        "next_action",
                        "path",
                        "summary",
                        "error",
                        "diagnostic",
                        "warnings",
                        "digest",
                        "metrics",
                        "products",
                    )
                    if ik in item
                ]
                if not priority_item_keys:
                    priority_item_keys = list(item.keys())[:8]
                n_keys = len(priority_item_keys)
                for idx_k, ik in enumerate(priority_item_keys):
                    rem_k = item_cap - item_used - 20
                    if rem_k < 48 and compact_item:
                        break
                    share = max(48, rem_k // max(1, n_keys - idx_k))
                    # Reserve extra room for digest/next_action/metrics within the item budget.
                    if ik in {"digest", "metrics", "next_action", "error", "diagnostic"}:
                        share = max(share, int(rem_k * 0.55))
                    val_budget = max(32, min(share, rem_k) - len(json.dumps(ik, ensure_ascii=False)) - 4)
                    sub = _slim_value(item[ik], val_budget)
                    sub_len = len(json.dumps({ik: sub}, ensure_ascii=False, default=str))
                    if item_used + sub_len > item_cap and compact_item:
                        continue
                    compact_item[ik] = sub
                    item_used += sub_len
                piece: Any = compact_item
            else:
                piece = _slim_value(item, item_cap)
            piece_len = len(json.dumps(piece, ensure_ascii=False, default=str)) + 2
            if used + piece_len > budget and kept:
                break
            kept.append(piece)
            used += piece_len
        if len(val) > len(kept):
            marker = f"...(+{len(val) - len(kept)} more items)"
            if used + len(marker) + 6 <= budget:
                kept.append(marker)
        return kept
    if isinstance(val, dict):
        out: dict[str, Any] = {}
        used = 2
        keys = list(val.keys())
        max_keys = min(len(keys), 16)
        for idx_k, k in enumerate(keys[:max_keys]):
            rem = budget - used - 36
            if rem < 48 and out:
                break
            share = max(48, rem // max(1, max_keys - idx_k))
            val_budget = max(32, min(share, rem) - len(json.dumps(str(k), ensure_ascii=False)) - 4)
            piece = _slim_value(val[k], val_budget)
            piece_len = len(json.dumps({k: piece}, ensure_ascii=False, default=str))
            if used + piece_len > budget and out:
                break
            out[k] = piece
            used += piece_len
        if len(keys) > len(out):
            out["_truncated_keys"] = len(keys) - len(out)
        return out
    return _truncate_json_str(str(val), budget)


_COSMETIC_ARG_KEYS = frozenset({"label", "decision_note"})
_BOILERPLATE_WARNING_PREFIX = "Raw native results in the configured model and analysis units."


def _canonical_tool_sig(tc_name: str, tc_args: dict[str, Any]) -> tuple[str, str]:
    """Canonicalize tool arguments by stripping cosmetic labels and collapsing whitespace in inline code."""
    cleaned: dict[str, Any] = {}
    for k, v in tc_args.items():
        # Only run_python accepts these fields. Removing an unsupported field
        # from another tool is a validation repair, not a duplicate call.
        if tc_name == "run_python" and k in _COSMETIC_ARG_KEYS:
            continue
        if k == "code" and isinstance(v, str):
            cleaned[k] = re.sub(r"\s+", " ", v).strip()
        else:
            cleaned[k] = v
    return (tc_name, json.dumps(cleaned, sort_keys=True, ensure_ascii=False))


def _fold_duplicate_scripts(messages: list[dict[str, Any]]) -> None:
    """Avoid feeding the model a page of identical failed calls during recovery."""
    rejected = set()
    for message in reversed(messages):
        role = message.get("role")
        if role == "tool" and "DUPLICATE_CALL" in str(message.get("content")):
            try:
                receipt = json.loads(message["content"])
            except (ValueError, TypeError):
                continue
            if (isinstance(receipt, dict) and receipt.get("ok") is False
                    and isinstance(receipt.get("data"), dict) and receipt["data"].get("code") == "DUPLICATE_CALL"):
                rejected.add(message.get("tool_call_id"))
        elif role == "assistant" and rejected:
            for call in message.get("tool_calls") or []:
                fn = call.get("function") or {}
                if call.get("id") not in rejected or fn.get("name") != "run_python":
                    continue
                try:
                    args = json.loads(fn["arguments"])
                except (ValueError, TypeError, KeyError):
                    continue
                if isinstance(args, dict) and isinstance(args.get("code"), str) and len(args["code"]) > 800:
                    args["code"] = "# Rejected duplicate omitted. Reuse the prior execution receipt."
                    fn["arguments"] = json.dumps(args, ensure_ascii=False)


def _is_inline_engineering_call(tc_name: str, tc_args: dict[str, Any]) -> bool:
    if tc_name != "run_python":
        return False
    if tc_args.get("script_path"):
        return False
    code = tc_args.get("code")
    if not isinstance(code, str) or not code.strip():
        return False
    runtime = str(tc_args.get("runtime") or "auto").strip().lower()
    if runtime == "vsp":
        return False
    if runtime == "engineering":
        return True
    snap = str(tc_args.get("snapshot_ref") or "blank").strip().lower()
    try:
        return detect_python_runtime(code, has_explicit_snapshot=(snap != "blank")) == "engineering"
    except ValueError:
        return False


def _slim_vsp_analyze_data(data: dict[str, Any]) -> dict[str, Any]:
    """Strip redundant raw-product/setup bloat from `vsp_analyze` batches while keeping 100% of engineering numbers."""
    batch = data.get("batch")
    if not isinstance(batch, list):
        return data
    out = dict(data)
    seen_boilerplate = False
    slim_batch: list[Any] = []
    for item in batch:
        if not isinstance(item, dict):
            slim_batch.append(item)
            continue
        item_copy = dict(item)
        analysis_name = str(item_copy.get("analysis") or "")
        digest = item_copy.get("digest")
        if isinstance(digest, dict):
            d = dict(digest)
            # Merge any non-overlapping setup fields into `reference` so nothing is lost when dropping `effective_setup`
            eff_setup = d.get("effective_setup")
            ref_obj = d.get("reference")
            if isinstance(eff_setup, dict) and isinstance(ref_obj, dict):
                merged_ref = dict(ref_obj)
                for k, v in eff_setup.items():
                    if k not in merged_ref:
                        merged_ref[k] = v
                d["reference"] = merged_ref
                d.pop("effective_setup", None)
            # Raw intermediate solver blobs (.lod/.adb/.history) are stored in artifacts; keep products for CAD export only
            if analysis_name != "export_cad":
                d.pop("products", None)
            # Redundant with itemized `components`
            mp = d.get("mass_properties")
            if isinstance(mp, dict) and "component_masses_kg" in mp and "components" in mp:
                mp_copy = dict(mp)
                mp_copy.pop("component_masses_kg", None)
                d["mass_properties"] = mp_copy
            # Deduplicate repeated boilerplate disclaimer across parallel items
            warnings = d.get("warnings")
            if isinstance(warnings, list):
                filtered_w: list[Any] = []
                for w in warnings:
                    if isinstance(w, str) and w.startswith(_BOILERPLATE_WARNING_PREFIX):
                        if seen_boilerplate:
                            continue
                        seen_boilerplate = True
                    filtered_w.append(w)
                if filtered_w:
                    d["warnings"] = filtered_w
                else:
                    d.pop("warnings", None)
            item_copy["digest"] = d
        slim_batch.append(item_copy)
    out["batch"] = slim_batch
    return out


def _step_pacing_note(cur_step: int, max_steps: int) -> str | None:
    """Non-destructive, KV-cache-safe step-budget awareness appended only to the newest tool result."""
    if max_steps < 10 or cur_step <= 0:
        return None
    urgent_at = max(1, max_steps - 4)
    warn_at = min(urgent_at - 1, int(max_steps * 0.76))
    if cur_step >= urgent_at:
        return (
            f"URGENT FINAL PACING (step {cur_step}/{max_steps}): Almost out of steps! "
            "Stop exploration. Complete only outstanding required and authorized deliverables, "
            "then report verified results and any unmet requirements."
        )
    if cur_step >= warn_at:
        return (
            f"PACING WARNING (step {cur_step}/{max_steps}): Approaching step limit. "
            "Prioritize the remaining verification or delivery required by the user. "
            "Do not start optional work or introduce new side effects."
        )
    mid_steps = {s for s in (int(max_steps * 0.50), int(max_steps * 0.65)) if s < warn_at}
    if cur_step in mid_steps:
        return (
            f"PACING (step {cur_step}/{max_steps}): Past halfway in step budget. "
            "Check which requested outcomes still lack evidence and focus remaining calls on those."
        )
    return None


def _compact_tool_payload(
    result: ToolResult,
    *,
    reflection_hint: str | None = None,
    pacing_note: str | None = None,
) -> str:
    """Serialize a ToolResult to guaranteed-valid JSON within `_MAX_TOOL_RESULT_CHARS`."""
    payload: dict[str, Any] = {"ok": result.ok, "summary": result.summary}
    if result.error:
        payload["error"] = result.error
    data_obj = result.data
    if isinstance(data_obj, dict) and isinstance(data_obj.get("batch"), list):
        data_obj = _slim_vsp_analyze_data(data_obj)
    if data_obj is not None:
        payload["data"] = data_obj
    if reflection_hint:
        payload["reflection_hint"] = reflection_hint
    if pacing_note:
        payload["pacing_note"] = pacing_note

    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= _MAX_TOOL_RESULT_CHARS:
        return text

    # Build a trimmed, strictly valid JSON object prioritizing render, batch & reference metadata.
    slim: dict[str, Any] = {"ok": result.ok, "summary": result.summary[:800]}
    if result.error:
        slim["error"] = result.error[:1600]
    if reflection_hint:
        slim["reflection_hint"] = reflection_hint[:500]
    if pacing_note:
        slim["pacing_note"] = pacing_note[:500]

    if isinstance(data_obj, dict):
        slim_data: dict[str, Any] = {}
        remaining = _MAX_TOOL_RESULT_CHARS - len(json.dumps(slim, ensure_ascii=False, default=str)) - 512
        ordered_keys = [k for k in _PRIORITY_DATA_KEYS if k in data_obj] + [
            k for k in data_obj if k not in _PRIORITY_DATA_KEYS
        ]
        for key in ordered_keys:
            if remaining <= 160:
                break
            val = data_obj[key]
            key_cap = 14_000 if key in {"batch", "digest", "stdout", "evidence_map"} else 6_000
            budget = min(remaining - 64, key_cap)
            encoded = json.dumps({key: val}, ensure_ascii=False, default=str)
            if len(encoded) <= budget:
                slim_data[key] = val
                remaining -= len(encoded)
            else:
                val_budget = max(64, budget - len(json.dumps(key, ensure_ascii=False)) - 8)
                piece = _slim_value(val, val_budget)
                piece_enc = json.dumps({key: piece}, ensure_ascii=False, default=str)
                if len(piece_enc) <= remaining:
                    slim_data[key] = piece
                    remaining -= len(piece_enc)
                elif isinstance(val, str):
                    fallback_str = _truncate_json_str(val, max(48, remaining - len(key) - 16))
                    slim_data[key] = fallback_str
                    remaining -= len(json.dumps({key: fallback_str}, ensure_ascii=False))
                elif isinstance(val, list):
                    tag = f"[{len(val)} items truncated]"
                    slim_data[key] = tag
                    remaining -= len(json.dumps({key: tag}, ensure_ascii=False))
                elif isinstance(val, dict):
                    tag = f"{{dict with {len(val)} keys truncated}}"
                    slim_data[key] = tag
                    remaining -= len(json.dumps({key: tag}, ensure_ascii=False))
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
        # Only use attachment_ids explicitly present on THIS run's own user_message (never copied on /resume).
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

    def _has_dangling_tool_call(self, thread_id: str, tc_id: str) -> bool:
        return any(str(tc.get("id") or "") == tc_id for tc in self.store.dangling_tool_calls(thread_id))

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

    def _hydrate_legacy_history_if_needed(
        self,
        thread_id: str,
        run_id: str,
        *,
        exclude_run_id: str | None = None,
    ) -> None:
        """If a pre-v5 thread has `a3_events` but zero `a3_messages`, seed a concise summary once."""
        if self.store.list_all_messages(thread_id):
            return
        events = self.store.iter_hydration_events(thread_id, 250)
        lines: list[str] = []
        for ev in events:
            if exclude_run_id and ev.run_id == exclude_run_id:
                continue
            p = ev.payload or {}
            if ev.type == "user_message" and p.get("text"):
                lines.append(f"[user] {str(p['text'])[:500]}")
            elif ev.type == "assistant_message" and p.get("content"):
                lines.append(f"[assistant] {str(p['content'])[:500]}")
            elif ev.type == "tool_result":
                refs: list[str] = []
                data = p.get("data") if isinstance(p.get("data"), dict) else {}
                for k in ("candidate_ref", "snapshot_ref", "artifact_ref", "path"):
                    v = data.get(k)
                    if isinstance(v, str) and v.strip():
                        refs.append(f"{k}={v.strip()}")
                ev_map = data.get("evidence_map")
                if isinstance(ev_map, dict) and ev_map:
                    refs.append(
                        "evidence=" + ",".join(f"{ak}:{av}" for ak, av in list(ev_map.items())[:6])
                    )
                ref_suffix = f" ({'; '.join(refs)})" if refs else ""
                lines.append(
                    f"[tool:{p.get('tool')} ok={p.get('ok')}] "
                    f"{str(p.get('summary') or p.get('error') or '')[:240]}{ref_suffix}"
                )
            elif ev.type == "approval_decided":
                lines.append(
                    f"[approval] approved={p.get('approved')} "
                    f"{str(p.get('reason') or '')[:160]}".strip()
                )
            elif ev.type == "question_answered":
                lines.append(f"[question_answered] {str(p.get('answer') or '')[:240]}")
        if lines:
            self.store.append_message(
                thread_id,
                "summary",
                "Prior conversation history before native runtime upgrade:\n" + "\n".join(lines[-50:]),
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
        if not text:
            text = "继续上一轮未完成的任务。先核对已有的文件和状态。"
        self._request_text = text

        task = self.tasks.ensure_task(thread.id, thread.project_id, text, run_id=run.id)
        if task["status"] in {"paused", "waiting_browser", "blocked", "completed"}:
            task = self.tasks.update(task["id"], status="active")
        self.store.append_event(thread.id, "task_progress", {"task": task}, run.id)

        self.bind_browser(thread, run.id)
        self._hydrate_legacy_history_if_needed(thread.id, run.id, exclude_run_id=run.id)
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
                self._hydrate_legacy_history_if_needed(thread.id, run.id)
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
                    if self._has_dangling_tool_call(thread.id, tc_id):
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
                    else:
                        # Legacy pre-v5 paused question with no matching assistant.tool_calls in a3_messages.
                        q_text = str(item.get("question") or "question")
                        self.store.append_message(
                            thread.id,
                            "user",
                            f"User answered earlier question ({q_text}): {json.dumps(item.get('answer'), ensure_ascii=False)}",
                            run_id=run.id,
                            metadata={"legacy_question_resume": True, "question_id": item.get("id")},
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
                self._hydrate_legacy_history_if_needed(thread.id, run.id)
                if not self.store.mark_execution_phase(thread.id, run.id, "running", renew=True):
                    return False
                self.store.append_event(thread.id, "run_state", {"status": "resumed"}, run.id)

                ui_ctx, browser_ctx, effort, _ = self._turn_context(thread.id, run.id)
                registry = build_v5_registry(self, thread.project_id)
                self.registry = registry

                call = approval.call
                cp = delivery.checkpoint(self, thread, run)
                refusal_code = "USER_DENIED"
                if approved and cp and (
                    cp["remaining_s"] == 0
                    or (
                        call.name in ("run_python", "vsp_analyze")
                        and delivery.closing(cp, call.name)
                    )
                ):
                    approved, reason = False, "Delivery window exhausted. The action was not executed."
                    refusal_code = "DELIVERY_EXPIRED"
                is_pinned_override = isinstance(call.arguments, dict) and "pinned_conflicts" in call.arguments
                decision, denial = evaluate_policy(self.store, thread.project_id, thread.id, call.name, call.arguments)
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

                orphan_as_user = not self._has_dangling_tool_call(thread.id, call.id)
                self._record_tool_result(
                    thread,
                    run,
                    call.name,
                    result,
                    orphan_as_user=orphan_as_user,
                )
                if self._check_browser_disconnect(thread, run, result):
                    return True
            except Cancelled:
                self._finish_cancelled(thread, run)
                return True
            except Exception as error:  # noqa: BLE001
                self._fail_run(thread, run, error)
                return True
            finally:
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

    def _deliver(self, thread, run, registry, token, cp):
        if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
            raise Cancelled("stopped before delivery")
        call = delivery.delivery_call(
            cp, self.store.run_user_message(thread.id, run.id) or ""
        )
        if call:
            self.store.append_message(
                thread.id,
                "assistant",
                "",
                run_id=run.id,
                tool_calls=[call],
                metadata={"origin": "delivery"},
            )
            if self._execute_dangling_tools(
                thread, run, registry, token, ui_context=None, recent_errors=[]
            ):
                return
            cp = delivery.checkpoint(self, thread, run)
        previous = (cp.get("previous") or {}).get("saved")
        previous_status = "unverified"
        if previous and evaluate_policy(
            self.store, thread.project_id, thread.id, "fs_read", {"path": previous["path"]}
        )[0] == "allow":
            previous_status = delivery.saved_file_status(self, thread.project_id, previous)
        if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
            raise Cancelled("stopped before delivery reply")
        task = self.tasks.current(thread.id) or {}
        text = delivery.report(cp, previous_status, brief=task.get("brief"))
        self.store.append_message(
            thread.id, "assistant", text, run_id=run.id, metadata={"origin": "delivery"}
        )
        self.store.append_event(
            thread.id,
            "assistant_message",
            {"content": text, "origin": "delivery"},
            run.id,
        )
        if cp["remaining_s"] == 0:
            self._reset_draft(thread, run, "delivery_expired")
            self.store.finish_execution(
                thread.id, run.id, "cancelled", "paused",
                reason="Delivery window exhausted.", task_status="paused",
                failure_details={"code": "DELIVERY_EXPIRED"},
            )
        else:
            self._finish_completed(thread, run, "idle")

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
        recent_turn_sigs: deque[set[tuple[str, str]]] = deque(maxlen=8)
        recent_eng_codes: deque[str] = deque(maxlen=6)
        eng_spin_streak: list[int] = [0]
        dup_streak: list[int] = [0]
        last_prompt_tokens = 0

        window = token
        audit_tok = active_audit_sink.set(
            lambda kind, payload: self.store.append_audit(thread.id, run.id, kind, payload)
        )
        try:
            for row in reversed(self.store.list_messages_since_summary(thread.id)):
                if row.get("role") == "assistant":
                    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
                    usage_meta = meta.get("usage") if isinstance(meta.get("usage"), dict) else {}
                    last_prompt_tokens = int(usage_meta.get("input_tokens") or 0)
                    if last_prompt_tokens:
                        break
            if resume_pending_tools:
                paused = self._execute_dangling_tools(
                    thread,
                    run,
                    registry,
                    token,
                    ui_context=ui_context,
                    recent_errors=recent_errors,
                    recent_turn_sigs=recent_turn_sigs,
                    recent_eng_codes=recent_eng_codes,
                    eng_spin_streak=eng_spin_streak,
                    dup_streak=dup_streak,
                )
                if paused:
                    return

            max_steps = agent_max_steps()
            cur_run = self.store.get_run(run.id)
            cur_step = cur_run.step if cur_run else 0
            while cur_step < max_steps:
                if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                    raise Cancelled("run cancelled")

                cp = delivery.checkpoint(self, thread, run)
                if delivery.closing(cp) or (
                    cp and str(cp.get("save_call", "")).startswith("draft_")
                ):
                    return self._deliver(thread, run, registry, token, cp)
                remaining = cp and cp["remaining_s"]
                window = (
                    delivery.RequestWindow(token, remaining - delivery.RESERVE)
                    if remaining
                    else token
                )
                compacted = (not remaining or remaining > delivery.RESERVE + 2*cp['request_s']) and maybe_compact_history(
                    self.state,
                    self.store,
                    thread.id,
                    thread.project_id,
                    run.id,
                    token=window,
                    last_prompt_tokens=last_prompt_tokens,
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
                )

                # Progressive anti-attractor sampling diversity for low-entropy / non-thinking models
                # (never sets tool_choice="none", which leaks raw DSML tags on DeepSeek models).
                error_streak_stuck = (
                    len(recent_errors) >= 3
                    and len(set(recent_errors[-3:])) == 1
                )
                temp_override: float | None = None
                freq_penalty: float | None = None
                pres_penalty: float | None = None
                if dup_streak[0] >= 2:
                    temp_override = 0.95
                    freq_penalty = 0.75
                    pres_penalty = 0.5
                elif dup_streak[0] == 1 or error_streak_stuck:
                    temp_override = 0.7
                    freq_penalty = 0.4
                if error_streak_stuck:
                    recent_errors.clear()

                # Repeated inline CAD scripts dominate the next-token context. On a
                # duplicate, omit only rejected copies on the wire. Keep the last
                # executed source, tool IDs, errors and durable transcript intact.
                if dup_streak[0] and wire_messages:
                    _fold_duplicate_scripts(wire_messages)

                cp = delivery.checkpoint(self, thread, run)
                if delivery.closing(cp) or (
                    cp and str(cp.get("save_call", "")).startswith("draft_")
                ):
                    return self._deliver(thread, run, registry, token, cp)
                if cp and (cp["remaining_s"] or cp.get("previous")):
                    note = {
                        k: cp[k]
                        for k in (
                            "remaining_s",
                            "left",
                            "latest",
                            "editable",
                            "analysis",
                            "saved",
                            "save_status",
                            "unconfirmed_saves",
                            "evidence",
                            "previous",
                            "pending",
                        )
                        if k in cp
                    }
                    wire_messages.append(
                        {
                            "role": "system",
                            "content": "Steps left "
                            + str(max_steps - cur_step)
                            + ". Stay within the requested deliverables. A frozen candidate needs no workspace save unless the user requested a file. Retry failed analysis only with corrected inputs. Reuse receipts only for matching inputs. "
                            + json.dumps(note, ensure_ascii=False),
                        }
                    )
                step_num = self.store.increment_run_step(run.id)
                cur_step = step_num
                deltas = _DeltaBuffer(self.store, thread.id, run.id, window)

                t0 = time.perf_counter()
                try:
                    response = stream_chat_completion(
                        self.state,
                        wire_messages,
                        tool_schemas,
                        token=window,
                        run_id=run.id,
                        project_id=thread.project_id,
                        reasoning_effort=reasoning_effort,
                        temperature_override=temp_override,
                        frequency_penalty=freq_penalty,
                        presence_penalty=pres_penalty,
                        on_delta=deltas.on_delta,
                    )
                except Cancelled:
                    if not token.is_set() and window.is_set():
                        self.store.append_event(
                            thread.id,
                            "model_step",
                            {
                                "step": step_num,
                                "status": "error",
                                "error": "delivery reserve",
                                "duration_ms": round((time.perf_counter() - t0) * 1000),
                            },
                            run.id,
                        )
                    raise
                except Exception as llm_err:  # noqa: BLE001
                    deltas.flush()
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

                if window.is_set() or not self.store.can_dispatch(thread.id, run.id):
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
                if content_out:
                    self.store.append_event(
                        thread.id,
                        "assistant_message",
                        {"content": content_out},
                        run.id,
                    )

                if not response.tool_calls:
                    cp = delivery.checkpoint(self, thread, run)
                    if cp and cp.get("save_error_code") == "DESIGN_NOT_FOUND" and not cp.get("saved") and (
                        cp["editable"] or cp.get("previous", {}).get("editable")
                    ):
                        return self._deliver(thread, run, registry, token, cp)
                    if (
                        cp
                        and cp["remaining_s"]
                        and delivery.delivery_call(
                            cp, self.store.run_user_message(thread.id, run.id) or ""
                        )
                    ):
                        return self._deliver(thread, run, registry, token, cp)
                    self._finish_completed(thread, run, "idle")
                    return

                paused = self._execute_dangling_tools(
                    thread,
                    run,
                    registry,
                    token,
                    ui_context=ui_context,
                    recent_errors=recent_errors,
                    recent_turn_sigs=recent_turn_sigs,
                    recent_eng_codes=recent_eng_codes,
                    eng_spin_streak=eng_spin_streak,
                    dup_streak=dup_streak,
                    cur_step=cur_step,
                    max_steps=max_steps,
                )
                if paused:
                    return

            cp = delivery.checkpoint(self, thread, run)
            if cp and cp['editable'] and cp['remaining_s'] is not None:
                return self._deliver(thread, run, registry, token, cp)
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
            if (
                not token.is_set()
                and self.store.can_dispatch(thread.id, run.id)
                and isinstance(window, delivery.RequestWindow)
                and window.is_set()
            ):
                self._reset_draft(thread, run, "delivery")
                self._deliver(
                    thread, run, registry, token, delivery.checkpoint(self, thread, run)
                )
            else:
                self._finish_cancelled(thread, run)
        except Exception as error:  # noqa: BLE001
            self._fail_run(thread, run, error)
        finally:
            active_audit_sink.reset(audit_tok)

    def _execute_dangling_tools(
        self,
        thread: Any,
        run: Any,
        registry: Any,
        token: Any,
        *,
        ui_context: dict[str, Any] | None,
        recent_errors: list[tuple[str, str]],
        recent_turn_sigs: deque[set[tuple[str, str]]] | None = None,
        recent_eng_codes: deque[str] | None = None,
        eng_spin_streak: list[int] | None = None,
        dup_streak: list[int] | None = None,
        cur_step: int = 0,
        max_steps: int = 50,
    ) -> bool:
        """Execute remaining unanswered tool calls from the latest assistant turn. Returns True if paused."""
        pending = self.store.dangling_tool_calls(thread.id)
        cur_turn_sigs: set[tuple[str, str]] = set()
        turn_had_dup = False
        turn_executed_non_dup = False
        turn_pacing = _step_pacing_note(cur_step, max_steps)
        last_pending_idx = len(pending) - 1
        for tc_idx, tc in enumerate(pending):
            step_pacing = turn_pacing if tc_idx == last_pending_idx else None
            if token.is_set() or not self.store.can_dispatch(thread.id, run.id):
                raise Cancelled("cancelled before tool call")

            tc_id = str(tc.get("id") or "call_0")
            tc_name = str(tc.get("name") or "")
            tc_args = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
            parse_error = tc.get("parse_error")
            cp = delivery.checkpoint(self, thread, run)
            save = tc_name == "fs_write" and tc_args.get("action") == "save_candidate"
            # An explicit save-as destination only needs atomic creation. Keep
            # the provider proposal in message history, approve the narrower call.
            previous = (cp or {}).get("saved") or (cp or {}).get("previous", {}).get("saved")
            save_path = delivery.canonical_path(tc_args.get("path")) if save else None
            same_path = save_path and previous and save_path == previous["path"]
            no_overwrite = save and not task_limits(self.store, thread.id).get(Effect.OVERWRITE)
            narrow = (
                no_overwrite
                and tc_args.get("overwrite") is True
                and save_path
                and save_path == delivery.requested_path(
                    self.store.run_user_message(thread.id, run.id) or ""
                )
            )
            if narrow:
                tc_args = {**tc_args, "overwrite": False}
            if (
                cp
                and tc_name == "vsp_analyze"
                and isinstance(tc_args.get("analyses"), list)
                and len(tc_args["analyses"]) > cp["left"]["analysis"]
            ):
                parse_error = "Batch exceeds remaining analysis budget."
            if cp and (
                cp["remaining_s"] == 0
                or cp["left"]["tool"] <= 0
                or (not save and delivery.closing(cp, tc_name))
            ):
                parse_error = (
                    "Delivery reserve reached. Stop exploration and report gaps."
                )

            self.store.append_event(
                thread.id,
                "tool_call",
                {
                    "tool": tc_name,
                    "args": tc_args,
                    "reason": "delivery" if tc_id.startswith("draft_") else "model",
                    "call_id": tc_id,
                },
                run.id,
            )

            if parse_error:
                err_res = ToolResult(call_id=tc_id, ok=False, error=str(parse_error), summary=str(parse_error)[:240])
                self._record_tool_result(thread, run, tc_name, err_res, pacing_note=step_pacing)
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
                    self._record_tool_result(thread, run, tc_name, err_res, pacing_note=step_pacing)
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

            unconfirmed = (cp or {}).get("unconfirmed_saves", {})
            if save_path in unconfirmed:
                expected = unconfirmed[save_path]
                can_read = evaluate_policy(
                    self.store, thread.project_id, thread.id, "fs_read", {"path": save_path}
                )[0] == "allow"
                status = (
                    delivery.saved_file_status(self, thread.project_id, {"path": save_path, "sha": expected})
                    if expected and can_read else "unverified"
                )
                message = f"Prior save outcome needs review ({status}). No write performed."
                self._record_tool_result(
                    thread, run, tc_name,
                    ToolResult(call_id=tc_id, ok=False, error=message, summary=message, data={
                        "code": "SAVE_OUTCOME_UNCONFIRMED", "effect_state": "no_change", "file_status": status,
                    }), pacing_note=step_pacing,
                )
                continue

            if same_path and no_overwrite:
                can_read = evaluate_policy(
                    self.store, thread.project_id, thread.id, "fs_read", {"path": previous["path"]}
                )[0] == "allow"
                ref = tc_args.get("candidate_ref")
                item = self.state.database.get_artifact(ref) if isinstance(ref, str) else None
                same = bool(
                    item and item.id == previous["ref"] and item.project_id == thread.project_id
                    and item.content_hash == previous["sha"]
                )
                status = delivery.saved_file_status(self, thread.project_id, previous) if can_read else "unverified"
                ok = same and status == "verified"
                message = (
                    "Previous draft verified. No write performed."
                    if ok else f"Previously delivered path is protected ({status}). Confirm a new destination."
                )
                result = ToolResult(
                    call_id=tc_id, ok=ok, summary=message, error=None if ok else message,
                    data={
                        "code": "ALREADY_SAVED" if ok else "PREVIOUS_DESTINATION_PROTECTED",
                        "effect_state": "no_change",
                        "file_status": status,
                        "previous_delivery": previous,
                    },
                )
                self._record_tool_result(thread, run, tc_name, result, pacing_note=step_pacing)
                continue

            # Permission policy (`allow` / `ask` / `deny`)
            decision, reason = evaluate_policy(self.store, thread.project_id, thread.id, tc_name, tc_args)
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
                self._record_tool_result(thread, run, tc_name, denied_res, pacing_note=step_pacing)
                continue
            if save and (narrow or tc_id.startswith("draft_")):
                decision, reason = (
                    "ask",
                    "Confirm saving this draft copy without overwrite.",
                )
            if decision == "ask":
                # Avoid asking the user to approve a draft we already know cannot be saved.
                # The write handler rechecks the exact ref after approval.
                if (tc_name == 'fs_write' and tc_args.get('action') == 'save_candidate'
                        and isinstance(tc_args.get('candidate_ref'), str)):
                    try:
                        checked_candidate(self, thread.project_id, tc_args['candidate_ref'])
                    except ToolError as err:
                        rejected = ToolResult(call_id=tc_id, ok=False, error=str(err), data=err.data)
                        self._record_tool_result(thread, run, tc_name, rejected, pacing_note=step_pacing)
                        continue
                approval = approval_for(
                    run.id,
                    thread.id,
                    ToolCall(id=tc_id, name=tc_name, arguments=tc_args),
                    reason or f"Approval required for {tc_name}",
                    project_id=thread.project_id,
                )
                approval.interrupt_id = tc_id
                delivery.checkpoint(self, thread, run)
                if not self.store.publish_approval(approval):
                    raise Cancelled("run stopped before approval pause")
                self.store.append_event(thread.id, "run_state", {"status": "waiting_approval"}, run.id)
                return True

            # Break canonical duplicate calls across a rolling 8-turn window AND
            # break near-duplicate inline engineering Python spinning
            # (e.g. incrementing a single bound or probing one dict index per turn) without ever
            # hiding tools or blocking legitimate file-edited VSP iterations.
            is_eng_inline = False
            norm_eng_code: str | None = None
            if recent_turn_sigs is not None:
                cur_sig = _canonical_tool_sig(tc_name, tc_args)
                seen_recent = cur_sig in cur_turn_sigs or any(cur_sig in s for s in recent_turn_sigs)
                if seen_recent:
                    turn_had_dup = True
                    is_build = tc_name == "run_python" and tc_args.get("runtime") == "vsp"
                    recovery = duplicate_build_feedback(self) if is_build else {}
                    dup_res = ToolResult(
                        call_id=tc_id,
                        ok=False,
                        error=(
                            f"DUPLICATE_CALL: You recently executed `{tc_name}` with equivalent arguments "
                            "and its result is already available. Use that evidence. If the remaining work is "
                            "blocked by a missing input, report the verified results and name the blocker. "
                            "Only make another call if it can supply a specific missing result."
                        ),
                        summary=recovery.get("next_action", f"Skipped duplicate `{tc_name}` call."),
                        data={"code": "DUPLICATE_CALL", **recovery},
                    )
                    self._record_tool_result(thread, run, tc_name, dup_res, pacing_note=step_pacing)
                    continue

                is_eng_inline = (
                    recent_eng_codes is not None
                    and eng_spin_streak is not None
                    and _is_inline_engineering_call(tc_name, tc_args)
                )
                if is_eng_inline:
                    norm_eng_code = re.sub(r"\s+", " ", str(tc_args.get("code") or "")).strip()
                    # Never flag error-recovery retries (e.g. widening IPOPT bounds after ValueError) as spinning.
                    if not recent_errors:
                        max_sim = max(
                            (difflib.SequenceMatcher(None, prev_c, norm_eng_code).ratio() for prev_c in list(recent_eng_codes)[-4:]),
                            default=0.0,
                        )
                        if max_sim >= 0.86:
                            eng_spin_streak[0] += 1
                            if eng_spin_streak[0] >= 3:
                                turn_had_dup = True
                                spin_res = ToolResult(
                                    call_id=tc_id,
                                    ok=False,
                                    error=(
                                        "SPIN_DETECTED: You have run multiple nearly identical inline engineering Python "
                                        "snippets in a row without advancing the workflow. Use the evidence already returned. "
                                        "If a specific required result remains missing, retrieve or compute it in one new "
                                        "consolidated call; otherwise report the verified results and remaining blockers."
                                    ),
                                    summary="Blocked near-duplicate inline engineering Python spin.",
                                    data={"code": "SPIN_DETECTED"},
                                )
                                self._record_tool_result(thread, run, tc_name, spin_res, pacing_note=step_pacing)
                                continue
                        elif max_sim < 0.75:
                            eng_spin_streak[0] = 0
                elif eng_spin_streak is not None:
                    eng_spin_streak[0] = 0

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

            if is_eng_inline and norm_eng_code and recent_eng_codes is not None and result.ok:
                recent_eng_codes.append(norm_eng_code)

            # Workspace file mutations (`fs_write` or explicit file writes) invalidate prior-turn
            # duplicate signatures so `[fs_write(edit, "/work/build.py"), run_python(script_path="/work/build.py")]`
            # iterations work cleanly. Pure ledger updates from repeated inline `al.screen(save=True)` do NOT
            # clear duplicate detection.
            if recent_turn_sigs is not None and result.ok:
                mutated_fs = tc_name == "fs_write" or (
                    isinstance(result.data, dict) and bool(result.data.get("files_written"))
                )
                if mutated_fs:
                    recent_turn_sigs.clear()

            # Check pinned OpenVSP parameter drift after 3D CAD modeling
            if self._maybe_pause_for_pinned_drift(
                thread, run, tc_id, tc_name, tc_args, result, ui_context
            ):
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

            self._record_tool_result(
                thread,
                run,
                tc_name,
                result,
                reflection_hint=hint,
                pacing_note=step_pacing,
            )
            if self._check_browser_disconnect(thread, run, result):
                return True

        if recent_turn_sigs is not None and cur_turn_sigs:
            recent_turn_sigs.append(cur_turn_sigs)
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
        pacing_note: str | None = None,
        orphan_as_user: bool = False,
    ) -> None:
        compact_text = _compact_tool_payload(
            result,
            reflection_hint=reflection_hint,
            pacing_note=pacing_note,
        )
        art_ref = _extract_artifact_ref(result.data)
        if orphan_as_user:
            # Legacy pre-v5 paused approval: no matching assistant.tool_calls exists in a3_messages.
            self.store.append_message(
                thread.id,
                "user",
                f"Earlier pending tool `{tool_name}` completed after user decision:\n{compact_text}",
                run_id=run.id,
                artifact_ref=art_ref,
                ok=result.ok,
                metadata={"legacy_approval_resume": True, "tool_name": tool_name, "summary": result.summary[:300]},
            )
        else:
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
