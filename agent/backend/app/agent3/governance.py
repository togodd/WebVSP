"""Clean, minimal, non-destructive governance for the native v5 Agent Loop.

Zero dynamic tool hiding, zero artificial cooldowns, zero mid-history mutation.
Handles:
  1. Approval / Deny policy — respects project `a3_permission_policy` (`allow` / `ask` / `deny`)
     and action-scoped thread/project grants (`fs_write:<action>`).
  2. Pinned parameter drift check — inspects newly created frozen 3D candidates directly via
     `DesignTools.inspect` against user-pinned `(geom_id, geom_name, group, parm, parm_id, value)`,
     falling back to case-insensitive `geom_name` matching after `snapshot_ref='blank'` rebuilds.
  3. Soft reflection hint — gentle guidance if the exact same tool error repeats 3+ times consecutively.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from .effects import Effect, effects_for, task_limits

_LIVE_MUTATING_ACTIONS = frozenset({"apply_live", "open_model"})
_WORKSPACE_FS_ACTIONS = frozenset({"write", "edit", "mkdir", "rename", "delete", "save_candidate"})
_SEC_SUFFIX_RE = re.compile(r"^(XSec|XSecCurve|WingSect|Section)_(\d+)$")

PolicyDecision = Literal["allow", "ask", "deny"]


def grant_key_for_call(tool_name: str, args: dict[str, Any] | None) -> str:
    """Action-scoped grant key so granting e.g. `fs_write:write` never escalates to `delete`/`apply_live`."""
    if tool_name == "fs_write" and isinstance(args, dict):
        action = str(args.get("action") or "").strip().lower()
        if action:
            return f"fs_write:{action}"
    return tool_name


def workspace_write_access(store: Any, project_id: str, thread_id: str) -> tuple[bool, str]:
    """Return `(allowed, mode)` for direct workspace file writes inside `run_python(runtime='engineering')`."""
    limits = task_limits(store, thread_id)
    if any(limits.get(effect) is False for effect in (Effect.WRITE, Effect.SAVE, Effect.OVERWRITE)):
        return False, "deny"
    policy = store.get_permission_policy(project_id) if hasattr(store, "get_permission_policy") else {}
    granted = store.granted_tools(project_id, thread_id) if hasattr(store, "granted_tools") else set()
    mode = str(policy.get("workspace_write") or "ask")
    if mode == "deny":
        return False, "deny"
    if mode == "allow" or "fs_write:write" in granted or "fs_write" in granted:
        return True, mode
    return False, mode


def evaluate_policy(
    store: Any,
    project_id: str,
    thread_id: str,
    tool_name: str,
    args: dict[str, Any],
) -> tuple[PolicyDecision, str | None]:
    """Return `('allow'|'ask'|'deny', human_reason)` using permission policy & action-scoped grants."""
    policy = store.get_permission_policy(project_id) if hasattr(store, "get_permission_policy") else {}
    granted = store.granted_tools(project_id, thread_id) if hasattr(store, "granted_tools") else set()
    effects = effects_for(tool_name, args)
    limits = task_limits(store, thread_id)
    if any(limits.get(effect) is False for effect in effects):
        return "deny", "Task prohibits this side effect. For live model reads use inspect_live without a snapshot."
    if tool_name in {"inspect_live", "vsp_inspect", "vsp_render", "fs_read"} and policy.get("readonly_compute") == "deny":
        return "deny", "Project forbids read access."
    if Effect.OVERWRITE in effects and not limits.get(Effect.OVERWRITE):
        if policy.get('workspace_write') == 'deny':
            return 'deny', 'Project forbids workspace writes.'
        return 'ask', f"Confirm model overwrite: {args.get('path')}"
    gkey = grant_key_for_call(tool_name, args)

    if tool_name in {"run_python", "vsp_analyze"}:
        mode = str(policy.get("isolated_modeling") or "allow")
        if mode == "deny":
            return "deny", f"Project policy forbids isolated modeling/analysis (isolated_modeling=deny): {tool_name}"
        if mode == "ask" and gkey not in granted:
            label = "Execute Python modeling/engineering script" if tool_name == "run_python" else "Run native OpenVSP analysis"
            return "ask", f"{label} (isolated_modeling=ask)"
        return "allow", None

    if tool_name != "fs_write":
        return "allow", None

    action = str(args.get("action") or "").strip().lower()

    # Live model mutations (apply_live / open_model)
    if action in _LIVE_MUTATING_ACTIONS:
        mode = str(policy.get("live_model_edit") or "ask")
        target = str(args.get("candidate_ref") or args.get("path") or "")
        label = "Apply candidate model to live viewport" if action == "apply_live" else "Open workspace model into live viewport"
        if mode == "deny":
            return "deny", f"Project policy forbids live viewport model edits (live_model_edit=deny): {target}"
        if (mode == "allow" or gkey in granted) and (not thread_id or not hasattr(store, 'task_instructions') or limits.get(Effect(action))):
            return "allow", None
        return "ask", f"{label} ({target})" if target else label

    # Workspace mutations (write / edit / mkdir / rename / delete / save_candidate)
    if action in _WORKSPACE_FS_ACTIONS:
        mode = str(policy.get("workspace_write") or "ask")
        target = str(args.get("path") or "")
        if mode == "deny":
            return "deny", f"Project policy forbids workspace writes (workspace_write=deny): {target}"
        if mode == "allow" or gkey in granted:
            return "allow", None
        verbs = {
            "delete": "Delete workspace path",
            "edit": "Edit workspace file",
            "rename": f"Rename workspace path to {args.get('new_path') or ''}".strip(),
            "mkdir": "Create workspace directory",
            "save_candidate": "Save candidate .vsp3 to workspace",
            "write": "Overwrite workspace file" if bool(args.get("overwrite")) else "Write workspace file",
        }
        verb = verbs.get(action, "Modify workspace path")
        return "ask", f"{verb}: {target}" if target else verb

    return "allow", None


def _norm_group_section(group: str | None) -> tuple[str, int | None]:
    raw = str(group or "").strip()
    m = _SEC_SUFFIX_RE.fullmatch(raw)
    if m:
        base = "xseccurve" if m.group(1) == "XSecCurve" else "xsec"
        return base, int(m.group(2))
    return raw.lower(), None


def _differs(locked: float, proposed: float) -> bool:
    return abs(proposed - locked) > 1e-6 * max(1.0, abs(locked))


def _conflict_entry(
    pin: dict[str, Any],
    proposed: float | str,
    *,
    matched_geom_id: str | None = None,
    matched_parm_id: str | None = None,
) -> dict[str, Any]:
    raw_locked = pin.get("value")
    try:
        locked_val: float | str = float(raw_locked)
    except (TypeError, ValueError):
        locked_val = str(raw_locked)
    return {
        "geom_id": str(pin.get("geom_id") or ""),
        "geom_name": str(pin.get("geom_name") or pin.get("geom_id") or ""),
        "group": str(pin.get("group") or ""),
        "parm": str(pin.get("parm") or ""),
        "locked_value": locked_val,
        "proposed_value": proposed,
        **({"parm_id": str(pin["parm_id"])} if pin.get("parm_id") else {}),
        **({"matched_geom_id": matched_geom_id} if matched_geom_id else {}),
        **({"matched_parm_id": matched_parm_id} if matched_parm_id else {}),
        **({"unit": pin["unit"]} if pin.get("unit") else {}),
    }


def _candidate_geoms_by_name(design_ctx: Any, candidate_ref: str) -> dict[str, list[str]]:
    """Inspect candidate geometry list (paginated <= 50 per InspectCandidate schema) by lower-cased name."""
    from app.agent3.design.request_schemas import InspectCandidate

    name_map: dict[str, list[str]] = {}
    offset = 0
    for _ in range(8):
        try:
            res = design_ctx.inspect(InspectCandidate(candidate_ref=candidate_ref, limit=50, offset=offset))
        except Exception:  # noqa: BLE001
            break
        if not res.ok or not isinstance(res.data, dict):
            break
        geoms = res.data.get("geometries") or []
        if not isinstance(geoms, list) or not geoms:
            break
        for g in geoms:
            if not isinstance(g, dict):
                continue
            gid = str(g.get("id") or "").strip()
            gname = str(g.get("name") or "").strip().lower()
            if gid and gname:
                ids = name_map.setdefault(gname, [])
                if gid not in ids:
                    ids.append(gid)
        next_off = res.data.get("next_offset")
        if not isinstance(next_off, int) or next_off <= offset:
            break
        offset = next_off
    return name_map


def check_pinned_parms_drift(
    runtime: Any,
    project_id: str,
    candidate_ref: str | None,
    ui_context: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Inspect user-pinned geometries on a freshly built 3D candidate for parameter drift."""
    if not candidate_ref or not isinstance(ui_context, dict):
        return []
    pinned_parms = ui_context.get("pinned_parms")
    if not isinstance(pinned_parms, list) or not pinned_parms:
        return []

    by_geom: dict[str, list[dict[str, Any]]] = {}
    for pin in pinned_parms:
        if not isinstance(pin, dict):
            continue
        gid = str(pin.get("geom_id") or "").strip()
        if gid and pin.get("value") is not None:
            by_geom.setdefault(gid, []).append(pin)
    if not by_geom:
        return []

    from app.agent3.design.common import ScopeError
    from app.agent3.design.request_schemas import InspectCandidate
    from app.agent3.design.tools import DesignTools

    design_ctx = DesignTools(getattr(runtime, "registry", None), runtime, project_id)
    conflicts: list[dict[str, Any]] = []
    name_lookup_cache: dict[str, list[str]] | None = None

    def _inspect_geom(target_gid: str, parm_names: list[str]) -> tuple[str, list[dict[str, Any]] | None]:
        """Return `('ok'|'not_found'|'error', rows)` with pagination respecting `InspectCandidate.limit <= 50`."""
        collected: list[dict[str, Any]] = []
        offset = 0
        for _ in range(6):
            try:
                res = design_ctx.inspect(
                    InspectCandidate(
                        candidate_ref=candidate_ref,
                        geometry_id=target_gid,
                        parameter_names=parm_names,
                        limit=50,
                        offset=offset,
                    )
                )
            except ScopeError as err:
                err_text = str(err).lower()
                if (
                    err.code in {"GEOMETRY_NOT_FOUND", "TARGET_NOT_FOUND"}
                    or "not found" in err_text
                    or "does not exist" in err_text
                ):
                    return "not_found", None
                return "error", None
            except Exception:  # noqa: BLE001
                return "error", None

            if not res.ok or not isinstance(res.data, dict):
                err_code = str((res.data or {}).get("code") or "") if isinstance(res.data, dict) else ""
                err_text = str(res.error or "").lower()
                if (
                    err_code in {"GEOMETRY_NOT_FOUND", "TARGET_NOT_FOUND"}
                    or "not found" in err_text
                    or "does not exist" in err_text
                ):
                    return "not_found", None
                return "error", None

            page = res.data.get("parameters") or []
            if isinstance(page, list):
                collected.extend(r for r in page if isinstance(r, dict))
            next_off = res.data.get("next_offset")
            if not isinstance(next_off, int) or next_off <= offset:
                break
            offset = next_off

        return "ok", collected

    for gid, pins in by_geom.items():
        parm_names = list(dict.fromkeys(str(p["parm"]) for p in pins if p.get("parm")))[:32]
        if not parm_names:
            continue
        status, rows = _inspect_geom(gid, parm_names)
        effective_gid = gid
        remapped = False

        # On `snapshot_ref='blank'` full-script rebuilds, OpenVSP assigns fresh random geom IDs.
        # Fall back to matching the geometry by case-insensitive `geom_name` before flagging deletion.
        if status == "not_found":
            if name_lookup_cache is None:
                name_lookup_cache = _candidate_geoms_by_name(design_ctx, candidate_ref)
            geom_name = str(pins[0].get("geom_name") or "").strip().lower()
            candidates = name_lookup_cache.get(geom_name, []) if geom_name else []
            if len(candidates) == 1:
                effective_gid = candidates[0]
                remapped = True
                status, rows = _inspect_geom(effective_gid, parm_names)

        if status == "not_found":
            for pin in pins:
                conflicts.append(_conflict_entry(pin, "DELETED_OR_REPLACED"))
            continue
        if status != "ok" or rows is None:
            continue

        for pin in pins:
            try:
                locked = float(pin["value"])
            except (TypeError, ValueError):
                continue
            pin_id = str(pin.get("parm_id") or "").strip()
            pin_parm = str(pin.get("parm") or "").strip()
            pin_group, pin_sec = _norm_group_section(pin.get("group"))

            matched_row: dict[str, Any] | None = None
            for row in rows:
                if not isinstance(row, dict):
                    continue
                row_id = str(row.get("id") or row.get("parm_id") or "").strip()
                if not remapped and pin_id and row_id and pin_id == row_id:
                    matched_row = row
                    break
                if str(row.get("name") or "").strip() != pin_parm:
                    continue
                row_group, row_sec = _norm_group_section(row.get("group"))
                if pin_sec is not None:
                    if row_sec == pin_sec and (not pin_group or row_group == pin_group):
                        matched_row = row
                        break
                elif not pin_group or row_group == pin_group:
                    matched_row = row
                    break

            if matched_row is None or matched_row.get("value") is None:
                conflicts.append(
                    _conflict_entry(
                        pin,
                        "DELETED_OR_REPLACED",
                        matched_geom_id=effective_gid if remapped else None,
                    )
                )
                continue
            try:
                proposed = float(matched_row["value"])
            except (TypeError, ValueError):
                continue
            if _differs(locked, proposed):
                row_id = str(matched_row.get("id") or matched_row.get("parm_id") or "").strip() or None
                conflicts.append(
                    _conflict_entry(
                        pin,
                        round(proposed, 6),
                        matched_geom_id=effective_gid if remapped else None,
                        matched_parm_id=row_id if remapped else None,
                    )
                )

    return conflicts


def format_pinned_conflicts_reason(conflicts: list[dict[str, Any]]) -> str:
    parts = []
    for c in conflicts[:6]:
        unit = f" {c['unit']}" if c.get("unit") else ""
        grp = f".{c['group']}" if c.get("group") else ""
        prop = c["proposed_value"]
        prop_str = f"{prop:g}{unit}" if isinstance(prop, (int, float)) else str(prop)
        locked = c["locked_value"]
        locked_str = f"{locked:g}{unit}" if isinstance(locked, (int, float)) else str(locked)
        parts.append(f"{c['geom_name']}{grp}.{c['parm']} ({locked_str} -> {prop_str})")
    suffix = f" (+{len(conflicts) - 6} more)" if len(conflicts) > 6 else ""
    return f"Candidate modifies pinned parameter(s): {'; '.join(parts)}{suffix}"


def consecutive_error_hint(recent_errors: list[tuple[str, str]]) -> str | None:
    """Return a gentle non-blocking reflection hint after 3 identical consecutive failures."""
    if len(recent_errors) < 3:
        return None
    tail = recent_errors[-3:]
    if tail[0] == tail[1] == tail[2]:
        tool_name, err_key = tail[0]
        return (
            f"Reflection note: `{tool_name}` failed 3 times consecutively with `{err_key}`. "
            "Pause and inspect `/docs/api/aerolib`, `/docs/api/vspkit`, or the target file with `fs_read` "
            "before trying a different approach."
        )
    return None


def browser_effect_allowed(store, project_id, thread_id, action, run_id='', automatic=False):
    """Manual clicks and already dispatched calls still respect current denials.
    An event, unlike a click, needs both explicit task scope and standing policy.
    """
    thread = store.get_thread(thread_id)
    if not thread or thread.project_id != project_id:
        return False
    if run_id and not store.can_dispatch(thread_id, run_id):
        return False
    if action not in {'apply_live','open_model','save_candidate','overwrite'}:
        return False
    args = {'action': action} if action != 'overwrite' else {'action': 'save_candidate', 'overwrite': True}
    mode, _ = evaluate_policy(store, project_id, thread_id, 'fs_write', args)
    if automatic:
        return bool(run_id and action == 'apply_live' and mode == 'allow' and task_limits(store, thread_id).get(Effect.APPLY))
    return mode != 'deny'


def authorize_dispatch(runtime, project_id, thread_id, call, approval):
    """Check the current owner and the exact one-shot decision at dispatch."""
    from .tools import ToolError

    store = getattr(runtime, 'store', None)
    run_id = getattr(runtime, '_run_id', None)
    if getattr(runtime, '_thread_id', thread_id) != thread_id:
        raise ToolError('The active thread changed.', code='STALE_RUN')
    if store and hasattr(store, 'get_thread'):
        thread = store.get_thread(thread_id)
        if not thread or thread.project_id != project_id or (run_id and not store.can_dispatch(thread_id, run_id)):
            raise ToolError('This run no longer owns the project thread.', code='STALE_RUN')
    mode, reason = evaluate_policy(store, project_id, thread_id, call.name, call.arguments)
    if mode == 'deny':
        raise ToolError(reason, code='POLICY_DENIED')
    if approval is not None:
        if not (approval.status == 'approved' and approval.run_id == run_id
                and approval.thread_id == thread_id and approval.project_id in ('', project_id)
                and approval.call == call and store.consume_approval(approval)):
            raise ToolError('This approval does not match the pending operation.', code='STALE_APPROVAL')
    elif mode == 'ask':
        raise ToolError(reason, code='APPROVAL_REQUIRED')
