"""Route a scoped tool to the browser that initiated the Agent run."""
from typing import Any

from app.agent3.tools import ToolError
from app.compute.host import CallError, Cancelled, HostError


# A whole-aircraft build with many sections and parameters can take minutes in WASM, so
# design calls get their own budget; the short default is for workspace and editor calls.
DESIGN_TIMEOUTS = {
    # Opening and reading a large public model can spend most of a minute in the
    # engine's request queue; a 45 s default turns a slow load into a false tool error.
    "engineering_model_inspect": 120,
    "engineering_model_open": 120,
    "engineering_design_candidate_create": 300,
    "engineering_design_candidate_inspect": 180,
    "engineering_design_candidate_analyze": 180,
    "engineering_design_candidate_apply": 180,
    "engineering_design_blank_base": 120,
    "engineering_design_snapshot": 120,
    "agent_workspace_write_bytes": 180,
}
DEFAULT_TIMEOUT = 45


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
    connection = state.hosts.session(session_id)
    if connection is None:
        raise ToolError("Open WebVSP in the target tab and send the request there.", code="HOST_OFFLINE",
                        effect_state="no_change", next_action="reconnect_browser")
    try:
        response = connection.call(api, {**args, "__target": {
            "session_id": session_id, "project_id": project_id, "run_id": run_id,
        }}, cancel=cancel, timeout_s=timeout_for(api))
    except CallError as e:
        if api == "agent_workspace_write_bytes":
            raise _unconfirmed_byte_write(args, str(e), code="BROWSER_TOOL_FAILED") from e
        raise ToolError(str(e), code="BROWSER_TOOL_FAILED") from e
    except Cancelled:
        raise

    except HostError as e:
        timed_out = "timeout" in str(e).lower() or "timed out" in str(e).lower()
        if api == "agent_workspace_write_bytes":
            if timed_out:
                raise _unconfirmed_byte_write(
                    args, f"The browser did not answer within {timeout_for(api)} s.", code="HOST_TIMEOUT",
                ) from e
            raise _unconfirmed_byte_write(
                args, "The browser stopped answering during the save.", code="OUTCOME_UNKNOWN",
            ) from e
        if timed_out:
            if api == "engineering_geometry_inspect":
                guidance = "Narrow the read (fewer parameter_names) or retry once; do not repeat the identical broad read."
            elif api == "engineering_model_inspect":
                guidance = "The tab may still be opening the model. Wait for it to finish, then retry once."
            else:
                guidance = "A large candidate can exceed that; retry once, and if it repeats, split the operations into smaller batches."
            raise ToolError(
                f"The browser did not answer within {timeout_for(api)} s. {guidance}",
                code="HOST_TIMEOUT", effect_state="no_change", next_action="retry_browser_call") from e
        mutating_calls = {
            "agent_workspace_apply_change", "agent_workspace_restore", "agent_workspace_write_text",
            "engineering_analysis_start", "engineering_analysis_cancel", "engineering_model_open",
            "engineering_design_candidate_apply", "engineering_design_candidate_create", "engineering_design_candidate_analyze",
        }
        effect = "unknown" if api in mutating_calls else "no_change"
        ref = args.get("plan_id") or args.get("receipt_id")
        if api == "agent_workspace_restore" and ref:
            ref = "restore_" + ref
        raise ToolError(
            "The page stopped answering (a long python_run blocks its main thread, and a reload or "
            "closed tab does the same). Reload WebVSP, then retry; finished work is kept.",
            code="OUTCOME_UNKNOWN" if effect == "unknown" else "HOST_OFFLINE",
                        effect_state=effect, next_action="check_receipt" if ref else "reconnect_browser",
                        operation_ref=ref) from e
    return response
