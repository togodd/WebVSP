"""Helper operations for atomic candidate editing (vsp_edit) on native OpenVSP."""
from __future__ import annotations

import re
from typing import Any

import openvsp as vsp

from native_worker.common import finite, near, parm_info

_PANEL_INPUTS = frozenset({
    "Taper", "Sweep", "Sweep_Location", "Sec_Sweep", "Sec_Sweep_Location",
    "Dihedral", "Root_Chord", "Tip_Chord", "Avg_Chord", "Span", "Area",
    "Aspect", "Twist", "Twist_Location",
})
_WING_PANEL_DRIVERS = _PANEL_INPUTS - {"Twist", "Twist_Location"}


def get_surfaces(gid: str) -> list[dict[str, Any]]:
    return [{"id": sid, "xsecs": [vsp.GetXSec(sid, i) for i in range(vsp.GetNumXSec(sid))]}
            for sid in vsp.GetXSecSurfIDVec(gid)]


def section_id_for(gid: str, section: dict[str, Any]) -> str:
    surfs = get_surfaces(gid)
    si, xi = int(section["surface_index"]), int(section["section_index"])
    if si >= len(surfs) or xi >= len(surfs[si]["xsecs"]):
        raise ValueError(f"Cross-section {xi} does not exist on surface {si}")
    return surfs[si]["xsecs"][xi]


def resolve_target(target: dict[str, Any], refs: dict[str, str], ids: set[str], names: dict[str, str]) -> str:
    if "name" in target:
        wanted = str(target["name"]).lower()
        matches = [gid for gid, nm in names.items() if nm.lower() == wanted]
        if not matches:
            raise ValueError(f"No geometry named {target['name']}")
        if len(matches) != 1:
            raise ValueError(f"Multiple geometries named {target['name']}")
        return matches[0]
    gid = target.get("geometry_id") if "geometry_id" in target else refs.get(str(target.get("ref") or ""))
    if not gid or gid not in ids:
        raise ValueError("Target geometry does not exist in this build")
    return gid


def find_parm_owner(parm_ref: str) -> str:
    for gid in vsp.FindGeoms():
        if parm_ref in vsp.GetGeomParmIDs(gid):
            return gid
    raise ValueError(f"Parameter {parm_ref} does not belong to any geometry in the frozen model")


def apply_set_parameter(
    op: dict[str, Any], gid: str, checks: list[dict[str, Any]], unchanged: list[str],
) -> tuple[dict[str, Any], bool]:
    parm_spec = op["parameter"]
    station = dict(op["section"]) if op.get("section") else None
    sec_res = "explicit" if station else None
    spelled = str(parm_spec.get("group") or "")
    m = re.fullmatch(r"(XSec|XSecCurve|WingSect|Section)_(\d+)", spelled)
    if m:
        s_idx = int(m.group(2))
        if station and (station["surface_index"] != 0 or station["section_index"] != s_idx):
            raise ValueError(f"Conflicting section selector: {spelled}")
        station = station or {"surface_index": 0, "section_index": s_idx}
        sec_res = sec_res or "group_suffix"
        parm_spec = {**parm_spec, "group": "XSecCurve" if m.group(1) == "XSecCurve" else "XSec"}

    gtype = vsp.GetGeomTypeName(gid).upper()
    pname = parm_spec.get("name")
    if gtype == "WING" and station == {"surface_index": 0, "section_index": 0} and pname in _WING_PANEL_DRIVERS:
        station = {"surface_index": 0, "section_index": 1}
        sec_res = "ghost_panel_redirect"
    if not station and pname in _PANEL_INPUTS and spelled in ("", "XSec") and gtype == "WING":
        surfs = get_surfaces(gid)
        if len(surfs) == 1 and len(surfs[0]["xsecs"]) == 2:
            station = {"surface_index": 0, "section_index": 1}
            sec_res = "single_wing_panel"

    sec_id = section_id_for(gid, station) if station else None
    pids = list(vsp.GetXSecParmIDs(sec_id) if sec_id else vsp.GetGeomParmIDs(gid))
    rows = [parm_info(p) for p in pids]
    if "parameter_ref" in parm_spec:
        matches = [r for r in rows if r["id"] == parm_spec["parameter_ref"]]
    else:
        grp = parm_spec.get("group")
        matches = [r for r in rows if r["name"] == pname and (not grp or r["group"] == grp or r["groupName"] == grp)]
    if len(matches) != 1:
        raise ValueError(f"Parameter {parm_spec} matched {len(matches)} native parameters")
    p = matches[0]
    if not p["active"] or not finite(p["value"]):
        raise ValueError(f"{p['name']} is inactive or unreadable")

    if op.get("delta") is not None:
        target_val = float(p["value"]) + float(op["delta"])
    elif op.get("delta_percent") is not None:
        target_val = float(p["value"]) * (1.0 + float(op["delta_percent"]) / 100.0)
    else:
        target_val = float(op["value"])
    if not finite(target_val):
        raise ValueError(f"{p['name']} needs a finite number")
    if (p["lower"] is not None and target_val < p["lower"]) or (p["upper"] is not None and target_val > p["upper"]):
        raise ValueError(f"{p['name']} = {target_val} is outside native limits {p['lower']}..{p['upper']}")

    co_adjusted = None
    if p["name"] in ("Sweep_Location", "Sec_Sweep_Location"):
        other = "Sec_Sweep_Location" if p["name"] == "Sweep_Location" else "Sweep_Location"
        peer = next((r for r in rows if r["name"] == other and r["container"] == p["container"]), None)
        if peer and finite(peer["value"]) and abs(peer["value"] - target_val) < 0.001:
            partner = 0.0 if target_val >= 0.5 else 1.0
            vsp.SetParmValUpdate(peer["id"], partner)
            vsp.Update()
            after_peer = parm_info(peer["id"])
            co_adjusted = {
                "parameter_ref": peer["id"], "name": peer["name"],
                "previous": peer["value"], "actual": after_peer["value"],
                "requested": partner, "recomputed": False,
            }

    if abs(float(p["value"]) - target_val) <= 1e-9:
        unchanged.append(p["name"])
        written_flag = False
        actual = float(p["value"])
    else:
        vsp.SetParmValUpdate(p["id"], target_val)
        vsp.Update()
        actual = float(vsp.GetParmVal(p["id"]))
        written_flag = True
    recomputed = not near(actual, target_val, 1e-9)
    if not recomputed:
        checks.append({"id": p["id"], "name": p["name"], "value": target_val})
    read_p = {
        "parameter_ref": p["id"], "name": p["name"], "group": p["group"],
        "groupName": p["groupName"], "container": p["container"],
        "previous": p["value"], "actual": actual, "requested": target_val, "recomputed": recomputed,
    }
    entry: dict[str, Any] = {
        "kind": "set_parameter", "geometry_id": gid,
        **({"section_id": sec_id} if sec_id else {}),
        "parameters": [read_p, *([co_adjusted] if co_adjusted else [])],
        **({"resolved_section": station, "section_resolution": sec_res} if station else {}),
    }
    return entry, written_flag or bool(co_adjusted)


def apply_add_parm_link(op: dict[str, Any]) -> dict[str, Any]:
    src, dst = op["source"], op["destination"]
    scale, offset = float(op.get("scale", 1.0)), float(op.get("offset", 0.0))
    if src == dst or not vsp.ValidParm(src) or not vsp.ValidParm(dst):
        raise ValueError("Invalid parameter link endpoints")
    s_info, d_info = parm_info(src), parm_info(dst)
    if not finite(s_info["value"]) or not d_info["active"]:
        raise ValueError("Invalid native link")
    lid = vsp.AddParmLink(src, dst)
    if not lid:
        raise ValueError("Native parameter link was refused")
    vsp.SetParmLinkScaleFlag(lid, True)
    vsp.SetParmLinkOffsetFlag(lid, True)
    sp = vsp.FindParm(lid, "Scale", "Link")
    op_p = vsp.FindParm(lid, "Offset", "Link")
    if sp:
        vsp.SetParmVal(sp, scale)
    if op_p:
        vsp.SetParmVal(op_p, offset)
    vsp.Update()
    actual = float(vsp.GetParmVal(dst))
    expected = float(s_info["value"]) * scale + offset
    if not near(actual, expected, 1e-9):
        raise ValueError("Native link readback mismatch or target limits clamped the relation")
    return {
        "kind": "add_parm_link",
        "details": {"source": src, "target": dst, "scale": scale, "offset": offset, "actual": actual},
        "parameters": [
            {"parameter_ref": src, "name": s_info["name"], "previous": s_info["value"], "requested": s_info["value"], "actual": s_info["value"]},
            {"parameter_ref": dst, "name": d_info["name"], "previous": d_info["value"], "requested": expected, "actual": actual},
        ],
    }


def apply_set_geom_set(op: dict[str, Any], gid: str) -> dict[str, Any]:
    count = vsp.GetNumSets()
    names = [vsp.GetSetName(i) for i in range(count)]
    req_name = op.get("name")
    enabled = bool(op["enabled"])
    matches = [i for i, nm in enumerate(names) if req_name is not None and nm == req_name]
    if len(matches) > 1 or any(i < 3 for i in matches):
        raise ValueError("Use a unique native user set name")
    idx = op.get("set_index") if op.get("set_index") is not None else (matches[0] if matches else None)
    if idx is None and req_name and enabled:
        idx = next((s for s in range(3, count) if names[s] == f"Set_{s - 3}" and not vsp.GetGeomSetAtIndex(s)), None)
    if idx is None or not isinstance(idx, int) or idx < 3 or idx >= count:
        raise ValueError("No matching or unused native user set")
    prev_members = list(vsp.GetGeomSetAtIndex(idx))
    prev_name = names[idx]
    if req_name is not None and prev_name != req_name:
        if not enabled or prev_members or prev_name != f"Set_{idx - 3}":
            raise ValueError("Set naming requires an unused default slot")
        vsp.SetSetName(idx, req_name)
    vsp.SetSetFlag(gid, idx, enabled)
    vsp.Update()
    actual = list(vsp.GetGeomSetAtIndex(idx))
    return {
        "kind": "set_geom_set", "geometry_id": gid,
        "details": {"set_index": idx, "enabled": gid in actual, "name": vsp.GetSetName(idx),
                    "previous_enabled": gid in prev_members, "previous_name": prev_name},
    }


def apply_rescale_wing(op: dict[str, Any], gid: str, checks: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [parm_info(p) for p in vsp.GetGeomParmIDs(gid)]
    def _one(nm: str) -> dict[str, Any]:
        m = [r for r in rows if r["name"] == nm]
        if len(m) != 1 or not finite(m[0]["value"]):
            raise ValueError(f"Missing unique native wing dimension {nm}")
        return m[0]
    span_p, area_p, chord_p = _one("TotalProjectedSpan"), _one("TotalArea"), _one("TotalChord")
    req_span = float(op["projected_span"])
    req_area = float(op["area"]) if op.get("area") is not None else float(area_p["value"])
    if not near(float(span_p["value"]), req_span, 1e-9):
        vsp.SetParmValUpdate(span_p["id"], req_span)
        vsp.Update()
    a_after, c_after = float(vsp.GetParmVal(area_p["id"])), float(vsp.GetParmVal(chord_p["id"]))
    vsp.SetParmValUpdate(chord_p["id"], c_after * req_area / a_after)
    vsp.Update()
    s_act, a_act, c_act = float(vsp.GetParmVal(span_p["id"])), float(vsp.GetParmVal(area_p["id"])), float(vsp.GetParmVal(chord_p["id"]))
    if not near(s_act, req_span, 1e-5) or not near(a_act, req_area, 1e-5) or c_act <= 0:
        raise ValueError("Native wing span/area preservation failed")
    checks.extend([
        {"id": span_p["id"], "name": "TotalProjectedSpan", "value": s_act},
        {"id": area_p["id"], "name": "TotalArea", "value": a_act},
        {"id": chord_p["id"], "name": "TotalChord", "value": c_act},
    ])
    return {
        "kind": "rescale_wing", "geometry_id": gid,
        "details": {"previous_projected_span": span_p["value"], "previous_area": area_p["value"],
                    "previous_total_chord": chord_p["value"], "projected_span": s_act, "area": a_act, "total_chord": c_act},
    }
