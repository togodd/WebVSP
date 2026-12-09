"""Deterministic HITL approval guard for user-pinned native parameters.

Intercepts mutations to user-locked (geom_id, group, parm) entries via LangGraph's
native `interrupt()` mechanism so the human can approve unlocking or reject with
guidance:
- `vsp_edit`: checked BEFORE execution (100% idempotent, zero worker dispatch until approved).
- `vsp_python`: checked AFTER isolated candidate creation; placed outside
  `TaskBudgetMiddleware` so LangGraph node replay on resume hits SQLite
  `a3_task_receipts` without re-executing the Python script.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langgraph.types import interrupt

from app.agent3.model_tools import resolve_call
from app.agent3.models import ToolCall
from app.agent3.tools import ToolError

_SEC_SUFFIX_RE = re.compile(r"^(XSec|XSecCurve|WingSect|Section)_(\d+)$")
_WING_PANEL_DRIVERS = frozenset({
    "Taper", "Sweep", "Sweep_Location", "Sec_Sweep", "Sec_Sweep_Location",
    "Dihedral", "Root_Chord", "Tip_Chord", "Avg_Chord", "Span", "Area", "Aspect",
})
_WING_PANEL_ALL = _WING_PANEL_DRIVERS | frozenset({"Twist", "Twist_Location"})


def _norm_group_section(group: str | None, section: dict[str, Any] | None = None) -> tuple[str, int | None]:
    raw = str(group or "").strip()
    m = _SEC_SUFFIX_RE.fullmatch(raw)
    if m:
        base = "XSecCurve" if m.group(1) == "XSecCurve" else "XSec"
        return base.lower(), int(m.group(2))
    sec_idx = None
    if isinstance(section, dict) and isinstance(section.get("section_index"), int):
        sec_idx = int(section["section_index"])
    return raw.lower(), sec_idx


def _geom_matches(target: dict[str, Any] | None, pin: dict[str, Any]) -> bool:
    if not isinstance(target, dict):
        return False
    gid = str(target.get("geometry_id") or "").strip()
    if gid and gid == str(pin.get("geom_id") or "").strip():
        return True
    name = str(target.get("name") or "").strip().casefold()
    if name and name == str(pin.get("geom_name") or "").strip().casefold():
        return True
    return False


def _differs(locked: float, proposed: float) -> bool:
    return abs(proposed - locked) > 1e-6 * max(1.0, abs(locked))


def _conflict_entry(pin: dict[str, Any], proposed: float | str) -> dict[str, Any]:
    return {
        "geom_id": str(pin.get("geom_id") or ""),
        "geom_name": str(pin.get("geom_name") or pin.get("geom_id") or ""),
        "group": str(pin.get("group") or ""),
        "parm": str(pin.get("parm") or ""),
        "locked_value": float(pin["value"]),
        "proposed_value": proposed,
        **({"unit": pin["unit"]} if pin.get("unit") else {}),
    }


def find_vsp_edit_conflicts(args: dict[str, Any], pinned_parms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return every pinned parameter that `vsp_edit` operations propose to modify."""
    if not pinned_parms:
        return []
    operations = args.get("operations")
    if not isinstance(operations, list):
        return []
    conflicts: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    def _add(pin: dict[str, Any], proposed: float | str) -> None:
        key = (str(pin.get("geom_id") or ""), str(pin.get("group") or ""), str(pin.get("parm") or ""))
        if key not in seen_keys:
            seen_keys.add(key)
            conflicts.append(_conflict_entry(pin, proposed))

    for op in operations:
        if not isinstance(op, dict):
            continue
        kind = op.get("kind")
        target = op.get("target")
        if kind == "set_parameter":
            parm = op.get("parameter")
            if not isinstance(parm, dict):
                continue
            pref = str(parm.get("parameter_ref") or "").strip()
            pname = str(parm.get("name") or "").strip()
            op_group, op_sec = _norm_group_section(parm.get("group"), op.get("section"))
            for pin in pinned_parms:
                matched = False
                if pref and pin.get("parm_id") and pref == str(pin["parm_id"]).strip():
                    matched = True
                elif pname and pname == str(pin.get("parm") or "").strip() and _geom_matches(target, pin):
                    pin_group, pin_sec = _norm_group_section(pin.get("group"))
                    if pin_sec is not None:
                        # Account for OpenVSP single_wing_panel (op_sec=None) and ghost_panel_redirect (op_sec=0 -> 1).
                        implicit_sec1 = (
                            pin_sec == 1
                            and pin_group == "xsec"
                            and pname in _WING_PANEL_ALL
                            and op_sec in (None, 0)
                            and op_group in ("", "xsec")
                        )
                        matched = (
                            (op_sec == pin_sec and (not op_group or op_group == pin_group))
                            or implicit_sec1
                        )
                    else:
                        matched = (op_sec is None) and (not op_group or op_group == pin_group)
                if not matched:
                    continue
                locked = float(pin["value"])
                if op.get("value") is not None:
                    proposed = float(op["value"])
                elif op.get("delta") is not None:
                    proposed = locked + float(op["delta"])
                elif op.get("delta_percent") is not None:
                    proposed = locked * (1.0 + float(op["delta_percent"]) / 100.0)
                else:
                    continue
                if _differs(locked, proposed):
                    _add(pin, round(proposed, 6))
        elif kind == "batch_set_parameters":
            for item in op.get("values") or ():
                if not isinstance(item, dict):
                    continue
                pref = str(item.get("parameter_ref") or "").strip()
                if not pref or item.get("value") is None:
                    continue
                proposed = float(item["value"])
                for pin in pinned_parms:
                    if pin.get("parm_id") and pref == str(pin["parm_id"]).strip():
                        if _differs(float(pin["value"]), proposed):
                            _add(pin, round(proposed, 6))
        elif kind == "set_mass_props":
            props = op.get("properties")
            if not isinstance(props, dict):
                continue
            for prop_key, raw_val in props.items():
                if raw_val is None or not isinstance(raw_val, (int, float)):
                    continue
                proposed = float(raw_val)
                for pin in pinned_parms:
                    if (
                        _geom_matches(target, pin)
                        and str(pin.get("group") or "") == "Mass_Props"
                        and str(pin.get("parm") or "") == str(prop_key)
                        and _differs(float(pin["value"]), proposed)
                    ):
                        _add(pin, round(proposed, 6))
        elif kind == "set_container_parameter":
            parm = op.get("parameter")
            if isinstance(parm, dict) and op.get("value") is not None:
                pref = str(parm.get("parameter_ref") or "").strip()
                proposed = float(op["value"])
                for pin in pinned_parms:
                    if pref and pin.get("parm_id") and pref == str(pin["parm_id"]).strip():
                        if _differs(float(pin["value"]), proposed):
                            _add(pin, round(proposed, 6))
        elif kind == "set_driver_group":
            sec_idx = op.get("section_index")
            if isinstance(sec_idx, int):
                for pin in pinned_parms:
                    _, pin_sec = _norm_group_section(pin.get("group"))
                    if (
                        _geom_matches(target, pin)
                        and pin_sec == sec_idx
                        and str(pin.get("parm") or "") in _WING_PANEL_DRIVERS
                    ):
                        _add(pin, f"driver_group={op.get('drivers')}")
    return conflicts


def _format_conflict_reason(tool_name: str, conflicts: list[dict[str, Any]]) -> str:
    parts = []
    for c in conflicts[:6]:
        unit = f" {c['unit']}" if c.get("unit") else ""
        grp = f".{c['group']}" if c.get("group") else ""
        prop = c["proposed_value"]
        prop_str = f"{prop:g}{unit}" if isinstance(prop, (int, float)) else str(prop)
        parts.append(f"{c['geom_name']}{grp}.{c['parm']} ({c['locked_value']:g}{unit} -> {prop_str})")
    suffix = f" (+{len(conflicts) - 6} more)" if len(conflicts) > 6 else ""
    return f"{tool_name} modifies user-pinned parameter(s): {'; '.join(parts)}{suffix}"


def _parse_decision(decision: Any) -> tuple[bool, str]:
    if isinstance(decision, dict):
        if isinstance(decision.get("decisions"), list) and decision["decisions"]:
            decision = decision["decisions"][0]
        kind = str(decision.get("type") or "").strip().lower()
        if kind == "approve":
            return True, ""
        return False, str(decision.get("message") or "").strip()
    return False, ""


def _find_vsp_python_conflicts(
    owner: Any,
    candidate_ref: str,
    pinned_parms: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Inspect only the pinned geometries on the new candidate to detect pinned-parameter drift."""
    if not candidate_ref or not pinned_parms:
        return []
    inspect_spec = owner.registry.get("design_candidate_inspect")
    if inspect_spec is None:
        return []
    by_geom: dict[str, list[dict[str, Any]]] = {}
    for pin in pinned_parms:
        gid = str(pin.get("geom_id") or "").strip()
        if gid:
            by_geom.setdefault(gid, []).append(pin)

    conflicts: list[dict[str, Any]] = []
    thread_id = str(getattr(owner, "_thread_id", "") or "")
    for gid, pins in by_geom.items():
        parm_names = list(dict.fromkeys(str(p["parm"]) for p in pins if p.get("parm")))[:32]
        if not parm_names:
            continue
        try:
            res = owner.registry.execute(
                ToolCall(
                    name="design_candidate_inspect",
                    arguments={
                        "candidate_ref": candidate_ref,
                        "geometry_id": gid,
                        "parameter_names": parm_names,
                        "limit": 50,
                    },
                ),
                thread_id,
            )
        except Exception:
            continue
        if not res.ok or not isinstance(res.data, dict):
            err_code = str((res.data or {}).get("code") or "") if isinstance(res.data, dict) else ""
            err_text = str(res.error or "")
            if err_code in {"GEOMETRY_NOT_FOUND", "TARGET_NOT_FOUND"} or "does not exist" in err_text.lower() or "not found" in err_text.lower():
                for pin in pins:
                    conflicts.append(_conflict_entry(pin, "DELETED_OR_REPLACED"))
            continue
        rows = res.data.get("parameters") or []
        if not isinstance(rows, list):
            continue
        for pin in pins:
            locked = float(pin["value"])
            pin_id = str(pin.get("parm_id") or "").strip()
            pin_group, pin_sec = _norm_group_section(pin.get("group"))
            pin_parm = str(pin.get("parm") or "").strip()
            actual_val: float | None = None
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("value"), (int, float)):
                    continue
                row_id = str(row.get("parameter_ref") or row.get("id") or "").strip()
                if pin_id and row_id == pin_id:
                    actual_val = float(row["value"])
                    break
                if str(row.get("name") or "").strip() != pin_parm:
                    continue
                row_group, row_sec = _norm_group_section(row.get("group") or row.get("groupName"))
                if pin_sec is not None:
                    if row_sec == pin_sec and (not row_group or row_group == pin_group):
                        actual_val = float(row["value"])
                        break
                elif not pin_group or row_group == pin_group:
                    actual_val = float(row["value"])
                    break
            if actual_val is not None and _differs(locked, actual_val):
                conflicts.append(_conflict_entry(pin, round(actual_val, 6)))
    return conflicts


class PinnedParamGuardMiddleware(AgentMiddleware):
    """Suspend mutations touching user-pinned parameters into native HITL approval cards."""

    def __init__(self, owner: Any, pinned_parms: list[dict[str, Any]] | None, *, breaker: Any = None):
        super().__init__()
        self.owner = owner
        self.breaker = breaker
        self.pinned_parms = [dict(p) for p in (pinned_parms or []) if isinstance(p, dict)]

    def _reject_message(
        self,
        tool_call_id: str,
        tool_name: str,
        conflicts: list[dict[str, Any]],
        user_reason: str,
    ) -> ToolMessage:
        summary_reason = _format_conflict_reason(tool_name, conflicts)
        msg = (
            f"PINNED_PARM_REJECTED: User rejected modifying pinned parameter(s). {summary_reason}."
            + (f" User note: {user_reason}" if user_reason else "")
            + " Keep all pinned parameters at their locked values and revise your approach."
        )
        data = {
            "code": "PINNED_PARM_REJECTED",
            "effect_state": "no_change",
            "pinned_conflicts": conflicts,
            **({"user_reason": user_reason} if user_reason else {}),
        }
        return ToolMessage(
            content=json.dumps({"ok": False, "summary": msg, "data": data}, ensure_ascii=False),
            tool_call_id=tool_call_id,
            name=tool_name,
            status="error",
            artifact={"ok": False, "tool": tool_name, "call_id": tool_call_id, "data": data},
        )

    def wrap_tool_call(self, request, handler):
        if not self.pinned_parms:
            return handler(request)
        proposed = request.tool_call
        raw_name = str(proposed.get("name") or "")
        call_id = str(proposed.get("id") or "")
        raw_args = proposed.get("args") or {}

        if raw_name == "vsp_edit":
            try:
                resolved = resolve_call(self.owner.registry, ToolCall(name=raw_name, arguments=raw_args))
                check_args = resolved.arguments
            except ToolError:
                return handler(request)
            conflicts = find_vsp_edit_conflicts(check_args, self.pinned_parms)
            if conflicts:
                reason = _format_conflict_reason("vsp_edit", conflicts)
                decision = interrupt({
                    "type": "tool_approval",
                    "name": "vsp_edit",
                    "args": {**check_args, "pinned_conflicts": conflicts},
                    "tool_call_id": call_id,
                    "reason": reason,
                    "pinned_conflicts": conflicts,
                })
                approved, user_reason = _parse_decision(decision)
                if not approved:
                    return self._reject_message(call_id, raw_name, conflicts, user_reason)
            return handler(request)

        if raw_name == "vsp_python":
            result = handler(request)
            artifact = getattr(result, "artifact", None)
            if not isinstance(artifact, dict) or artifact.get("ok") is False:
                return result
            data = artifact.get("data")
            if not isinstance(data, dict):
                return result
            if data.get("snapshot_unchanged") is True:
                return result
            cand_ref = str(data.get("candidate_ref") or "")
            snap_ref = str(raw_args.get("snapshot_ref") or "")
            if not cand_ref or cand_ref == snap_ref:
                return result
            conflicts = _find_vsp_python_conflicts(self.owner, cand_ref, self.pinned_parms)
            if conflicts:
                reason = _format_conflict_reason("vsp_python", conflicts)
                decision = interrupt({
                    "type": "tool_approval",
                    "name": "vsp_python",
                    "args": {
                        "snapshot_ref": snap_ref,
                        "candidate_ref": cand_ref,
                        "label": raw_args.get("label"),
                        "pinned_conflicts": conflicts,
                    },
                    "tool_call_id": call_id,
                    "reason": reason,
                    "pinned_conflicts": conflicts,
                })
                approved, user_reason = _parse_decision(decision)
                if not approved:
                    # Evict rejected script from BreakerState cache so a subsequent retry cannot reuse it as ok=True.
                    code_str = raw_args.get("code")
                    if self.breaker is not None and isinstance(code_str, str):
                        py_key = (snap_ref, code_str.strip())
                        with self.breaker.lock:
                            self.breaker.python_code_runs.pop(py_key, None)
                    return self._reject_message(call_id, raw_name, conflicts, user_reason)
            return result

        return handler(request)
