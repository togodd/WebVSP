"""Bridge typed tool registry calls to LangChain ToolNode."""
from __future__ import annotations
import json
import threading
from typing import Any
from langchain_core.tools import StructuredTool
from app.agent3.models import ToolCall
from app.agent3.tools import exposed_name
from app.agent3.model_tools import resolve_call
from app.agent3.workspace_save_guard import SAVE_TOOL, WorkspaceSaveGuard
from app.agent3.run_audit import result_markers, tool_event


def _tool_from_spec(spec: Any, registry: Any, thread_id: str, lock: Any = None, active: Any = None,
                    save_guard: WorkspaceSaveGuard | None = None, image_block: Any = None, vision_enabled: bool | None = None,
                    permission: Any = None) -> StructuredTool:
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
        if lock is not None and actual_spec.effect in {"write", "execute", "artifact", "network"}:
            with lock:
                return dispatch(call)
        return dispatch(call)

    if vision_enabled is None:
        from app.models.capabilities import capabilities
        vision_enabled = capabilities('')['vision']

    repeat_lock = threading.Lock()
    repeat_failures: dict[str, tuple[int, str]] = {}
    python_code_runs: dict[str, tuple[str, int]] = {}
    noop_edit_runs: dict[str, int] = {}
    analyze_successes: dict[str, int] = {}
    sweep_churn_runs: dict[str, int] = {}
    artifact_reads: dict[str, int] = {}
    python_api_reads: dict[str, int] = {}
    total_python_api_reads = 0
    consecutive_py_failures = 0
    last_py_error = ""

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
        nonlocal consecutive_py_failures, last_py_error, total_python_api_reads
        from app.agent3.models import ToolResult
        call = ToolCall(name=spec.name, arguments=kwargs)
        sig = f"{spec.name}:{json.dumps(kwargs, sort_keys=True, ensure_ascii=False, default=str)}"
        py_code = kwargs.get("code").strip() if spec.name == "vsp_python" and isinstance(kwargs.get("code"), str) else None
        art_ref = (
            str(kwargs.get("artifact_ref"))
            if spec.name == "vsp_inspect" and kwargs.get("action") == "artifact" and kwargs.get("artifact_ref")
            else None
        )
        py_api_key = (
            f"{str(kwargs.get('module') or 'vspkit').strip().lower()}:{str(kwargs.get('query') or '').strip().lower()}"
            if (spec.name == "vsp_inspect" and kwargs.get("action") == "python_api") or spec.name == "python_api"
            else None
        )
        churn_key = _sweep_churn_key(spec.name, kwargs)
        with repeat_lock:
            prior_count, prior_err = repeat_failures.get(sig, (0, ""))
            py_prior = python_code_runs.get(py_code) if py_code else None
            noop_edit_hits = noop_edit_runs.get(sig, 0) if spec.name == "vsp_edit" else 0
            an_hits = analyze_successes.get(sig, 0) if spec.name == "vsp_analyze" else 0
            churn_hits = sweep_churn_runs.get(churn_key, 0) if churn_key else 0
            art_hits = artifact_reads.get(art_ref, 0) if art_ref else 0
            py_api_hits = python_api_reads.get(py_api_key, 0) if py_api_key else 0
            py_api_total = total_python_api_reads if py_api_key else 0
            py_streak = consecutive_py_failures if spec.name == "vsp_python" else 0
            py_last_err = last_py_error if spec.name == "vsp_python" else ""
        if py_streak >= 4:
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"REPEATED_FAILURE_BLOCKED ({py_streak} consecutive vsp_python failures; last: {py_last_err[:160]}): "
                    "STOP guessing OpenVSP Python SWIG API names! Call vsp_inspect(action='python_api', query=...) "
                    "to look up verified APIs, or use vsp_inspect(action='candidate') / existing vsp_edit receipts "
                    "(configuration_counts & adv_link_readback) and conclude your report."
                ),
                data={
                    "code": "REPEATED_FAILURE_BLOCKED",
                    "consecutive_failures": py_streak,
                    "effect_state": "no_change",
                    "prior_error": py_last_err[:240],
                },
            )
        elif py_api_key is not None and (py_api_hits >= 1 or py_api_total >= 12):
            with repeat_lock:
                python_api_reads[py_api_key] = py_api_hits + 1
                total_python_api_reads += 1
            reason = (
                f"DUPLICATE_PYTHON_API_BLOCKED (query '{py_api_key}' already read {py_api_hits} time(s)): "
                if py_api_hits >= 1
                else f"PYTHON_API_BUDGET_REACHED ({py_api_total} python_api queries already completed in this run): "
            )
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    reason
                    + "STOP querying python_api! Use the verified signatures already in your context "
                    "and proceed immediately to vsp_python, vsp_edit, or vsp_analyze."
                ),
                data={"code": "DUPLICATE_PYTHON_API_BLOCKED", "effect_state": "no_change"},
            )
        elif art_hits >= 5:
            with repeat_lock:
                artifact_reads[art_ref] = art_hits + 1
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_ARTIFACT_READ (read #{art_hits + 1}): You already read artifact '{art_ref}' "
                    "5 times. STOP reading individual fields; use the digest values already returned and "
                    "proceed directly to workspace(save_candidate), design_ledger, or your final report."
                ),
                data={"code": "DUPLICATE_ARTIFACT_READ", "effect_state": "no_change"},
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
                data={"code": "SWEEP_CONVERGENCE_CHURN_BLOCKED", "effect_state": "no_change"},
            )
        elif an_hits >= 1:
            with repeat_lock:
                analyze_successes[sig] = an_hits + 1
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_ANALYSIS_SKIPPED (attempt #{an_hits + 1}): This exact vsp_analyze call already "
                    "succeeded earlier in this run. STOP repeating identical solver calls; either change "
                    "settings/snapshot_ref or proceed directly to design_ledger(action='buildup') / final report."
                ),
                data={"code": "DUPLICATE_ANALYSIS_SKIPPED", "effect_state": "no_change"},
            )
        elif noop_edit_hits >= 1:
            with repeat_lock:
                noop_edit_runs[sig] = noop_edit_hits + 1
            cand_hint = kwargs.get("candidate_ref") or "that candidate"
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_NOOP_EDIT_BLOCKED (attempt #{noop_edit_hits + 1}): Candidate '{cand_hint}' already has "
                    "these exact parameter/set values (no new version was created). STOP repeating this no-op vsp_edit! "
                    f"Pass snapshot_ref='{cand_hint}' directly to vsp_analyze, or change the target/values."
                ),
                data={"code": "DUPLICATE_NOOP_EDIT_BLOCKED", "effect_state": "no_change"},
            )
        elif py_prior is not None and py_prior[1] >= 1:
            prior_cand, prior_hits = py_prior
            with repeat_lock:
                python_code_runs[py_code] = (prior_cand, prior_hits + 1)
            result = ToolResult(
                call_id=call.id,
                ok=False,
                error=(
                    f"DUPLICATE_PYTHON_SCRIPT (attempt #{prior_hits + 1}): This exact Python code already ran "
                    f"and produced candidate_ref='{prior_cand}' (unchanged model bytes). STOP re-running the "
                    f"same script with a new label; use candidate_ref='{prior_cand}' with "
                    "workspace(action='save_candidate') and vsp_analyze now."
                ),
                data={"code": "DUPLICATE_PYTHON_SCRIPT", "candidate_ref": prior_cand, "effect_state": "no_change"},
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
                data={"code": "REPEATED_FAILURE_BLOCKED", "attempt": new_count, "effect_state": "no_change", "prior_error": prior_err[:240]},
            )
        else:
            try:
                call = resolve_call(registry, call)
                result = execute(call)
            except ToolError as error:
                result = ToolResult(call_id=call.id, ok=False, error=str(error), data=error.data)
            with repeat_lock:
                if result.ok:
                    repeat_failures.pop(sig, None)
                    if spec.name == "vsp_python":
                        consecutive_py_failures = 0
                        last_py_error = ""
                    if spec.name == "vsp_analyze":
                        analyze_successes[sig] = analyze_successes.get(sig, 0) + 1
                        if churn_key:
                            sweep_churn_runs[churn_key] = sweep_churn_runs.get(churn_key, 0) + 1
                    if art_ref:
                        artifact_reads[art_ref] = artifact_reads.get(art_ref, 0) + 1
                    if py_api_key:
                        python_api_reads[py_api_key] = python_api_reads.get(py_api_key, 0) + 1
                        total_python_api_reads += 1
                    if py_code and isinstance(result.data, dict) and result.data.get("candidate_ref"):
                        python_code_runs[py_code] = (str(result.data["candidate_ref"]), 1)
                    if (
                        spec.name == "vsp_edit"
                        and isinstance(result.data, dict)
                        and (
                            result.data.get("no_change") is True
                            or result.data.get("changed") is False
                            or result.data.get("effect") == "no_change"
                        )
                    ):
                        noop_edit_runs[sig] = noop_edit_runs.get(sig, 0) + 1
                    actual_spec = registry.get(call.name)
                    if actual_spec is not None and actual_spec.effect in {"write", "artifact", "execute"}:
                        repeat_failures.clear()
                else:
                    new_count = prior_count + 1
                    err_text = str(result.error or "failed")
                    repeat_failures[sig] = (new_count, err_text)
                    if spec.name == "vsp_python":
                        consecutive_py_failures += 1
                        last_py_error = err_text
                        if consecutive_py_failures == 3:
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
            payload["data"] = result.data
        from app.agent3.tool_output import (MAX_CALCULATION_MESSAGE_BYTES, MAX_DOC_TOOL_MESSAGE_BYTES,
                                            MAX_TOOL_MESSAGE_BYTES, is_document_response, project_output)
        is_calculation = call.name == 'calculate' and result.ok
        if is_calculation:
            limit = MAX_CALCULATION_MESSAGE_BYTES
        elif is_document_response(call.name, call.arguments or {}):
            limit = MAX_DOC_TOOL_MESSAGE_BYTES
        else:
            limit = MAX_TOOL_MESSAGE_BYTES
        content, truncated = project_output(payload, limit=limit, calculation=is_calculation)
        artifact = {"tool": call.name, "call_id": call.id, "data": result.data,
                    "duration_ms": result.duration_ms, "evidence_id": result.evidence_id, "ok": result.ok,
                    "model_output_truncated": truncated}
        if spec.name == "vsp_render" and result.ok and image_block is not None and vision_enabled:
            # Vision remains opt-in; the authorized text model continues to get
            # attributable metadata when no vision capability was configured.
            data = result.data or {}
            image = image_block(data["view_image"])
            return [{"type": "text", "text": content}, image], artifact
        return content, artifact

    return StructuredTool.from_function(
        func=run,
        name=exposed_name(spec.name),
        description=spec.description,
        args_schema=spec.parameters or {"type": "object", "additionalProperties": False},
        response_format="content_and_artifact",
    )
