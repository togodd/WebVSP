"""Route a scoped tool to the browser that initiated the Agent run."""
from typing import Any

from app.agent3.tools import ToolError
from app.compute.host import CallError, Cancelled, HostError


# A whole-aircraft build with many sections and parameters can take minutes in WASM, so
# design calls get their own budget; the short default is for workspace and editor calls.
DESIGN_TIMEOUTS = {
    "engineering_design_study": 300,
    "engineering_design_render_views": 180,
    "engineering_design_native_analysis": 300,
    "engineering_design_python": 300,
    # Opening and reading a large public model can spend most of a minute in the
    # engine's request queue; a 45 s default turns a slow load into a false tool error.
    "engineering_model_inspect": 120,
    "engineering_model_open": 120,
    "engineering_design_candidate_create": 300,
    "engineering_design_candidate_inspect": 180,
    "engineering_design_candidate_apply": 180,
    "engineering_design_blank_base": 120,
    "engineering_design_snapshot": 120,
    "agent_workspace_write_bytes": 180,
}
DEFAULT_TIMEOUT = 45

# Unknown routes and reads with a page effect (such as preview) are treated
# conservatively. A lost reply is not proof of an unmodified tab or workspace.
READ_ONLY_CALLS = frozenset({
    "engineering_design_study",
    "engineering_design_render_views",
    "engineering_design_native_analysis",
    "engineering_design_python",
    "engineering_model_inspect", "engineering_geometry_inspect", "engineering_geometry_inspect_v1",
    "engineering_design_candidate_inspect", "engineering_design_snapshot_read",
    "engineering_design_solver_build", "engineering_design_fltk_files",
    "agent_workspace_list", "agent_workspace_read", "agent_operation_get_receipt",
})


ISOLATED_BROWSER_CALLS = frozenset({
    "engineering_design_blank_base", "engineering_design_candidate_create",
    "engineering_design_candidate_inspect", "engineering_design_native_analysis",
    "engineering_design_python", "engineering_design_study", "engineering_design_render_views",
})


def _unconfirmed_byte_write(args: dict, message: str, *, code: str) -> ToolError:
    return ToolError(
        f"{message} The file may already have been written; reload the project tab and check the workspace before saving again.",
        code=code, effect_state="unknown", durability_status="unknown", path=args.get("path"),
        expected_sha256=args.get("sha256"), durable_sha256=None, next_action="reload_workspace",
    )


def timeout_for(api: str) -> int:
    return DESIGN_TIMEOUTS.get(api, DEFAULT_TIMEOUT)


def call_browser(state: Any, session_id: str | None, project_id: str, run_id: str,
                 api: str, args: dict, cancel: Any = None) -> Any:
    if cancel is not None and cancel.is_set():
        raise Cancelled(f"{api} cancelled before dispatch")
    connection = state.hosts.session(session_id)
    if connection is None:
        raise ToolError("Open WebVSP in the target tab and send the request there.", code="HOST_OFFLINE",
                        effect_state="no_change", next_action="reconnect_browser")
    try:
        response = connection.call(api, {**args, "__target": {
            "session_id": session_id, "project_id": project_id, "run_id": run_id,
        }}, cancel=cancel, timeout_s=timeout_for(api))
    except Cancelled:
        raise
    except (HostError, CallError) as error:
        # String matching is for older ComputeHost adapters only.
        timed_out = isinstance(error, HostError) and (error.code == "HOST_TIMEOUT" or (
            error.code is None and any(pattern in str(error).lower() for pattern in ("timeout", "timed out"))))
        transport_code = ("HOST_TIMEOUT" if timed_out else "BROWSER_TOOL_FAILED"
                          if isinstance(error, CallError) else "HOST_OFFLINE")
        possibly_dispatched = not isinstance(error, HostError) or error.possibly_dispatched
        if possibly_dispatched and transport_code == "HOST_OFFLINE" and api in ISOLATED_BROWSER_CALLS:
            raise ToolError(
                "The browser disconnected before returning the isolated job receipt. Completed artifacts remain available.",
                code="ISOLATED_INTERRUPTED", effect_state="no_change", stage="transport",
                next_action="Reconnect WebVSP and explicitly rerun the unfinished job on its frozen input.",
            ) from error
        if possibly_dispatched and api not in READ_ONLY_CALLS:
            if api == "agent_workspace_write_bytes":
                code = "OUTCOME_UNKNOWN" if transport_code == "HOST_OFFLINE" else transport_code
                raise _unconfirmed_byte_write(args, "The browser did not confirm the write.", code=code) from error
            ref = args.get("plan_id") or args.get("receipt_id")
            if api == "agent_workspace_restore" and ref:
                ref = "restore_" + ref
            raise ToolError("The browser may already have started this operation. Check its receipt or inspect the "
                            "original tab before deciding whether to retry; do not retry automatically.",
                            code="OUTCOME_UNKNOWN", transport_code=transport_code, effect_state="unknown",
                            next_action="check_receipt" if ref else "inspect_original_tab", operation_ref=ref) from error
        if timed_out:
            guidance = ("Narrow the read or wait for the page to become ready before retrying."
                        if possibly_dispatched else "The operation was not dispatched; wait for the page before retrying.")
            raise ToolError(f"The browser call exceeded its {timeout_for(api)} s budget. {guidance}",
                            code="HOST_TIMEOUT", effect_state="no_change", next_action="retry_browser_call") from error
        raise ToolError(str(error), code=transport_code, effect_state="no_change",
                        next_action="reconnect_browser" if transport_code == "HOST_OFFLINE" else "inspect_original_tab") from error
    if isinstance(response, dict) and response.get("ok") is False and response.get("effect_state") == "no_change":
        if response.get("code") == "CANCELLED":
            raise Cancelled(f"{api} cancelled before browser execution")
        if response.get("code") == "HOST_TIMEOUT":
            raise ToolError("The request expired in the browser queue before execution.", code="HOST_TIMEOUT",
                            effect_state="no_change", next_action="retry_browser_call")
    return response
