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

_BLOCKED_BUDGET_FIELDS = {"solver_launches": 0, "solver_usage_verified": True, "effect_state": "no_change"}


class BreakerState:
    """Shared per-run circuit-breaker state across all tools bound to one LangGraph run."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.repeat_failures: dict[str, tuple[int, str]] = {}
        self.python_code_runs: dict[tuple[str, str], tuple[str, int, bool, str]] = {}
        self.python_evidence_refs: dict[tuple[str, str], str] = {}
        self.noop_edit_runs: dict[str, int] = {}
        self.noop_edit_by_cand: dict[str, int] = {}
        self.analyze_successes: dict[str, tuple[int, str, dict[str, Any]]] = {}
        self.sweep_churn_runs: dict[str, int] = {}
        self.inspect_successes: dict[str, int] = {}
        self.ledger_read_successes: dict[str, int] = {}
        self.artifact_reads: dict[str, int] = {}
        self.artifact_slice_reads: dict[str, int] = {}
        self.missing_artifact_failures: dict[str, int] = {}
        self.ledger_mutation_successes: dict[str, int] = {}
        self.python_api_reads: dict[str, int] = {}
        self.total_python_api_reads: int = 0
        self.consecutive_py_failures: int = 0
        self.consecutive_py_calls: int = 0
        self.last_py_error: str = ""
        self.py_error_counts: dict[str, int] = {}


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
    noop_edit_runs = st.noop_edit_runs
    noop_edit_by_cand = st.noop_edit_by_cand
    analyze_successes = st.analyze_successes
    sweep_churn_runs = st.sweep_churn_runs
    inspect_successes = st.inspect_successes
    ledger_read_successes = st.ledger_read_successes
    artifact_reads = st.artifact_reads
    missing_artifact_failures = st.missing_artifact_failures
    ledger_mutation_successes = st.ledger_mutation_successes
    python_api_reads = st.python_api_reads
    py_error_counts = st.py_error_counts

    def _normalize_py_error(err_text: str) -> str:
        head = err_text.split(" [", 1)[0].strip()
        return " ".join(head.split())[:180]

    def _sweep_churn_key(tool_name: str, kw: dict[str, Any]) -> str | None:
        if tool_name != "vsp_analyze":
            return None
        analyses = kw.get("analyses")
        opts = kw.get("options") if isinstance(kw.get("options"), dict) else {}
        is_sweep = (
            (isinstance(analyses, list) and analyses == ["vspaero_sweep"])
            or (analyses is None and opts.get("analysis") == "vspaero_sweep")
        )
        if not is_sweep:
            return None
        snap = str(kw.get("snapshot_ref") or "")
        bopts = (kw.get("batch_options") or {}).get("vspaero_sweep") if isinstance(kw.get("batch_options"), dict) else None
        src = bopts if isinstance(bopts, dict) else opts
        settings = src.get("settings") if isinstance(src.get("settings"), dict) else {}
        cond = src.get("conditions") if isinstance(src.get("conditions"), dict) else {}
        flow_sig = {
            k: settings.get(k)
            for k in ("Vinf", "MachStart", "Mach", "Rho", "Xcg", "Sref", "GeomSet", "ThinGeomSet")
            if k in settings
        }
        flow_sig["a0"] = cond.get("alpha_start_deg")
        flow_sig["a1"] = cond.get("alpha_end_deg")
        return f"{snap}:{json.dumps(flow_sig, sort_keys=True, default=str)}"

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
        py_code = canon_args.get("code").strip() if canon_name == "vsp_python" and isinstance(canon_args.get("code"), str) else None
        py_key = (str(canon_args.get("snapshot_ref") or ""), py_code) if py_code else None
        art_ref = (
            str(canon_args.get("artifact_ref"))
            if canon_name == "artifact_get" and canon_args.get("artifact_ref")
            else None
        )
        art_slice_key = None
        if art_ref:
            raw_rng = canon_args.get("range")
            q_str = str(canon_args.get("query") or "")
            if isinstance(raw_rng, dict):
                r_start = raw_rng.get("start", 0)
                r_len = raw_rng.get("length", 2000)
                art_slice_key = f"{art_ref}:{q_str}:{r_start}:{r_len}"
            else:
                art_slice_key = f"{art_ref}:{q_str}:default"
        py_api_key = (
            f"{str(canon_args.get('module') or 'vspkit').strip().lower()}:{str(canon_args.get('query') or '').strip().lower()}"
            if canon_name == "python_api"
            else None
        )
        ledger_mut_key = None
        ledger_read_key = None
        if canon_name.startswith("ledger_"):
            if canon_name == "ledger_get":
                ledger_read_key = "design_ledger:get"
            elif canon_name != "ledger_compare_nodes":
                norm_ledger = {k: v for k, v in canon_args.items() if k != "version"}
                ledger_mut_key = f"{canon_name}:{json.dumps(norm_ledger, sort_keys=True, ensure_ascii=False, default=str)}"
        edit_sem_key = None
        edit_cand_ref = None
        if canon_name == "vsp_edit":
            edit_cand_ref = str(canon_args.get("candidate_ref") or "")
            edit_sem_key = (
                f"vsp_edit:{edit_cand_ref}:"
                f"{json.dumps(canon_args.get('operations'), sort_keys=True, ensure_ascii=False, default=str)}"
            )
        churn_key = _sweep_churn_key(canon_name, canon_args)
        with repeat_lock:
            prior_count, prior_err = repeat_failures.get(sig, (0, ""))
            py_prior = python_code_runs.get(py_key) if py_key else None
            noop_edit_hits = noop_edit_runs.get(edit_sem_key, 0) if edit_sem_key else 0
            noop_cand_hits = noop_edit_by_cand.get(edit_cand_ref, 0) if edit_cand_ref else 0
            an_prior = analyze_successes.get(sig) if canon_name == "vsp_analyze" else None
            churn_hits = sweep_churn_runs.get(churn_key, 0) if churn_key else 0
            ledger_mut_hits = ledger_mutation_successes.get(ledger_mut_key, 0) if ledger_mut_key else 0
            ledger_read_hits = ledger_read_successes.get(ledger_read_key, 0) if ledger_read_key else 0
            # Only frozen candidate snapshots and static contracts are immutable (model_ref is mutable live state).
            is_immutable_inspect = canon_name in {"design_candidate_inspect", "tool_contract"}
            inspect_hits = inspect_successes.get(sig, 0) if is_immutable_inspect else 0
            art_hits = artifact_reads.get(art_ref, 0) if art_ref else 0
            art_slice_hits = st.artifact_slice_reads.get(art_slice_key, 0) if art_slice_key else 0
            missing_art_hits = missing_artifact_failures.get(art_ref, 0) if art_ref else 0
            py_api_hits = python_api_reads.get(py_api_key, 0) if py_api_key else 0
            py_api_total = st.total_python_api_reads if py_api_key else 0
            py_streak = st.consecutive_py_failures if canon_name == "vsp_python" else 0
            py_call_streak = st.consecutive_py_calls if canon_name == "vsp_python" else 0
            py_last_err = st.last_py_error if canon_name == "vsp_python" else ""
            py_same_err_hits = (
                py_error_counts.get(_normalize_py_error(py_last_err), 0)
                if canon_name == "vsp_python" and py_last_err
                else 0
            )
        if py_same_err_hits >= 6:
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"REPEATED_PYTHON_ERROR_BLOCKED ({py_same_err_hits} failures with identical cause: {py_last_err[:180]}): "
                    "STOP resubmitting scripts that hit this same exception. Inspect the exact function signature/example "
                    "with vsp_inspect(action='python_api', query=...), switch to vsp_edit, or report the blocker honestly."
                ),
                data={
                    **_BLOCKED_BUDGET_FIELDS,
                    "code": "REPEATED_PYTHON_ERROR_BLOCKED",
                    "same_error_count": py_same_err_hits,
                    "prior_error": py_last_err[:240],
                },
            )
        elif py_streak >= 4:
            with repeat_lock:
                st.consecutive_py_failures = 1
            same_note = (
                f" This exact error has occurred {py_same_err_hits} times — change the argument types/structure, not labels or comments."
                if py_same_err_hits >= 3
                else ""
            )
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"TEMPORARY_PYTHON_COOLDOWN ({py_streak} consecutive vsp_python failures; last: {py_last_err[:160]}): "
                    "Pause and verify the exact API signature via vsp_inspect(action='python_api', query=...) if needed, "
                    "fix the root cause in your script, and resubmit your corrected vsp_python code (your next distinct script WILL run)."
                    + same_note
                ),
                data={
                    **_BLOCKED_BUDGET_FIELDS,
                    "code": "TEMPORARY_PYTHON_COOLDOWN",
                    "consecutive_failures": py_streak,
                    "same_error_count": py_same_err_hits,
                    "prior_error": py_last_err[:240],
                },
            )
        elif py_call_streak >= 8:
            with repeat_lock:
                st.consecutive_py_calls = 4
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"PYTHON_ITERATION_COOLDOWN ({py_call_streak} consecutive vsp_python runs without rendering, "
                    "inspecting, editing, or analyzing): STOP appending debug print lines or micro-tweaking full "
                    "build scripts in a loop. Inspect your latest candidate with vsp_render or vsp_inspect, or "
                    "proceed immediately to vsp_analyze."
                ),
                data={
                    **_BLOCKED_BUDGET_FIELDS,
                    "python_executions": 0,
                    "python_usage_verified": True,
                    "code": "PYTHON_ITERATION_COOLDOWN",
                    "consecutive_python_calls": py_call_streak,
                },
            )
        elif missing_art_hits >= 2:
            with repeat_lock:
                missing_artifact_failures[art_ref] = missing_art_hits + 1
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"MISSING_ARTIFACT_BLOCKED (attempt #{missing_art_hits + 1}): artifact_ref='{art_ref}' "
                    "does NOT exist in this project. STOP retrying with different query/range offsets! "
                    "Project ledger results (tradeoff, airfoil kulfan_parameters, buildup) come directly from "
                    "design_ledger(action='get'), not artifact_get. Only pass artifact_ref values explicitly returned by vsp_analyze or vsp_python."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "MISSING_ARTIFACT_BLOCKED", "artifact_ref": art_ref},
            )
        elif py_api_key is not None and (py_api_hits >= 1 or py_api_total >= 12):
            if py_api_hits >= 1:
                with repeat_lock:
                    python_api_reads[py_api_key] = py_api_hits + 1
            reason = (
                f"DUPLICATE_PYTHON_API_BLOCKED (query '{py_api_key}' already read {py_api_hits} time(s)): "
                if py_api_hits >= 1
                else f"PYTHON_API_BUDGET_REACHED ({py_api_total} python_api queries already completed in this run; tip: pass comma-separated queries like 'add_pod,add_wing_panels' in 1 call): "
            )
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    reason
                    + "STOP querying python_api! Use the verified signatures already in your context "
                    "and proceed immediately to vsp_python, vsp_edit, or vsp_analyze."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_PYTHON_API_BLOCKED"},
            )
        elif ledger_read_hits >= 2:
            with repeat_lock:
                ledger_read_successes[ledger_read_key] = ledger_read_hits + 1
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_INSPECT_BLOCKED (read #{ledger_read_hits + 1}): You already read the unchanged "
                    "project ledger twice with zero intervening mutations. STOP calling design_ledger(action='get') "
                    "and proceed immediately to vsp_edit, vsp_analyze, workspace, or your response."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_INSPECT_BLOCKED"},
            )
        elif inspect_hits >= 2:
            with repeat_lock:
                inspect_successes[sig] = inspect_hits + 1
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_INSPECT_BLOCKED (read #{inspect_hits + 1}): You already ran this exact "
                    "vsp_inspect query twice with identical results. STOP re-inspecting the same target "
                    "and proceed immediately to vsp_edit, vsp_analyze, workspace, or your response."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_INSPECT_BLOCKED"},
            )
        elif art_slice_hits >= 1 or art_hits >= 4:
            with repeat_lock:
                artifact_reads[art_ref] = art_hits + 1
                if art_slice_key and art_slice_hits >= 1:
                    st.artifact_slice_reads[art_slice_key] = art_slice_hits + 1
            reason = (
                f"DUPLICATE_ARTIFACT_READ (identical slice '{art_slice_key}' already read): "
                if art_slice_hits >= 1
                else f"DUPLICATE_ARTIFACT_READ (read #{art_hits + 1}): You already read artifact '{art_ref}' {art_hits} times. "
            )
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    reason
                    + "STOP re-reading the same artifact; use the digest/text already returned and "
                    "proceed directly to workspace(save_candidate), design_ledger, or your final report."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_ARTIFACT_READ"},
            )
        elif churn_hits >= 3:
            with repeat_lock:
                sweep_churn_runs[churn_key] = churn_hits + 1
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"SWEEP_CONVERGENCE_CHURN_BLOCKED (attempt #{churn_hits + 1}): You already ran vspaero_sweep "
                    "3 times on this snapshot at the same flight condition and alpha range (only changing wake settings). "
                    "STOP churning WakeNumIter/NumWakeNodes — persistent coarse residual is typically wing-wake impingement "
                    "on the tail or high alpha. Either narrow alpha_end_deg (e.g. 0..6 deg), align Vinf/Rho/MachStart "
                    "with parasite_drag, or proceed directly to design_ledger(action='buildup') / bind and disclose the residual grade."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "SWEEP_CONVERGENCE_CHURN_BLOCKED"},
            )
        elif ledger_mut_hits >= 1:
            with repeat_lock:
                ledger_mutation_successes[ledger_mut_key] = ledger_mut_hits + 1
            act = kwargs.get("action") or "update"
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_LEDGER_MUTATION_BLOCKED (attempt #{ledger_mut_hits + 1}): This exact "
                    f"design_ledger(action='{act}') payload already succeeded and is persisted in the ledger. "
                    "STOP repeating identical ledger mutations with incremented version numbers — "
                    "proceed directly to your next engineering step or write your final report."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_LEDGER_MUTATION_BLOCKED", "action": act},
            )
        elif an_prior is not None and an_prior[0] >= 1:
            with repeat_lock:
                cur_an = analyze_successes.get(sig) or an_prior
                an_hits, an_summary, an_data = cur_an
                analyze_successes[sig] = (an_hits + 1, an_summary, an_data)
                if an_hits == 1:
                    st.consecutive_py_calls = 0
            ev_map = an_data.get("evidence_map") if isinstance(an_data.get("evidence_map"), dict) else None
            single_ev = an_data.get("evidence") if isinstance(an_data.get("evidence"), dict) else None
            ev_hint = ""
            if ev_map:
                ev_hint = f" Cached evidence_map={json.dumps(ev_map, ensure_ascii=False)}."
            elif single_ev and single_ev.get("artifact_ref"):
                ev_hint = f" Cached evidence_ref='{single_ev['artifact_ref']}'."
            reuse_note = (
                "Use the cached evidence_map / evidence / digest above directly for design_ledger, "
                "vsp_compare, or your final report without repeating identical vsp_analyze calls."
            )
            prior_next = str(an_data.get("next_action") or "").strip()
            combined_next = f"{prior_next} | {reuse_note}" if prior_next else reuse_note
            if an_hits == 1:
                result = ToolResult(
                    call_id=call.id,
                    ok=True,
                    summary=f"Reused cached vsp_analyze result ({an_summary or 'identical solver run already succeeded'}).",
                    data={
                        **an_data,
                        **_BLOCKED_BUDGET_FIELDS,
                        "analysis_launches": 0,
                        "analysis_usage_verified": True,
                        "reused": True,
                        "cache_hit": True,
                        "next_action": combined_next,
                    },
                )
            else:
                result = ToolResult(
                    call_id=call.id,
                    ok=False,
                    error=(
                        f"DUPLICATE_ANALYSIS_SKIPPED (attempt #{an_hits + 1}): This exact vsp_analyze call already "
                        f"succeeded earlier in this run.{ev_hint} STOP repeating identical solver calls; either change "
                        "settings/snapshot_ref or proceed directly to design_ledger(action='buildup') / vsp_compare / final report."
                    ),
                    data={
                        **_BLOCKED_BUDGET_FIELDS,
                        "analysis_launches": 0,
                        "analysis_usage_verified": True,
                        "code": "DUPLICATE_ANALYSIS_SKIPPED",
                        **({"evidence_map": ev_map} if ev_map else {}),
                        **({"evidence": single_ev} if single_ev else {}),
                    },
                )
        elif noop_edit_hits >= 1 or noop_cand_hits >= 3:
            with repeat_lock:
                if edit_sem_key:
                    noop_edit_runs[edit_sem_key] = noop_edit_hits + 1
                if edit_cand_ref:
                    noop_edit_by_cand[edit_cand_ref] = noop_cand_hits + 1
            cand_hint = kwargs.get("candidate_ref") or "that candidate"
            attempt_n = max(noop_edit_hits, noop_cand_hits) + 1
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_NOOP_EDIT_BLOCKED (attempt #{attempt_n}): Candidate '{cand_hint}' already has "
                    "these exact parameter/set values (or the target parameter is derived/inactive under the "
                    "active OpenVSP driver group, e.g. wing Area derived from Span+Root_Chord+Tip_Chord). "
                    "STOP repeating no-op vsp_edit calls with different notes! Either edit the active driving "
                    f"parameters (e.g. Root_Chord/Tip_Chord/Span), or pass snapshot_ref='{cand_hint}' directly to vsp_analyze."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "DUPLICATE_NOOP_EDIT_BLOCKED"},
            )
        elif py_prior is not None and py_prior[1] >= 1:
            prior_cand, prior_hits, prior_changed, prior_stdout = py_prior
            with repeat_lock:
                python_code_runs[py_key] = (prior_cand, prior_hits + 1, prior_changed, prior_stdout)
                prior_ev_ref = st.python_evidence_refs.get(py_key, "")
            stdout_hint = (
                f" Full stdout artifact: vsp_inspect(action='artifact', artifact_ref='{prior_ev_ref}', query='stdout', range={{'start': 0, 'length': 4000}})."
                if prior_ev_ref
                else ""
            )
            state_note = (
                "created a modified model candidate"
                if prior_changed
                else "kept the model bytes unchanged"
            )
            if prior_hits == 1:
                result = ToolResult(
                    call_id=call.id,
                    ok=True,
                    summary=(
                        f"Reused existing vsp_python candidate_ref='{prior_cand}' "
                        f"(identical script already ran on this snapshot and {state_note})."
                    ),
                    data={
                        **_BLOCKED_BUDGET_FIELDS,
                        "python_executions": 0,
                        "python_usage_verified": True,
                        "reused": True,
                        "cache_hit": True,
                        "candidate_ref": prior_cand,
                        "snapshot_changed": prior_changed,
                        **({"stdout": prior_stdout} if prior_stdout else {}),
                        **({"evidence_artifact_ref": prior_ev_ref} if prior_ev_ref else {}),
                        "next_action": (
                            f"Proceed directly with candidate_ref='{prior_cand}' using vsp_render, vsp_analyze, "
                            f"vsp_edit, or workspace(action='save_candidate') without re-running the identical script.{stdout_hint}"
                        ),
                    },
                )
            else:
                result = ToolResult(
                    call_id=call.id,
                    ok=False,
                    error=(
                        f"DUPLICATE_PYTHON_SCRIPT (attempt #{prior_hits + 1}): This exact Python code already ran "
                        f"on this snapshot ({state_note}) and produced candidate_ref='{prior_cand}'. STOP re-running "
                        f"identical code; change the script or use candidate_ref='{prior_cand}' with "
                        f"vsp_render, vsp_analyze, or workspace(action='save_candidate') now.{stdout_hint}"
                    ),
                    data={
                        **_BLOCKED_BUDGET_FIELDS,
                        "python_executions": 0,
                        "python_usage_verified": True,
                        "code": "DUPLICATE_PYTHON_SCRIPT",
                        "candidate_ref": prior_cand,
                        "snapshot_changed": prior_changed,
                        **({"evidence_artifact_ref": prior_ev_ref} if prior_ev_ref else {}),
                    },
                )
        elif prior_count >= 2:
            new_count = prior_count + 1
            with repeat_lock:
                repeat_failures[sig] = (new_count, prior_err)
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"REPEATED_FAILURE_BLOCKED (attempt #{new_count}): Identical {spec.name} call is blocked "
                    f"because it already failed ({prior_err[:180]}). STOP sending the same JSON! "
                    f"Call vsp_inspect(action='contract', tool_name='{spec.name}') or change the argument keys now."
                ),
                data={**_BLOCKED_BUDGET_FIELDS, "code": "REPEATED_FAILURE_BLOCKED", "attempt": new_count, "prior_error": prior_err[:240]},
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
                if spec.name == "vsp_python":
                    st.consecutive_py_calls += 1
                if result.ok:
                    if spec.name in {
                        "vsp_render", "vsp_analyze", "vsp_edit", "vsp_inspect",
                        "vsp_compare", "design_ledger", "workspace",
                    } and canon_name != "python_api":
                        st.consecutive_py_calls = 0
                    repeat_failures.pop(sig, None)
                    if spec.name == "vsp_python":
                        st.consecutive_py_failures = 0
                        st.last_py_error = ""
                        py_error_counts.clear()
                    if spec.name == "vsp_analyze":
                        is_partial = isinstance(result.data, dict) and bool(result.data.get("partial"))
                        if not is_partial:
                            cached_payload = dict(result.data) if isinstance(result.data, dict) else {}
                            prior_n = analyze_successes[sig][0] if sig in analyze_successes else 0
                            analyze_successes[sig] = (prior_n + 1, str(result.summary or ""), cached_payload)
                        if churn_key:
                            sweep_churn_runs[churn_key] = sweep_churn_runs.get(churn_key, 0) + 1
                    if art_ref:
                        artifact_reads[art_ref] = artifact_reads.get(art_ref, 0) + 1
                        if art_slice_key:
                            st.artifact_slice_reads[art_slice_key] = st.artifact_slice_reads.get(art_slice_key, 0) + 1
                    elif py_api_key:
                        python_api_reads[py_api_key] = python_api_reads.get(py_api_key, 0) + 1
                        st.total_python_api_reads += 1
                    elif is_immutable_inspect:
                        inspect_successes[sig] = inspect_successes.get(sig, 0) + 1
                    if py_key and isinstance(result.data, dict) and result.data.get("candidate_ref"):
                        cand_ref = str(result.data["candidate_ref"])
                        snap_changed = (
                            result.data.get("snapshot_unchanged") is not True
                            and result.data.get("changed") is not False
                            and result.data.get("effect_state") != "no_change"
                            and cand_ref != str(canon_args.get("snapshot_ref") or "")
                        )
                        stdout_snip = str(result.data.get("stdout") or "")[:400]
                        python_code_runs[py_key] = (cand_ref, 1, snap_changed, stdout_snip)
                        ev_desc = result.data.get("python_evidence")
                        if isinstance(ev_desc, dict) and ev_desc.get("artifact_ref"):
                            st.python_evidence_refs[py_key] = str(ev_desc["artifact_ref"])
                    if (
                        spec.name == "vsp_edit"
                        and (
                            (
                                isinstance(result.data, dict)
                                and (
                                    result.data.get("no_change") is True
                                    or result.data.get("changed") is False
                                    or result.data.get("effect") == "no_change"
                                    or result.data.get("effect_state") == "no_change"
                                )
                            )
                            or "no new version was created" in str(result.summary or "").lower()
                        )
                    ):
                        if edit_sem_key:
                            noop_edit_runs[edit_sem_key] = noop_edit_runs.get(edit_sem_key, 0) + 1
                        if edit_cand_ref:
                            noop_edit_by_cand[edit_cand_ref] = noop_edit_by_cand.get(edit_cand_ref, 0) + 1
                    if spec.name in {"vsp_edit", "vsp_python", "vsp_analyze"}:
                        ledger_mutation_successes.clear()
                        ledger_read_successes.clear()
                    if ledger_mut_key:
                        ledger_mutation_successes[ledger_mut_key] = ledger_mutation_successes.get(ledger_mut_key, 0) + 1
                        ledger_read_successes.clear()
                    if ledger_read_key:
                        ledger_read_successes[ledger_read_key] = ledger_read_successes.get(ledger_read_key, 0) + 1
                    actual_spec = registry.get(call.name)
                    if actual_spec is not None and actual_spec.effect in {"write", "artifact", "execute"}:
                        repeat_failures.clear()
                else:
                    new_count = prior_count + 1
                    err_text = str(result.error or "failed")
                    repeat_failures[sig] = (new_count, err_text)
                    if art_ref and (
                        "ARTIFACT_NOT_FOUND" in err_text
                        or (isinstance(result.data, dict) and result.data.get("code") == "ARTIFACT_NOT_FOUND")
                    ):
                        missing_artifact_failures[art_ref] = missing_artifact_failures.get(art_ref, 0) + 1
                    if spec.name == "vsp_python":
                        st.consecutive_py_failures += 1
                        st.last_py_error = err_text
                        norm_err = _normalize_py_error(err_text)
                        py_error_counts[norm_err] = py_error_counts.get(norm_err, 0) + 1
                        if st.consecutive_py_failures == 3:
                            result = result.model_copy(update={
                                "error": err_text + " [3rd consecutive vsp_python failure: STOP guessing OpenVSP API names — call vsp_inspect(action='python_api', query=...) first, or use vsp_edit/vsp_inspect configuration_counts & adv_link_readback. Next failure will temporarily block vsp_python.]"
                            })
                    if new_count == 2:
                        result = result.model_copy(update={
                            "error": err_text + " [2nd identical failure: change arguments before retrying or next identical call will be blocked.]"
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
