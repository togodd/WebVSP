"""Shared OpenVSP native helpers for the isolated Linux OpenMP worker."""
from __future__ import annotations

import base64
import hashlib
import math
from typing import Any

import openvsp as vsp

from native_worker.config import DEFAULT_NCPU, HEADLINE_TOTALS, MAX_PRODUCT_BYTES


def vspaero_settings_container() -> str:
    """Resolve the native VSPAERO settings container even when legacy .vsp3 files name it 'Default'."""
    cid = vsp.FindContainer("VSPAEROSettings", 0)
    if cid:
        return cid
    for cand in vsp.FindContainers():
        if vsp.FindParm(cand, "MachStart", "VSPAERO") or vsp.FindParm(cand, "Sref", "VSPAERO"):
            return cand
    return ""


if not hasattr(vsp, "GetVSPAEROSettingsID"):
    vsp.GetVSPAEROSettingsID = vspaero_settings_container


def get_surfaces(gid: str) -> list[dict[str, Any]]:
    return [
        {"id": sid, "xsecs": [vsp.GetXSec(sid, i) for i in range(vsp.GetNumXSec(sid))]}
        for sid in vsp.GetXSecSurfIDVec(gid)
    ]


def resolve_container(container_id: str | None, container_name: str | None) -> str:
    """Resolve an explicit container ID or unambiguous container name (including VSPAEROSettings)."""
    if container_id:
        return container_id
    if container_name == "VSPAEROSettings":
        return vspaero_settings_container()
    matches = list(vsp.FindContainersWithName(str(container_name or "")))
    if len(matches) > 1:
        raise ValueError(f"Container name {container_name!r} is ambiguous ({len(matches)} containers)")
    return matches[0] if matches else ""


__all__ = [
    "DEFAULT_NCPU",
    "HEADLINE_TOTALS",
    "MAX_PRODUCT_BYTES",
    "RAW_NATIVE_WARNING",
    "WorkerDiagnosticError",
    "adv_link_output_readback",
    "collect_analysis_inputs",
    "collect_result_tree",
    "configuration_summary",
    "encode_product",
    "finite",
    "geom_tree",
    "get_surfaces",
    "near",
    "parm_info",
    "resolve_container",
    "resolve_mode",
    "result_object",
    "sanitize_json",
    "set_analysis_input",
    "sha256_bytes",
    "vspaero_settings_container",
]

RAW_NATIVE_WARNING = (
    "Raw native results in the configured model and analysis units. "
    "This receipt does not certify mesh quality, convergence, aircraft performance or structural strength."
)


class WorkerDiagnosticError(RuntimeError):
    """Structured native worker error preserving machine-readable diagnostics and repair hints."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "NATIVE_WORKER_FAILED",
        diagnostic: dict[str, Any] | None = None,
        next_action: str | None = None,
    ):
        super().__init__(f"{code}: {message}" if not message.startswith(f"{code}:") else message)
        self.code = code
        self.raw_message = message
        self.diagnostic = diagnostic or {}
        self.next_action = next_action


def finite(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def near(a: float, b: float, tol: float = 1e-9) -> bool:
    return finite(a) and finite(b) and abs(a - b) <= tol * max(1.0, abs(b))


def sanitize_json(obj: Any) -> Any:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, list):
        return [sanitize_json(v) for v in obj]
    if isinstance(obj, dict):
        return {k: sanitize_json(v) for k, v in obj.items()}
    return obj


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode_product(name: str, data: bytes) -> dict[str, Any]:
    return {
        "name": name,
        "snapshot_sha256": sha256_bytes(data),
        "snapshot_size": len(data),
        "snapshot_base64": base64.b64encode(data).decode("ascii"),
    }


def collect_analysis_inputs(analysis: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in vsp.GetAnalysisInputNames(analysis):
        t = vsp.GetAnalysisInputType(analysis, name)
        if t == vsp.INT_DATA:
            out[name] = list(vsp.GetIntAnalysisInput(analysis, name))
        elif t == vsp.DOUBLE_DATA:
            out[name] = list(vsp.GetDoubleAnalysisInput(analysis, name))
        elif t == vsp.STRING_DATA:
            out[name] = list(vsp.GetStringAnalysisInput(analysis, name))
        elif t == vsp.VEC3D_DATA:
            out[name] = [[float(p.x()), float(p.y()), float(p.z())] for p in vsp.GetVec3dAnalysisInput(analysis, name)]
    return out


def set_analysis_input(analysis: str, name: str, value: Any, explicit_type: str | None = None) -> None:
    t = vsp.GetAnalysisInputType(analysis, name)
    expected = {
        vsp.INT_DATA: "int",
        vsp.DOUBLE_DATA: "double",
        vsp.STRING_DATA: "string",
        vsp.VEC3D_DATA: "vec3d",
    }.get(t)
    if explicit_type is not None and expected is not None and explicit_type != expected:
        raise ValueError(f"Native type mismatch for {analysis}.{name}: expected {expected}, got {explicit_type}")
    if expected == "int" or (expected is None and explicit_type == "int"):
        raw_vals = value if isinstance(value, list) else [value]
        vals = []
        for v in raw_vals:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not float(v).is_integer():
                raise ValueError(f"Invalid integer value for {analysis}.{name}: {v!r}")
            vals.append(int(v))
        vsp.SetIntAnalysisInput(analysis, name, vals)
    elif expected == "double" or (expected is None and explicit_type == "double"):
        raw_vals = value if isinstance(value, list) else [value]
        vals_f = []
        for v in raw_vals:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                raise ValueError(f"Invalid double value for {analysis}.{name}: {v!r}")
            vals_f.append(float(v))
        vsp.SetDoubleAnalysisInput(analysis, name, vals_f)
    elif expected == "string" or (expected is None and explicit_type == "string"):
        vals_s = [str(v) for v in (value if isinstance(value, list) else [value])]
        vsp.SetStringAnalysisInput(analysis, name, vals_s)
    elif expected == "vec3d" or (expected is None and explicit_type == "vec3d"):
        raw_vecs = value
        if (
            isinstance(raw_vecs, (list, tuple))
            and len(raw_vecs) == 3
            and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in raw_vecs)
        ):
            raw_vecs = [raw_vecs]
        if not isinstance(raw_vecs, (list, tuple)) or not raw_vecs:
            raise ValueError(f"Invalid vec3d value for {analysis}.{name}: {value!r}")
        vecs = []
        for item in raw_vecs:
            if (
                not isinstance(item, (list, tuple))
                or len(item) != 3
                or any(isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(float(c)) for c in item)
            ):
                raise ValueError(f"Invalid vec3d triplet for {analysis}.{name}: {item!r}")
            vecs.append(vsp.vec3d(float(item[0]), float(item[1]), float(item[2])))
        vsp.SetVec3dAnalysisInput(analysis, name, vecs)
    else:
        raise ValueError(f"Unsupported native input {analysis}.{name}")


def result_object(res_id: str) -> dict[str, Any]:
    name = vsp.GetResultsName(res_id)
    fields = []
    for key in vsp.GetAllDataNames(res_id):
        dtype = vsp.GetResultsType(res_id, key)
        count = max(1, int(vsp.GetNumData(res_id, key)))
        for idx in range(count):
            if dtype == vsp.INT_DATA:
                val: Any = list(vsp.GetIntResults(res_id, key, idx))
            elif dtype == vsp.DOUBLE_DATA:
                val = list(vsp.GetDoubleResults(res_id, key, idx))
            elif dtype == vsp.STRING_DATA:
                val = list(vsp.GetStringResults(res_id, key, idx))
            elif dtype == vsp.VEC3D_DATA:
                val = [[p.x(), p.y(), p.z()] for p in vsp.GetVec3dResults(res_id, key, idx)]
            elif dtype == vsp.DOUBLE_MATRIX_DATA:
                val = [list(row) for row in vsp.GetDoubleMatResults(res_id, key, idx)]
            elif dtype == vsp.INT_MATRIX_DATA:
                val = [list(row) for row in vsp.GetIntMatResults(res_id, key, idx)]
            else:
                continue
            fields.append({"name": key, "type": int(dtype), "index": idx, "value": val})
    return {"id": res_id, "name": name, "fields": fields}


def collect_result_tree(root_id: str) -> dict[str, Any]:
    """Walk the full ResultsMgr child graph across every STRING_DATA entry (matches C++ LiveTreeAppend)."""
    seen: set[str] = set()
    objs: list[dict[str, Any]] = []
    truncated = False

    def _walk(rid: str, depth: int = 0) -> None:
        nonlocal truncated
        if not rid or rid in seen:
            return
        if depth > 8 or len(seen) >= 64:
            truncated = True
            return
        seen.add(rid)
        obj = result_object(rid)
        objs.append(obj)
        children: list[str] = []
        for fld in obj["fields"]:
            if fld["type"] == int(vsp.STRING_DATA) and isinstance(fld["value"], list):
                for cid in fld["value"]:
                    if isinstance(cid, str) and cid and cid not in seen and vsp.GetResultsName(cid):
                        if len(children) >= 64:
                            truncated = True
                            break
                        children.append(cid)
        for cid in children:
            _walk(cid, depth + 1)

    _walk(root_id)
    return {"root": root_id, "truncated": truncated, "objects": objs}


def _geom_world_origin(gid: str, parent_map: dict[str, str | None], cache: dict[str, list[float]], depth: int = 0) -> list[float]:
    if gid in cache:
        return cache[gid]
    if depth > 16:
        return [0.0, 0.0, 0.0]
    abs_flag_pid = vsp.FindParm(gid, "Abs_Or_Relitive_flag", "XForm")
    is_abs = bool(abs_flag_pid and int(round(vsp.GetParmVal(abs_flag_pid))) == 0)
    if is_abs:
        origin = []
        for axis in ("X_Location", "Y_Location", "Z_Location"):
            pid = vsp.FindParm(gid, axis, "XForm") or vsp.FindParm(gid, f"{axis[0]}_Rel_Location", "XForm")
            origin.append(float(vsp.GetParmVal(pid)) if pid else 0.0)
    else:
        rel = []
        for axis in ("X_Rel_Location", "Y_Rel_Location", "Z_Rel_Location"):
            pid = vsp.FindParm(gid, axis, "XForm")
            rel.append(float(vsp.GetParmVal(pid)) if pid else 0.0)
        parent = parent_map.get(gid)
        if parent and parent in parent_map:
            p_orig = _geom_world_origin(parent, parent_map, cache, depth + 1)
            origin = [p_orig[i] + rel[i] for i in range(3)]
        else:
            origin = rel
    cache[gid] = origin
    return origin


def geom_tree() -> list[dict[str, Any]]:
    raw_ids = list(vsp.FindGeoms())
    parent_map: dict[str, str | None] = {}
    for gid in raw_ids:
        parent = vsp.GetGeomParent(gid) or None
        parent_map[gid] = None if parent == "NONE" else parent
    origin_cache: dict[str, list[float]] = {}
    geoms = []
    for gid in raw_ids:
        name = vsp.GetGeomName(gid)
        gtype = vsp.GetGeomTypeName(gid)
        geoms.append({
            "id": gid,
            "type": gtype,
            "name": name,
            "parent": parent_map[gid],
            "origin": _geom_world_origin(gid, parent_map, origin_cache),
        })
    return geoms


def resolve_mode(mode_id: str | None) -> tuple[int | None, int | None]:
    if not mode_id:
        return None, None
    modes = list(vsp.GetAllModes())
    if mode_id not in modes:
        raise ValueError(f"Unknown native Mode: {mode_id}")
    normal_pid = vsp.FindParm(mode_id, "NormalSet", "Sets")
    degen_pid = vsp.FindParm(mode_id, "DegenSet", "Sets")
    normal_set = int(round(vsp.GetParmVal(normal_pid))) if normal_pid else -1
    degen_set = int(round(vsp.GetParmVal(degen_pid))) if degen_pid else -1
    return normal_set, degen_set


def parm_info(pid: str) -> dict[str, Any]:
    val = vsp.GetParmVal(pid)
    lo = vsp.GetParmLowerLimit(pid)
    hi = vsp.GetParmUpperLimit(pid)
    return {
        "id": pid,
        "name": vsp.GetParmName(pid),
        "group": vsp.GetParmDisplayGroupName(pid),
        "groupName": vsp.GetParmGroupName(pid),
        "container": vsp.GetParmContainer(pid),
        "type": int(vsp.GetParmType(pid)),
        "active": bool(vsp.GetParmActiveFlag(pid)),
        "lower": float(lo) if finite(lo) else None,
        "upper": float(hi) if finite(hi) else None,
        "value": float(val) if finite(val) else None,
    }


def configuration_summary() -> dict[str, Any]:
    """Compact summary of native AdvLinks, VarPreset groups, and Modes for vehicle_summary."""
    adv_links = []
    for idx, name in enumerate(list(vsp.GetAdvLinkNames())[:32]):
        in_map = dict(zip(vsp.GetAdvLinkInputNames(idx), vsp.GetAdvLinkInputParms(idx), strict=False))
        out_map = dict(zip(vsp.GetAdvLinkOutputNames(idx), vsp.GetAdvLinkOutputParms(idx), strict=False))
        code = str(vsp.GetAdvLinkCode(idx) or "").strip()
        adv_links.append({"index": idx, "name": name, "inputs": in_map, "outputs": out_map, "code": code[:200]})
    var_presets = []
    for gid in list(vsp.GetVarPresetGroups())[:32]:
        sids = list(vsp.GetVarPresetSettings(gid))
        var_presets.append({
            "id": gid,
            "name": vsp.GetGroupName(gid),
            "settings": [{"id": sid, "name": vsp.GetSettingName(sid)} for sid in sids[:32]],
        })
    modes = []
    for mid in list(vsp.GetAllModes())[:32]:
        npid = vsp.FindParm(mid, "NormalSet", "Sets")
        dpid = vsp.FindParm(mid, "DegenSet", "Sets")
        modes.append({
            "id": mid,
            "name": vsp.GetModeName(mid),
            "geom_set": int(round(vsp.GetParmVal(npid))) if npid else -1,
            "thin_geom_set": int(round(vsp.GetParmVal(dpid))) if dpid else -1,
        })
    return {"adv_links": adv_links, "var_presets": var_presets, "modes": modes}


def adv_link_output_readback() -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Read post-update values of every AdvLink output parameter plus native configuration counts."""
    names = list(vsp.GetAdvLinkNames())
    readback: list[dict[str, Any]] = []
    for idx, link_name in enumerate(names[:32]):
        for var, pid in zip(vsp.GetAdvLinkOutputNames(idx), vsp.GetAdvLinkOutputParms(idx), strict=False):
            if not vsp.ValidParm(pid):
                continue
            cid = vsp.GetParmContainer(pid)
            val = vsp.GetParmVal(pid)
            readback.append({
                "link": link_name,
                "var": var,
                "parameter_ref": pid,
                "container_id": cid,
                "container_name": vsp.GetContainerName(cid) if cid else "",
                "group": vsp.GetParmDisplayGroupName(pid),
                "name": vsp.GetParmName(pid),
                "value": float(val) if finite(val) else None,
            })
    counts = {
        "geoms": len(vsp.FindGeoms()),
        "adv_links": len(names),
        "var_preset_groups": len(vsp.GetVarPresetGroups()),
        "modes": len(vsp.GetAllModes()),
    }
    return readback, counts
