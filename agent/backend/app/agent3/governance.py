"""Clean, minimal, non-destructive governance for the native v5 Agent Loop.

Zero dynamic tool hiding, zero artificial cooldowns, zero mid-history mutation.
Handles:
  1. Approval / Deny policy — respects project `a3_permission_policy` (`allow` / `ask` / `deny`)
     and action-scoped thread/project grants (`fs_write:<action>`).
  2. Pinned parameter drift check — inspects newly created frozen 3D candidates directly via
     `DesignTools.inspect` against user-pinned `(geom_id, group, parm, parm_id, value)`.
  3. Soft reflection hint — gentle guidance if the exact same tool error repeats 3+ times consecutively.
"""
from __future__ import annotations

import re
from typing import Any, Literal

_LIVE_MUTATING_ACTIONS = frozenset({"apply_live", "open_model"})
_DESTRUCTIVE_FS_ACTIONS = frozenset({"delete"})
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
    gkey = grant_key_for_call(tool_name, args)

    if tool_name in {"run_python", "vsp_analyze"}:
        mode = str(policy.get("isolated_modeling") or "allow")
        if mode == "deny":
            return "deny", f"项目权限策略禁止运行隔离建模/仿真工具（isolated_modeling=deny）：{tool_name}"
        if mode == "ask" and gkey not in granted:
            label = "执行 Python 计算/建模脚本" if tool_name == "run_python" else "运行原生 OpenVSP 仿真分析"
            return "ask", f"{label}（isolated_modeling=ask）"
        return "allow", None

    if tool_name != "fs_write":
        return "allow", None

    action = str(args.get("action") or "").strip().lower()

    # Live model mutations (apply_live / open_model)
    if action in _LIVE_MUTATING_ACTIONS:
        mode = str(policy.get("live_model_edit") or "ask")
        target = str(args.get("candidate_ref") or args.get("path") or "")
        label = "应用候选模型到实时视口" if action == "apply_live" else "打开模型替换当前实时视口"
        if mode == "deny":
            return "deny", f"项目权限策略禁止修改实时视口模型（live_model_edit=deny）：{target}"
        if mode == "allow" or gkey in granted:
            return "allow", None
        return "ask", f"{label} ({target})"

    # Workspace mutations (write / edit / mkdir / delete / save_candidate)
    if action in _WORKSPACE_FS_ACTIONS:
        mode = str(policy.get("workspace_write") or "ask")
        target = str(args.get("path") or "")
        if mode == "deny":
            return "deny", f"项目权限策略禁止写入工作区（workspace_write=deny）：{target}"
        is_overwrite = (
            action == "edit"
            or (action in {"write", "save_candidate", "rename"} and bool(args.get("overwrite")))
        )
        if action in _DESTRUCTIVE_FS_ACTIONS or is_overwrite:
            if mode == "allow" or gkey in granted:
                return "allow", None
            verb = (
                "删除路径"
                if action == "delete"
                else ("编辑已有文件" if action == "edit" else ("覆盖重命名" if action == "rename" else "覆盖已有文件"))
            )
            return "ask", f"{verb}: {target}"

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


def _conflict_entry(pin: dict[str, Any], proposed: float | str) -> dict[str, Any]:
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
        **({"unit": pin["unit"]} if pin.get("unit") else {}),
    }


def check_pinned_parms_drift(
    runtime: Any,
    project_id: str,
    candidate_ref: str | None,
    ui_context: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Inspect only the user-pinned geometries on a freshly built 3D candidate for parameter drift."""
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

    for gid, pins in by_geom.items():
        parm_names = list(dict.fromkeys(str(p["parm"]) for p in pins if p.get("parm")))[:32]
        if not parm_names:
            continue
        try:
            res = design_ctx.inspect(
                InspectCandidate(
                    candidate_ref=candidate_ref,
                    geometry_id=gid,
                    parameter_names=parm_names,
                    limit=50,
                )
            )
        except ScopeError as err:
            if err.code in {"GEOMETRY_NOT_FOUND", "TARGET_NOT_FOUND"}:
                for pin in pins:
                    conflicts.append(_conflict_entry(pin, "DELETED_OR_REPLACED"))
            continue
        except Exception:  # noqa: BLE001
            continue

        if not res.ok or not isinstance(res.data, dict):
            err_code = str((res.data or {}).get("code") or "") if isinstance(res.data, dict) else ""
            err_text = str(res.error or "").lower()
            if err_code in {"GEOMETRY_NOT_FOUND", "TARGET_NOT_FOUND"} or "not found" in err_text or "does not exist" in err_text:
                for pin in pins:
                    conflicts.append(_conflict_entry(pin, "DELETED_OR_REPLACED"))
            continue

        rows = res.data.get("parameters") or []
        if not isinstance(rows, list):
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
                if pin_id and row_id and pin_id == row_id:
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
                continue
            try:
                proposed = float(matched_row["value"])
            except (TypeError, ValueError):
                continue
            if _differs(locked, proposed):
                conflicts.append(_conflict_entry(pin, round(proposed, 6)))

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
    return f"候选模型修改了已锁定参数：{'; '.join(parts)}{suffix}"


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
