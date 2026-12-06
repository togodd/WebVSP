"""Model creation, Python execution, and atomic candidate editing for native OpenVSP."""
from __future__ import annotations

import base64
import contextlib
import io
from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import (
    adv_link_output_readback,
    finite,
    geom_tree,
    near,
    parm_info,
    sha256_bytes,
    vspaero_settings_container,
)
from native_worker.ops_edit_helpers import (
    apply_add_parm_link,
    apply_rescale_wing,
    apply_set_geom_set,
    apply_set_parameter,
    find_parm_owner,
    get_surfaces,
    resolve_target,
    section_id_for,
)

_HEADLINE_TOTALS = ("TotalSpan", "TotalArea", "TotalLength", "TotalChord", "TotalAR", "TotalProjectedSpan")


def run_blank(workdir: Path) -> dict[str, Any]:
    vsp.ClearVSPModel()
    vsp.Update()
    out_path = workdir / "blank.vsp3"
    vsp.WriteVSPFile(str(out_path), vsp.SET_ALL)
    out_bytes = out_path.read_bytes()
    return {
        "geometry_count": len(vsp.FindGeoms()),
        "geometry_types": list(vsp.GetGeomTypes()),
        "snapshot_sha256": sha256_bytes(out_bytes),
        "snapshot_size": len(out_bytes),
        "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"),
    }


def run_python(snapshot_path: Path, args: dict[str, Any], workdir: Path) -> dict[str, Any]:
    vsp.SetVSPAEROPath("/usr/local/bin")
    vsp.ClearVSPModel()
    vsp.ReadVSPFile(str(snapshot_path))
    vsp.Update()
    stdout_buf = io.StringIO()
    code = str(args.get("code") or "")
    ns: dict[str, Any] = {"__name__": "__main__"}
    with contextlib.redirect_stdout(stdout_buf):
        exec(compile(code, "<vsp_python>", "exec"), ns, ns)
    vsp.Update()
    out_path = workdir / "python-candidate.vsp3"
    vsp.WriteVSPFile(str(out_path), vsp.SET_ALL)
    out_bytes = out_path.read_bytes()
    geoms = geom_tree()
    model_summary, summary_error = None, None
    try:
        import vspkit
        model_summary = vspkit.model_summary()
    except Exception as exc:
        summary_error = str(exc)
    return {
        "snapshot_sha256": sha256_bytes(out_bytes),
        "snapshot_size": len(out_bytes),
        "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"),
        "geometry_count": len(geoms),
        "geometry_types": list(vsp.GetGeomTypes()),
        "geometries": geoms,
        "stdout": stdout_buf.getvalue()[:32000],
        "value": "",
        "profile": None,
        "model_summary": model_summary,
        "summary_error": summary_error,
        "solver_launches": 0,
    }


def _apply_batch_or_props(op: dict[str, Any], gid: str, checks: list[dict[str, Any]]) -> tuple[dict[str, Any], bool]:
    kind = op["kind"]
    rows = [parm_info(p) for p in vsp.GetGeomParmIDs(gid)]
    by_id = {r["id"]: r for r in rows}
    if kind == "batch_set_parameters":
        pairs = [(item["parameter_ref"], float(item["value"])) for item in op["values"]]
        if any(pid not in by_id for pid, _ in pairs):
            raise ValueError("Batch parameter does not belong to the selected geometry")
        details: dict[str, Any] = {}
    elif kind == "set_mass_props":
        allowed = {"Density", "Mass_Area", "Shell_Flag", "PointMass", "CGx", "CGy", "CGz", "Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz"}
        props = op["properties"]
        if any(k not in allowed for k in props):
            raise ValueError("Unknown native mass property")
        pairs = []
        for k, val in props.items():
            m = [r for r in rows if r["name"] == k and r["groupName"] == "Mass_Props"]
            if len(m) != 1:
                raise ValueError(f"Native property {k} is missing or ambiguous")
            pairs.append((m[0]["id"], float(val)))
        details = {"units": "Native model mass and length units; no density or equipment assumptions inferred"}
    else:  # transform_geometry
        vals: dict[str, float] = {}
        if op.get("translation") is not None:
            for axis, v in zip("XYZ", op["translation"]):
                vals[f"{axis}_Rel_Location"] = float(v)
        if op.get("rotation_deg") is not None:
            for axis, v in zip("XYZ", op["rotation_deg"]):
                vals[f"{axis}_Rel_Rotation"] = float(v)
        pairs = []
        for k, val in vals.items():
            m = [r for r in rows if r["name"] == k]
            if len(m) != 1:
                raise ValueError(f"Native property {k} is missing or ambiguous")
            pairs.append((m[0]["id"], val))
        details = {}

    writes = [(pid, val) for pid, val in pairs if by_id[pid]["value"] != val]
    for pid, val in writes:
        info = by_id[pid]
        if not info["active"] or not finite(val) or (info["lower"] is not None and val < info["lower"]) or (info["upper"] is not None and val > info["upper"]):
            raise ValueError(f"Invalid, inactive, or out-of-range batch parameter {info['name']}")
    for pid, val in writes:
        vsp.SetParmVal(pid, val)
    if writes:
        vsp.Update()
    parameters = []
    for pid, val in pairs:
        info = by_id[pid]
        actual = float(vsp.GetParmVal(pid))
        parameters.append({
            "parameter_ref": pid, "name": info["name"],
            "previous": info["value"], "requested": val, "actual": actual,
            "recomputed": not near(actual, val, 1e-9),
        })
        checks.append({"id": pid, "name": info["name"], "value": val})
    return {"kind": kind, "geometry_id": gid, "parameters": parameters, "details": details}, bool(writes)


def run_candidate_create(snapshot_path: Path, snapshot_sha: str, args: dict[str, Any], workdir: Path) -> dict[str, Any]:
    operations = args.get("operations") or []
    if not operations:
        raise ValueError("No operations supplied for candidate_create")
    refs: dict[str, str] = {}
    geoms = geom_tree()
    ids = {g["id"] for g in geoms}
    names = {g["id"]: g["name"] for g in geoms}
    checks: list[dict[str, Any]] = []
    unchanged: list[str] = []
    readback: list[dict[str, Any]] = []
    any_mutated = False
    pre_adv_rows, _ = adv_link_output_readback()
    pre_adv_vals = {
        row["parameter_ref"]: row["value"]
        for row in pre_adv_rows
        if row.get("parameter_ref") and row.get("value") is not None
    }

    for op in operations:
        kind = op["kind"]
        if kind == "set_parameter":
            gid = resolve_target(op["target"], refs, ids, names) if op.get("target") else find_parm_owner(op["parameter"]["parameter_ref"])
            entry, mutated = apply_set_parameter(op, gid, checks, unchanged)
            any_mutated = any_mutated or mutated
            readback.append(entry)
        elif kind == "set_container_parameter":
            cname_req = op.get("container_name")
            cid = op.get("container_id") or (vspaero_settings_container() if cname_req == "VSPAEROSettings" else vsp.FindContainer(cname_req, 0))
            c_rows = [parm_info(p) for p in vsp.FindContainerParmIDs(cid)]
            pspec = op["parameter"]
            matches = [r for r in c_rows if (r["id"] == pspec["parameter_ref"] if "parameter_ref" in pspec else (r["name"] == pspec["name"] and (not pspec.get("group") or r["groupName"] == pspec["group"] or r["group"] == pspec["group"])))]
            if len(matches) != 1:
                raise ValueError(f"Container parameter matched {len(matches)} native parameters")
            before = matches[0]
            val = float(op["value"])
            if not before["active"] or not finite(val) or (before["lower"] is not None and val < before["lower"]) or (before["upper"] is not None and val > before["upper"]):
                raise ValueError(f"Container parameter {before['name']} is inactive or outside limits")
            if before["value"] != val:
                vsp.SetParmValUpdate(before["id"], val)
                vsp.Update()
                any_mutated = True
            after = parm_info(before["id"])
            if not near(after["value"], val, 1e-9):
                raise ValueError("Native container parameter readback mismatch")
            checks.append({"id": before["id"], "name": before["name"], "value": val})
            cname = op.get("container_name") if op.get("container_name") == "VSPAEROSettings" else vsp.GetContainerName(cid)
            readback.append({
                "kind": kind, "container_id": cid, "container_name": cname,
                "parameters": [{"parameter_ref": before["id"], "name": before["name"], "previous": before["value"],
                                "actual": after["value"], "requested": val, "container": cid,
                                "groupName": before["groupName"], "group": before["group"]}],
            })
        elif kind in ("batch_set_parameters", "set_mass_props", "transform_geometry"):
            gid = resolve_target(op["target"], refs, ids, names)
            entry, mutated = _apply_batch_or_props(op, gid, checks)
            any_mutated = any_mutated or mutated
            readback.append(entry)
        elif kind == "rename_geometry":
            gid = resolve_target(op["target"], refs, ids, names)
            prev = names.get(gid)
            vsp.SetGeomName(gid, op["name"])
            if vsp.GetGeomName(gid) != op["name"]:
                raise ValueError("OpenVSP did not rename the geometry")
            names[gid] = op["name"]
            any_mutated = any_mutated or (prev != op["name"])
            readback.append({"kind": kind, "geometry_id": gid, "name": op["name"], "details": {"previous_name": prev}})
        elif kind == "set_geom_set":
            gid = resolve_target(op["target"], refs, ids, names)
            readback.append(apply_set_geom_set(op, gid))
            any_mutated = True
        elif kind == "set_driver_group":
            gid = resolve_target(op["target"], refs, ids, names)
            si, drv = int(op["section_index"]), [int(d) for d in op["drivers"]]
            prev_drv = list(vsp.GetDriverGroup(gid, si))
            vsp.SetDriverGroup(gid, si, drv[0], drv[1], drv[2])
            vsp.Update()
            act_drv = list(vsp.GetDriverGroup(gid, si))
            if act_drv != drv:
                raise ValueError("Native driver combination is invalid or was recomputed")
            any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "details": {"section_index": si, "drivers": act_drv, "previous_drivers": prev_drv}})
        elif kind == "rescale_wing":
            gid = resolve_target(op["target"], refs, ids, names)
            readback.append(apply_rescale_wing(op, gid, checks))
            any_mutated = True
        elif kind == "add_parm_link":
            readback.append(apply_add_parm_link(op))
            any_mutated = True
        elif kind == "add_geometry":
            parent = resolve_target(op["parent"], refs, ids, names) if op.get("parent") else ""
            gid = vsp.AddGeom(op["type"], parent)
            if op.get("name"):
                vsp.SetGeomName(gid, op["name"])
            vsp.Update()
            refs[op["ref"]] = gid
            ids.add(gid)
            names[gid] = vsp.GetGeomName(gid)
            any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "ref": op["ref"], "name": names[gid], "type": vsp.GetGeomTypeName(gid)})
        elif kind == "delete_geometry":
            gid = resolve_target(op["target"], refs, ids, names)
            vsp.DeleteGeom(gid)
            vsp.Update()
            ids.discard(gid)
            names.pop(gid, None)
            any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "parameters": []})
        elif kind == "reparent_geometry":
            gid = resolve_target(op["target"], refs, ids, names)
            parent = resolve_target(op["parent"], refs, ids, names) if op.get("parent") else ""
            vsp.SetGeomParent(gid, parent)
            vsp.Update()
            any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "parameters": []})
        elif kind == "set_section_shape":
            gid = resolve_target(op["target"], refs, ids, names)
            sec_id = section_id_for(gid, op["section"])
            if vsp.GetXSecShape(sec_id) != int(op["shape"]):
                vsp.ChangeXSecShape(vsp.GetXSecSurf(gid, int(op["section"]["surface_index"])), int(op["section"]["section_index"]), int(op["shape"]))
                vsp.Update()
                any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "section_id": sec_id, "parameters": []})
        elif kind == "add_section":
            gid = resolve_target(op["target"], refs, ids, names)
            surfs = get_surfaces(gid)
            xsecs = surfs[0]["xsecs"]
            idx = int(op["index"]) if op.get("index") is not None else len(xsecs) - 1
            shape = int(op["shape"]) if op.get("shape") is not None else vsp.GetXSecShape(xsecs[idx])
            vsp.InsertXSec(gid, idx - 1, shape)
            vsp.Update()
            new_id = get_surfaces(gid)[0]["xsecs"][idx]
            any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "section_id": new_id, "details": {"index": idx, "shape": shape}})
        elif kind == "delete_section":
            gid = resolve_target(op["target"], refs, ids, names)
            sec_id = section_id_for(gid, op["section"])
            vsp.CutXSec(gid, int(op["section"]["section_index"]))
            vsp.Update()
            any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "section_id": sec_id, "parameters": []})
        else:
            raise ValueError(f"Unsupported native candidate_create operation: {kind}")

    drifted = []
    for chk in checks:
        val = float(vsp.GetParmVal(chk["id"])) if vsp.ValidParm(chk["id"]) else None
        if val is None or not near(val, chk["value"], 1e-9):
            drifted.append({"name": chk["name"], "requested": chk["value"], "effective": val})

    totals = []
    for g in geom_tree():
        t_vals = {}
        for p in vsp.GetGeomParmIDs(g["id"]):
            nm = vsp.GetParmName(p)
            if nm in _HEADLINE_TOTALS:
                v = vsp.GetParmVal(p)
                if finite(v):
                    t_vals[nm] = float(v)
        if t_vals:
            totals.append({"id": g["id"], "name": g["name"], "totals": t_vals})

    if not any_mutated:
        out_bytes = snapshot_path.read_bytes()
        out_sha = snapshot_sha
    else:
        out_path = workdir / "candidate.vsp3"
        vsp.WriteVSPFile(str(out_path), vsp.SET_ALL)
        out_bytes = out_path.read_bytes()
        out_sha = sha256_bytes(out_bytes)
    adv_readback, cfg_counts = adv_link_output_readback()
    for row in adv_readback:
        prev = pre_adv_vals.get(row.get("parameter_ref"))
        if prev is not None:
            row["previous"] = prev
    return {
        "snapshot_sha256": out_sha,
        "snapshot_size": len(out_bytes),
        "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"),
        "geometry_count": len(vsp.FindGeoms()),
        "readback": readback,
        **({"totals": totals} if totals else {}),
        **({"adv_link_readback": adv_readback} if adv_readback else {}),
        "configuration_counts": cfg_counts,
        **({"changed_after_write": drifted} if drifted else {}),
        **({"already_at_value": unchanged} if unchanged else {}),
    }
