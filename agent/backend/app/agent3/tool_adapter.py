"""Bridge typed tool registry calls to LangChain ToolNode."""
from __future__ import annotations

import json
import threading
from typing import Any

from langchain_core.tools import StructuredTool

from app.agent3.model_tools import resolve_call
from app.agent3.models import ToolCall
from app.agent3.run_audit import result_markers, tool_event
from app.agent3.tools import exposed_name
from app.agent3.workspace_save_guard import SAVE_TOOL, WorkspaceSaveGuard

_BLOCKED_BUDGET_FIELDS = {
    "solver_launches": 0,
    "solver_usage_verified": True,
    "analysis_launches": 0,
    "analysis_usage_verified": True,
    "python_executions": 0,
    "python_usage_verified": True,
    "effect_state": "no_change",
}


_STATIC_LOOKUP_TOOLS = frozenset({
    "python_api",
    "skill.load",
    "tool_contract",
    "artifact_get",
    "design_candidate_inspect",
})


class BreakerState:
    """Shared per-run idempotent result cache and minimal identical-failure / lookup-loop guard."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.repeat_failures: dict[str, tuple[int, str]] = {}
        self.python_code_runs: dict[tuple[str, str, str], tuple[str, bool, str, str, str, dict[str, Any]]] = {}
        self.python_code_produced: dict[tuple[str, str], set[str]] = {}
        self.analyze_successes: dict[str, tuple[str, dict[str, Any]]] = {}
        self.edit_successes: dict[str, tuple[str, dict[str, Any], bool]] = {}
        self.ledger_mutation_successes: dict[str, tuple[str, dict[str, Any]]] = {}
        self.static_lookup_counts: dict[str, int] = {}
        self.cache_hit_counts: dict[str, int] = {}
        self.vspkit_api_queries: int = 0
        self.vspkit_all_bundled: bool = False


def _tool_from_spec(spec: Any, registry: Any, thread_id: str, lock: Any = None, active: Any = None,
                    save_guard: WorkspaceSaveGuard | None = None, image_block: Any = None, vision_enabled: bool | None = None,
                    permission: Any = None, breaker: BreakerState | None = None) -> StructuredTool:
    """Expose one registry tool to LangChain; the registry still enforces effects."""

    from app.agent3.tools import ToolError

    def dispatch(call: ToolCall) -> Any:
        if active is not None and not active():
            from app.compute.host import Cancelled
            raise Cancelled("Agent run no longer owns tool dispatch")
        if permission is not None and permission(call.name) == "deny":
            raise ToolError("该类操作已被项目权限策略禁止。", code="PERMISSION_DENIED")
        actual_spec = registry.get(call.name)
        if save_guard is not None and actual_spec.effect in {"write", "execute", "artifact", "network"}:
            blocked = save_guard.blocked_result(call.id)
            if blocked is not None:
                tool_event("dispatch_blocked", reason="workspace_save_unconfirmed")
                return blocked
        tool_event("registry_entered")
        result = registry.execute(call, thread_id)
        tool_event("registry_returned", ok=result.ok, **result_markers(result.data))
        if save_guard is not None and call.name == SAVE_TOOL and result.ok is False:
            save_guard.observe(result.data)
        return result

    def execute(call: ToolCall) -> Any:
        # Include artifact-producing tools: candidate creation can archive into
        # the workspace. Keep the evidence check under the same lock as dispatch.
        actual_spec = registry.get(call.name)
        try:
            if lock is not None and actual_spec.effect in {"write", "execute", "artifact", "network"}:
                with lock:
                    return dispatch(call)
            return dispatch(call)
        except Exception as err:
            from app.compute.host import Cancelled
            if isinstance(err, (ToolError, Cancelled)) or actual_spec.effect == "read":
                raise
            # Never allow ToolRetryMiddleware to replay non-read actions (e.g. vsp_render).
            raise RuntimeError(f"NON_READ_NO_RETRY: {err}") from err

    if vision_enabled is None:
        from app.models.capabilities import capabilities
        vision_enabled = capabilities('')['vision']

    st = breaker if breaker is not None else BreakerState()
    repeat_lock = st.lock
    repeat_failures = st.repeat_failures
    python_code_runs = st.python_code_runs
    analyze_successes = st.analyze_successes
    edit_successes = st.edit_successes
    ledger_mutation_successes = st.ledger_mutation_successes

    def run(**kwargs: Any) -> tuple[Any, dict[str, Any]]:
        from app.agent3.models import ToolResult
        raw_call = ToolCall(name=spec.name, arguments=kwargs)
        resolved_call: ToolCall | None = None
        resolve_error: ToolError | None = None
        try:
            resolved_call = resolve_call(registry, raw_call)
        except ToolError as error:
            resolve_error = error
        call = resolved_call if resolved_call is not None else raw_call
        canon_name = call.name
        canon_args = call.arguments
        sig = f"{canon_name}:{json.dumps(canon_args, sort_keys=True, ensure_ascii=False, default=str)}"
        py_key: tuple[str, str, str] | None = None
        py_code_sig: tuple[str, str] | None = None
        if canon_name == "vsp_python":
            snap_ref = str(canon_args.get("snapshot_ref") or "blank")
            # Never cache against mutable "live" tab state.
            if snap_ref != "live":
                render_sig = json.dumps(
                    {"r": canon_args.get("render"), "ro": canon_args.get("render_options")},
                    sort_keys=True,
                    ensure_ascii=False,
                    default=str,
                )
                if isinstance(canon_args.get("code"), str) and canon_args.get("edits") is None:
                    norm_code = canon_args["code"].strip()
                    py_key = (snap_ref, f"code:{render_sig}", norm_code)
                    py_code_sig = (f"code:{render_sig}", norm_code)
                elif isinstance(canon_args.get("script_ref"), str) and canon_args.get("code") is None:
                    edits_sig = json.dumps(canon_args.get("edits") or [], sort_keys=True, ensure_ascii=False, default=str)
                    py_key = (snap_ref, f"patch:{render_sig}", f"{canon_args['script_ref']}:{edits_sig}")
        ledger_mut_key = None
        if canon_name.startswith("ledger_") and canon_name not in {"ledger_get", "ledger_compare_nodes"}:
            norm_ledger = {k: v for k, v in canon_args.items() if k != "version"}
            ledger_mut_key = f"{canon_name}:{json.dumps(norm_ledger, sort_keys=True, ensure_ascii=False, default=str)}"
        edit_mut_key = None
        if canon_name == "vsp_edit":
            norm_edit = {k: v for k, v in canon_args.items() if k not in {"label", "decision_note"}}
            edit_mut_key = f"vsp_edit:{json.dumps(norm_edit, sort_keys=True, ensure_ascii=False, default=str)}"

        static_reserved = False
        static_lookup_hits = 0
        py_self_chained = False
        with repeat_lock:
            prior_count, prior_err = repeat_failures.get(sig, (0, ""))
            py_prior = python_code_runs.get(py_key) if py_key else None
            if py_prior is None and py_code_sig is not None:
                produced = st.python_code_produced.get(py_code_sig)
                if produced and snap_ref in produced:
                    py_self_chained = True
            an_prior = analyze_successes.get(sig) if canon_name == "vsp_analyze" else None
            edit_prior = edit_successes.get(edit_mut_key) if edit_mut_key else None
            ledger_prior = ledger_mutation_successes.get(ledger_mut_key) if ledger_mut_key else None
            if canon_name in _STATIC_LOOKUP_TOOLS and resolve_error is None and prior_count < 3:
                static_lookup_hits = st.static_lookup_counts.get(sig, 0)
                st.static_lookup_counts[sig] = static_lookup_hits + 1
                static_reserved = static_lookup_hits == 0

        if static_lookup_hits >= 2:
            extra_hint = (
                " Pass query='' once if you need all vspkit helpers, or proceed directly to vsp_python."
                if canon_name == "python_api"
                else (
                    " Use available_keys/did_you_mean/content already returned, or change query/range."
                    if canon_name == "artifact_get"
                    else " Use the data already in context and proceed to modeling/rendering/analysis."
                )
            )
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_LOOKUP_LOOP (call #{static_lookup_hits + 1}): Identical {canon_name} lookup "
                    f"was already returned earlier in this conversation.{extra_hint}"
                ),
                data={
                    **_BLOCKED_BUDGET_FIELDS,
                    "code": "DUPLICATE_LOOKUP_LOOP",
                    "attempt": static_lookup_hits + 1,
                    "next_action": f"Stop repeating this identical {canon_name} call.{extra_hint}",
                },
            )
        elif static_lookup_hits == 1:
            reuse_hint = (
                "Do NOT repeat this identical artifact read — use the content/keys already returned above, or change query/range."
                if canon_name == "artifact_get"
                else (
                    "Do NOT repeat this identical lookup — the full data is already in your conversation context above. "
                    "Proceed directly to vsp_python / vsp_render / vsp_analyze."
                )
            )
            result = ToolResult(
                call_id=call.id,
                ok=True,
                summary=f"Already returned this exact {canon_name} lookup earlier in this conversation (reused with zero budget cost).",
                data={
                    **_BLOCKED_BUDGET_FIELDS,
                    "reused": True,
                    "cache_hit": True,
                    "next_action": reuse_hint,
                },
            )
        elif ledger_prior is not None:
            l_hit_key = f"ledger:{ledger_mut_key}"
            with repeat_lock:
                hits = st.cache_hit_counts.get(l_hit_key, 0) + 1
                st.cache_hit_counts[l_hit_key] = hits
            cached_summary, cached_data = ledger_prior
            if hits >= 2:
                result = ToolResult(
                    call_id=call.id,
                    ok=False,
                    error=(
                        f"DUPLICATE_CALL_LOOP (repeat #{hits}): Identical {canon_name} mutation was already persisted. "
                        "Stop resubmitting it and move to the next step."
                    ),
                    data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_CALL_LOOP", "attempt": hits},
                )
            else:
                result = ToolResult(
                    call_id=call.id,
                    ok=True,
                    summary=f"Reused persisted ledger state ({cached_summary or 'identical mutation already applied'}).",
                    data={
                        **cached_data,
                        **_BLOCKED_BUDGET_FIELDS,
                        "reused": True,
                        "cache_hit": True,
                    },
                )
        elif edit_prior is not None:
            e_hit_key = f"edit:{edit_mut_key}"
            with repeat_lock:
                hits = st.cache_hit_counts.get(e_hit_key, 0) + 1
                st.cache_hit_counts[e_hit_key] = hits
            ed_summary, ed_data, ed_noop = edit_prior
            if ed_noop or hits >= 2:
                result = ToolResult(
                    call_id=call.id,
                    ok=False,
                    error=(
                        f"DUPLICATE_CALL_LOOP (repeat #{hits}): Identical vsp_edit call already ran "
                        f"({ed_summary or 'no change'}). Stop resubmitting identical values — change the target "
                        "parameter values, use vsp_python(script_ref=..., edits=[...]), or proceed to vsp_render / "
                        "vsp_analyze / design_ledger / workspace(action='save_candidate')."
                    ),
                    data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_CALL_LOOP", "attempt": hits},
                )
            else:
                result = ToolResult(
                    call_id=call.id,
                    ok=True,
                    summary=f"Reused existing vsp_edit result ({ed_summary or 'identical edit already applied'}).",
                    data={**ed_data, **_BLOCKED_BUDGET_FIELDS, "reused": True, "cache_hit": True},
                )
        elif an_prior is not None:
            with repeat_lock:
                hits = st.cache_hit_counts.get(sig, 0) + 1
                st.cache_hit_counts[sig] = hits
            an_summary, an_data = an_prior
            if hits >= 2:
                result = ToolResult(
                    call_id=call.id,
                    ok=False,
                    error=(
                        f"DUPLICATE_CALL_LOOP (repeat #{hits}): Identical vsp_analyze call already succeeded and its results "
                        "are already in your context. Proceed to design_ledger / workspace save_candidate or change parameters."
                    ),
                    data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_CALL_LOOP", "attempt": hits},
                )
            else:
                reuse_note = (
                    "Reused cached analysis result with zero budget cost. "
                    "Use the cached evidence_map / evidence / digest above directly."
                )
                prior_next = str(an_data.get("next_action") or "").strip()
                combined_next = f"{prior_next} | {reuse_note}" if prior_next else reuse_note
                result = ToolResult(
                    call_id=call.id,
                    ok=True,
                    summary=f"Reused cached vsp_analyze result ({an_summary or 'identical solver run already succeeded'}).",
                    data={
                        **an_data,
                        **_BLOCKED_BUDGET_FIELDS,
                        "reused": True,
                        "cache_hit": True,
                        "next_action": combined_next,
                    },
                )
        elif py_self_chained:
            sc_hit_key = f"py_self:{py_code_sig}"
            with repeat_lock:
                hits = st.cache_hit_counts.get(sc_hit_key, 1) + 1
                st.cache_hit_counts[sc_hit_key] = hits
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_CALL_LOOP (self-chain repeat #{hits}): This exact vsp_python script already "
                    f"produced snapshot_ref='{snap_ref}'. Do NOT re-run the same script on its own output — "
                    f"modify the script, use vsp_edit, or advance with vsp_analyze / vsp_render / workspace(action='save_candidate', candidate_ref='{snap_ref}')."
                ),
                data={
                    **_BLOCKED_BUDGET_FIELDS,
                    "code": "DUPLICATE_CALL_LOOP",
                    "attempt": hits,
                    "self_chained": True,
                    "candidate_ref": snap_ref,
                    "next_action": (
                        f"Stop re-running the identical script on its own output '{snap_ref}'. "
                        "Change the code, inspect the model/warnings, or advance to vsp_analyze / vsp_render / workspace save_candidate."
                    ),
                },
            )
        elif py_prior is not None:
            py_hit_key = f"py:{py_key}"
            with repeat_lock:
                hits = st.cache_hit_counts.get(py_hit_key, 0) + 1
                st.cache_hit_counts[py_hit_key] = hits
            prior_cand, prior_changed, prior_stdout, prior_ev_ref, prior_script_ref, prior_render_extras = py_prior
            if hits >= 2:
                result = ToolResult(
                    call_id=call.id,
                    ok=False,
                    error=(
                        f"DUPLICATE_CALL_LOOP (repeat #{hits}): Identical vsp_python script already succeeded and produced "
                        f"candidate_ref='{prior_cand}'. Do NOT resubmit the same script — proceed to vsp_render, vsp_analyze, "
                        f"design_ledger, or workspace(action='save_candidate', candidate_ref='{prior_cand}'), "
                        "or modify the code / snapshot_ref."
                    ),
                    data={
                        **_BLOCKED_BUDGET_FIELDS,
                        "code": "DUPLICATE_CALL_LOOP",
                        "attempt": hits,
                        "candidate_ref": prior_cand,
                        "next_action": (
                            f"Stop resubmitting this identical script. Advance using candidate_ref='{prior_cand}' "
                            "(vsp_render / vsp_analyze / design_ledger / workspace save_candidate) or pass different edits."
                        ),
                    },
                )
            else:
                state_note = (
                    "created a modified model candidate"
                    if prior_changed
                    else "kept the model bytes unchanged"
                )
                result = ToolResult(
                    call_id=call.id,
                    ok=True,
                    summary=(
                        f"Reused existing vsp_python candidate_ref='{prior_cand}' "
                        f"(identical script already ran on this snapshot and {state_note})."
                    ),
                    data={
                        **_BLOCKED_BUDGET_FIELDS,
                        "reused": True,
                        "cache_hit": True,
                        "candidate_ref": prior_cand,
                        **({"script_ref": prior_script_ref} if prior_script_ref else {}),
                        **prior_render_extras,
                        "snapshot_changed": prior_changed,
                        "snapshot_unchanged": not prior_changed,
                        **({"stdout": prior_stdout} if prior_stdout else {}),
                        **({"evidence_artifact_ref": prior_ev_ref} if prior_ev_ref else {}),
                        "next_action": (
                            f"Proceed directly with candidate_ref='{prior_cand}' using vsp_render, vsp_analyze, "
                            f"vsp_edit, or workspace(action='save_candidate') without re-running the identical script."
                        ),
                    },
                )
        elif prior_count >= 3:
            new_count = prior_count + 1
            with repeat_lock:
                repeat_failures[sig] = (new_count, prior_err)
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"REPEATED_FAILURE_BLOCKED (attempt #{new_count}): Identical {spec.name} call is blocked "
                    f"after {prior_count} identical failures ({prior_err[:240]}). "
                    "Change the arguments or fix the root cause before retrying."
                ),
                data={
                    **_BLOCKED_BUDGET_FIELDS,
                    "code": "REPEATED_FAILURE_BLOCKED",
                    "attempt": new_count,
                    "prior_error": prior_err[:300],
                },
            )
        else:
            if resolve_error is not None:
                result = ToolResult(call_id=call.id, ok=False, error=str(resolve_error), data=resolve_error.data)
            else:
                try:
                    result = execute(call)
                except ToolError as error:
                    result = ToolResult(call_id=call.id, ok=False, error=str(error), data=error.data)
            with repeat_lock:
                if result.ok:
                    repeat_failures.pop(sig, None)
                    if canon_name in _STATIC_LOOKUP_TOOLS:
                        if (
                            canon_name == "artifact_get"
                            and isinstance(result.data, dict)
                            and result.data.get("query_available") is False
                        ):
                            # Fast-break: repeating a known-missing JSON path is blocked on the very next try.
                            st.static_lookup_counts[sig] = max(st.static_lookup_counts.get(sig, 1), 2)
                        else:
                            st.static_lookup_counts[sig] = max(1, st.static_lookup_counts.get(sig, 0))
                        if canon_name == "python_api" and canon_args.get("module") == "vspkit":
                            if not str(canon_args.get("query") or "").strip():
                                st.vspkit_all_bundled = True
                            else:
                                st.vspkit_api_queries += 1
                                if st.vspkit_api_queries >= 3 and not st.vspkit_all_bundled and isinstance(result.data, dict):
                                    from app.agent3.design.python_api import (
                                        all_vspkit_signatures,
                                    )

                                    st.vspkit_all_bundled = True
                                    result = result.model_copy(update={
                                        "data": {
                                            **result.data,
                                            "all_vspkit_signatures": all_vspkit_signatures(),
                                            "next_action": (
                                                "All exported vspkit signatures are now provided above. "
                                                "Do not keep querying python_api one helper at a time — "
                                                "proceed directly to vsp_python (AST preflight checks all kwargs in <3 ms)."
                                            ),
                                        }
                                    })
                    if spec.name == "vsp_analyze":
                        is_partial = isinstance(result.data, dict) and bool(result.data.get("partial"))
                        if not is_partial:
                            cached_payload = dict(result.data) if isinstance(result.data, dict) else {}
                            analyze_successes[sig] = (str(result.summary or ""), cached_payload)
                    if py_key and isinstance(result.data, dict) and result.data.get("candidate_ref"):
                        cand_ref = str(result.data["candidate_ref"])
                        snap_changed = (
                            result.data.get("snapshot_unchanged") is not True
                            and result.data.get("changed") is not False
                            and result.data.get("effect_state") != "no_change"
                            and cand_ref != str(canon_args.get("snapshot_ref") or "")
                        )
                        stdout_snip = str(result.data.get("stdout") or "")[:400]
                        ev_desc = result.data.get("python_evidence")
                        ev_ref = str(ev_desc["artifact_ref"]) if isinstance(ev_desc, dict) and ev_desc.get("artifact_ref") else ""
                        s_ref = str(result.data.get("script_ref") or "")
                        render_extras = {
                            k: result.data[k]
                            for k in (
                                "view_image",
                                "model_identity",
                                "render_summary",
                                "geometry_audit",
                                "seam_audit",
                                "mesh_quality",
                                "slice_audit",
                                "blueprint_diff",
                            )
                            if result.data.get(k) is not None
                        }
                        python_code_runs[py_key] = (cand_ref, snap_changed, stdout_snip, ev_ref, s_ref, render_extras)
                        if py_code_sig is not None:
                            st.python_code_produced.setdefault(py_code_sig, set()).add(cand_ref)
                    if edit_mut_key and isinstance(result.data, dict):
                        ed_noop = (
                            result.data.get("effect_state") == "no_change"
                            or "already had the requested values" in str(result.summary or "").lower()
                        )
                        edit_successes[edit_mut_key] = (str(result.summary or ""), dict(result.data), ed_noop)
                    if spec.name in {"vsp_edit", "vsp_python", "vsp_analyze"}:
                        ledger_mutation_successes.clear()
                        for k in [key for key in st.cache_hit_counts if key.startswith("ledger:")]:
                            st.cache_hit_counts.pop(k, None)
                    if ledger_mut_key:
                        cached_ledger = dict(result.data) if isinstance(result.data, dict) else {}
                        ledger_mutation_successes.clear()
                        for k in [key for key in st.cache_hit_counts if key.startswith("ledger:")]:
                            st.cache_hit_counts.pop(k, None)
                        ledger_mutation_successes[ledger_mut_key] = (str(result.summary or ""), cached_ledger)
                    actual_spec = registry.get(call.name)
                    if actual_spec is not None and actual_spec.effect in {"write", "artifact", "execute"}:
                        repeat_failures.clear()
                else:
                    if static_reserved:
                        cur_static = st.static_lookup_counts.get(sig, 0)
                        if cur_static <= 1:
                            st.static_lookup_counts.pop(sig, None)
                        else:
                            st.static_lookup_counts[sig] = cur_static - 1
                    new_count = prior_count + 1
                    err_text = str(result.error or "failed")
                    repeat_failures[sig] = (new_count, err_text)
                    if new_count == 3:
                        result = result.model_copy(update={
                            "error": err_text + " [3rd identical failure: change arguments or fix the root cause before retrying, or the next identical call will be blocked.]"
                        })
        # The model must see the result, not only the summary: skill scripts and
        # parameter reads return their values in `data`. Keep it compact; the full
        # payload is still on the artifact for the UI and the audit trail.
        payload: dict[str, Any] = {"ok": result.ok, "summary": result.summary or result.error, "warnings": result.error}
        if result.data is not None:
            if (
                call.name == "vsp_render"
                and result.ok
                and isinstance(result.data, dict)
                and not (image_block is not None and vision_enabled)
            ):
                is_sil = bool((call.arguments.get("annotations") or {}).get("silhouette_view"))
                extra_clause = (
                    " This silhouette artifact can be used for reference visual_diff if requested."
                    if is_sil
                    else " Do NOT pass view_image artifact_ref to knowledge(action='vision')."
                )
                payload["data"] = {
                    **result.data,
                    "next_action": (
                        "Direct image attachment is disabled for this text-only model; use geometry_audit above "
                        f"to check symmetry/connectivity/bounds.{extra_clause}"
                    ),
                }
            else:
                payload["data"] = result.data
        from app.agent3.tool_output import (
            MAX_DOC_TOOL_MESSAGE_BYTES,
            MAX_TOOL_MESSAGE_BYTES,
            is_document_response,
            project_output,
        )
        limit = MAX_DOC_TOOL_MESSAGE_BYTES if is_document_response(call.name, call.arguments or {}) else MAX_TOOL_MESSAGE_BYTES
        content, truncated = project_output(payload, limit=limit)
        artifact = {"tool": call.name, "call_id": call.id, "data": result.data,
                    "duration_ms": result.duration_ms, "evidence_id": result.evidence_id, "ok": result.ok,
                    "model_output_truncated": truncated}
        # Vision images are injected by AgentContextMiddleware on the trailing non-persisted
        # HumanMessage so historical ToolMessages remain immutable plain text (preserving KV
        # prefix cache and strict OpenAI Chat Completions role='tool' compatibility).
        return content, artifact

    return StructuredTool.from_function(
        func=run,
        name=exposed_name(spec.name),
        description=spec.description,
        args_schema=spec.parameters or {"type": "object", "additionalProperties": False},
        response_format="content_and_artifact",
    )
