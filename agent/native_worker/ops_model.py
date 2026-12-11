"""Model creation, Python execution, and atomic candidate editing for native OpenVSP."""
from __future__ import annotations

import base64
import binascii
import contextlib
import difflib
import hashlib
import io
import os
import re
import traceback
import types
from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import (
    HEADLINE_TOTALS,
    WorkerDiagnosticError,
    adv_link_output_readback,
    finite,
    geom_tree,
    near,
    parm_info,
    resolve_container,
    sha256_bytes,
)
from native_worker.config import VSPAERO_BIN_DIR, set_components_dir
from native_worker.ops_edit_helpers import (
    apply_add_parm_link,
    apply_set_geom_set,
    apply_set_parameter,
    find_parm_owner,
    resolve_target,
)

_HEADLINE_TOTALS = HEADLINE_TOTALS
_MAX_STAGED_COMPONENTS = 20
_MAX_STAGED_COMPONENT_BYTES = 50 * 1024 * 1024
_COMPONENT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _stage_saved_components(workdir: Path, args: dict[str, Any], code: str) -> Path | None:
    """Stage bounded saved .vsp3 components as read-only files before user code runs."""
    raw_components = args.get("components") or []
    if not isinstance(raw_components, list):
        raise ValueError("COMPONENT_STAGING_INVALID: components must be a list")
    if len(raw_components) > _MAX_STAGED_COMPONENTS:
        raise ValueError(f"COMPONENT_STAGING_LIMIT: at most {_MAX_STAGED_COMPONENTS} saved components may be staged")
    if not raw_components and "insert_vsp3_component" not in code:
        return None

    root = workdir / "components"
    if root.is_symlink():
        raise ValueError("COMPONENT_STAGING_INVALID: symlinks are forbidden in the component sandbox")
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    scope_dirs: list[Path] = []
    seen: set[tuple[str, str]] = set()
    total = 0
    for item in raw_components:
        if not isinstance(item, dict):
            raise ValueError("COMPONENT_STAGING_INVALID: each saved component must be an object")
        scope = item.get("scope")
        component_id = item.get("component_id")
        if scope not in {"project", "global"}:
            raise ValueError("COMPONENT_STAGING_INVALID: component scope must be 'project' or 'global'")
        if not isinstance(component_id, str) or not _COMPONENT_ID.fullmatch(component_id):
            raise ValueError("COMPONENT_STAGING_INVALID: invalid component_id")
        key = (scope, component_id)
        if key in seen:
            raise ValueError("COMPONENT_STAGING_INVALID: duplicate saved component")
        seen.add(key)
        encoded = item.get("content_base64")
        if not isinstance(encoded, str) or not encoded:
            raise ValueError("COMPONENT_STAGING_INVALID: component content_base64 is required")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("COMPONENT_STAGING_INVALID: component content_base64 is invalid") from error
        size = item.get("size_bytes", len(raw))
        if type(size) is not int or size != len(raw) or size <= 0:
            raise ValueError("COMPONENT_STAGING_INVALID: component size mismatch")
        total += size
        if total > _MAX_STAGED_COMPONENT_BYTES:
            raise ValueError("COMPONENT_STAGING_LIMIT: saved components exceed the 50 MB staging limit")
        digest = hashlib.sha256(raw).hexdigest()
        expected_sha = item.get("sha256")
        if expected_sha is not None and expected_sha != digest:
            raise ValueError("COMPONENT_INTEGRITY_MISMATCH: saved component SHA-256 mismatch")

        scope_dir = root / scope
        if scope_dir.is_symlink():
            raise ValueError("COMPONENT_STAGING_INVALID: symlinks are forbidden in the component sandbox")
        if not scope_dir.exists():
            scope_dir.mkdir(mode=0o700)
            scope_dirs.append(scope_dir)
        elif scope_dir not in scope_dirs:
            scope_dir.chmod(0o700)
            scope_dirs.append(scope_dir)
        target = scope_dir / f"{component_id}.vsp3"
        if target.is_symlink():
            raise ValueError("COMPONENT_STAGING_INVALID: symlinks are forbidden in the component sandbox")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(target, flags, 0o444)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        target.chmod(0o444)
    # Lock directories read-only ONLY after all files are written.
    for scope_dir in scope_dirs:
        scope_dir.chmod(0o555)
    root.chmod(0o555)
    return root


def _unlock_staged_components(root: Path | None) -> None:
    """Restore write permission on staged dirs so outer job cleanup never leaks /tmp."""
    if root is None or not root.exists():
        return
    try:
        root.chmod(0o700)
        for child in root.iterdir():
            if child.is_dir() and not child.is_symlink():
                child.chmod(0o700)
    except OSError:
        pass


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


_MULTI_ID_RECEIPT_KEYS = frozenset({"subsurface_id", "group_id", "disk_id", "xsec_id", "result_id"})


def _is_pure_geom_dict(val: Any) -> bool:
    return (
        isinstance(val, dict)
        and isinstance(val.get("geom_id"), str)
        and bool(val["geom_id"])
        and not any(k in val for k in _MULTI_ID_RECEIPT_KEYS)
    )


def _unwrap_vsp_arg(val: Any) -> Any:
    if _is_pure_geom_dict(val):
        return val["geom_id"]
    if isinstance(val, list) and val and all(_is_pure_geom_dict(x) for x in val):
        return [x["geom_id"] for x in val]
    if isinstance(val, tuple) and val and all(_is_pure_geom_dict(x) for x in val):
        return tuple(x["geom_id"] for x in val)
    return val


class _SafeVspModule(types.ModuleType):
    """ModuleType wrapper over native openvsp that unwraps pure geometry receipt dicts and enriches errors."""

    def __init__(self, raw_module: Any):
        super().__init__(getattr(raw_module, "__name__", "openvsp"))
        object.__setattr__(self, "_raw", raw_module)
        object.__setattr__(self, "_wrapped_cache", {})
        for meta_attr in ("__file__", "__package__", "__path__", "__spec__", "__doc__"):
            if hasattr(raw_module, meta_attr):
                object.__setattr__(self, meta_attr, getattr(raw_module, meta_attr))
        raw_all = getattr(raw_module, "__all__", None)
        if isinstance(raw_all, (list, tuple)):
            object.__setattr__(self, "__all__", list(raw_all))
        else:
            object.__setattr__(
                self,
                "__all__",
                [name for name in dir(raw_module) if not name.startswith("_")],
            )

    def __dir__(self) -> list[str]:
        return dir(object.__getattribute__(self, "_raw"))

    def __getattr__(self, name: str) -> Any:
        raw = object.__getattribute__(self, "_raw")
        if not hasattr(raw, name):
            matches = difflib.get_close_matches(name, dir(raw), n=5, cutoff=0.55)
            hint = f" Did you mean: {', '.join(matches)}?" if matches else ""
            raise AttributeError(f"module 'openvsp' has no attribute {name!r}.{hint}")
        attr = getattr(raw, name)
        if isinstance(attr, type) or not callable(attr) or name.startswith("_"):
            return attr
        cache = object.__getattribute__(self, "_wrapped_cache")
        wrapped = cache.get(name)
        if wrapped is not None:
            return wrapped

        def _safe_call(*call_args: Any, **call_kwargs: Any) -> Any:
            clean_args = tuple(_unwrap_vsp_arg(a) for a in call_args)
            clean_kwargs = {k: _unwrap_vsp_arg(v) for k, v in call_kwargs.items()}
            try:
                return attr(*clean_args, **clean_kwargs)
            except TypeError as exc:
                arg_desc = []
                for idx, a in enumerate(call_args):
                    if isinstance(a, dict):
                        arg_desc.append(f"arg#{idx + 1}=dict(keys={sorted(a.keys())[:8]})")
                    else:
                        arg_desc.append(f"arg#{idx + 1}={type(a).__name__}")
                detail = f" [called vsp.{name}({', '.join(arg_desc)})]" if arg_desc else ""
                raise TypeError(f"{exc}{detail}") from exc

        _safe_call.__name__ = name
        _safe_call.__qualname__ = f"openvsp.{name}"
        _safe_call.__doc__ = getattr(attr, "__doc__", None)
        cache[name] = _safe_call
        return _safe_call


def run_python(snapshot_path: Path, args: dict[str, Any], workdir: Path) -> dict[str, Any]:
    import sys

    import numpy as np

    if not hasattr(np, "trapz") and hasattr(np, "trapezoid"):
        np.trapz = np.trapezoid  # NumPy 2 compatibility shim matching browser Pyodide

    max_launches = int(args.get("max_solver_launches") if args.get("max_solver_launches") is not None else 0)
    # Always point OpenVSP at bundled vspaero/vsploads binaries so CpSlicer & GeometryAnalysis
    # resolve helper binaries while VSPAEROSweep remains gated by _guarded_exec below.
    vsp.SetVSPAEROPath(VSPAERO_BIN_DIR)
    vsp.ClearVSPModel()
    vsp.ReadVSPFile(str(snapshot_path))
    vsp.Update()
    stdout_buf = io.StringIO()
    code = str(args.get("code") or "")
    import vspkit as vk

    staged_components: Path | None = None
    prev_comp_dir: str | None = None
    orig_exec = vsp.ExecAnalysis
    vsp_mod = getattr(vsp, "_vsp_mod", None)
    orig_mod_exec = getattr(vsp_mod, "ExecAnalysis", None) if vsp_mod is not None else None
    vsp_c = getattr(vsp_mod, "_vsp", None) if vsp_mod is not None else getattr(vsp, "_vsp", None)
    orig_c_exec = getattr(vsp_c, "ExecAnalysis", None) if vsp_c is not None else None
    orig_sys_vsp = sys.modules.get("vsp")
    orig_sys_openvsp = sys.modules.get("openvsp")
    raw_exec = orig_c_exec or orig_mod_exec or orig_exec
    solver_launches = 0

    def _guarded_exec(analysis_name: str):
        nonlocal solver_launches
        if str(analysis_name) == "VSPAEROSweep":
            if solver_launches >= max_launches:
                raise RuntimeError(
                    f"SOLVER_LAUNCH_LIMIT_EXCEEDED: max_solver_launches={max_launches} forbids running VSPAEROSweep inside run_python (use vsp_analyze instead)."
                )
            solver_launches += 1
        return raw_exec(analysis_name)

    try:
        staged_components = _stage_saved_components(workdir, args, code)
        if staged_components is not None:
            prev_comp_dir = set_components_dir(str(staged_components))

        vsp.ExecAnalysis = _guarded_exec
        if vsp_mod is not None and orig_mod_exec is not None:
            vsp_mod.ExecAnalysis = _guarded_exec
        if vsp_c is not None and orig_c_exec is not None:
            try:
                vsp_c.ExecAnalysis = _guarded_exec
            except (AttributeError, TypeError):
                pass

        safe_vsp = _SafeVspModule(vsp)
        sys.modules["vsp"] = safe_vsp
        sys.modules["openvsp"] = safe_vsp
        sys.modules.setdefault("vk", vk)
        # Match Browser Pyodide pre-injected globals (vsp/openvsp, vk/vspkit; scripts import numpy explicitly).
        ns: dict[str, Any] = {
            "__name__": "__main__",
            "__file__": "/work/candidate.py",
            "vsp": safe_vsp,
            "openvsp": safe_vsp,
            "vk": vk,
            "vspkit": vk,
        }
        try:
            with contextlib.redirect_stdout(stdout_buf):
                exec(compile(code, "<vsp_python>", "exec"), ns, ns)
        except Exception as exc:
            raw_msg = str(exc)
            if raw_msg.startswith("SOLVER_LAUNCH_LIMIT_EXCEEDED:"):
                raise
            code_lines = code.splitlines()
            tb_entries = traceback.extract_tb(exc.__traceback__)
            user_frame = next((f for f in reversed(tb_entries) if f.filename == "<vsp_python>"), None)
            line_no = user_frame.lineno if user_frame is not None else getattr(exc, "lineno", None)
            code_line = (
                code_lines[line_no - 1].strip()
                if isinstance(line_no, int) and 1 <= line_no <= len(code_lines)
                else ""
            )
            context_lines = (
                code_lines[max(0, line_no - 2) : min(len(code_lines), line_no + 1)]
                if isinstance(line_no, int) and 1 <= line_no <= len(code_lines)
                else []
            )
            hint_text = ""
            try:
                hint_text = vk.api_hint(exc)
            except Exception:
                pass
            tb_short = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__, limit=-6))[-1200:]
            loc_suffix = f" (at <vsp_python> line {line_no}: {code_line})" if line_no else ""
            hint_suffix = f" | {hint_text}" if hint_text else ""
            raise WorkerDiagnosticError(
                f"{type(exc).__name__}: {raw_msg}{loc_suffix}{hint_suffix}",
                code="PYTHON_EXEC_ERROR",
                diagnostic={
                    "stage": "python_exec",
                    "exception_type": type(exc).__name__,
                    "line": line_no,
                    "code_line": code_line,
                    "context_lines": context_lines,
                    "api_hint": hint_text or None,
                    "stdout_tail": stdout_buf.getvalue()[-800:],
                    "traceback": tb_short,
                },
                next_action=(
                    f"Edit line {line_no} ({code_line}) with fs_write(action='edit', ...) and re-run run_python to fix {type(exc).__name__}."
                    if line_no
                    else f"Fix {type(exc).__name__} in your OpenVSP Python script using the diagnostic/traceback."
                ),
            ) from exc
    finally:
        if staged_components is not None:
            set_components_dir(prev_comp_dir)
        _unlock_staged_components(staged_components)
        if orig_sys_vsp is None:
            sys.modules.pop("vsp", None)
        else:
            sys.modules["vsp"] = orig_sys_vsp
        if orig_sys_openvsp is None:
            sys.modules.pop("openvsp", None)
        else:
            sys.modules["openvsp"] = orig_sys_openvsp
        vsp.ExecAnalysis = orig_exec
        if vsp_mod is not None and orig_mod_exec is not None:
            vsp_mod.ExecAnalysis = orig_mod_exec
        if vsp_c is not None and orig_c_exec is not None:
            try:
                vsp_c.ExecAnalysis = orig_c_exec
            except (AttributeError, TypeError):
                pass
    vsp.Update()
    out_path = workdir / "python-candidate.vsp3"
    vsp.WriteVSPFile(str(out_path), vsp.SET_ALL)
    out_bytes = out_path.read_bytes()
    geoms = geom_tree()
    model_summary, summary_error = None, None
    try:
        model_summary = vk.model_summary()
    except Exception as exc:
        summary_error = str(exc)
    return {
        "snapshot_sha256": sha256_bytes(out_bytes),
        "snapshot_size": len(out_bytes),
        "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"),
        "geometry_count": len(geoms),
        "geometry_types": list(vsp.GetGeomTypes()),
        "geometries": geoms,
        "stdout": stdout_buf.getvalue()[:64000],
        "value": "",
        "profile": None,
        "model_summary": model_summary,
        "summary_error": summary_error,
        "solver_launches": solver_launches,
    }


def _apply_batch_or_props(op: dict[str, Any], gid: str, checks: list[dict[str, Any]]) -> tuple[dict[str, Any], bool]:
    kind = op["kind"]
    rows = [parm_info(p) for p in vsp.GetGeomParmIDs(gid)]
    by_id = {r["id"]: r for r in rows}
    if kind == "batch_set_parameters":
        raw_vals = list(op.get("values") or [])
        if not raw_vals or len(raw_vals) > 128:
            raise ValueError("batch_set_parameters requires 1 to 128 parameter entries")
        pairs = [(item["parameter_ref"], float(item["value"])) for item in raw_vals]
        if len({pid for pid, _ in pairs}) != len(pairs):
            raise ValueError("batch_set_parameters contains duplicate parameter_ref entries")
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
    else:
        raise ValueError(f"Unsupported batch/props operation: {kind}")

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
            cid = resolve_container(op.get("container_id"), op.get("container_name"))
            if not cid:
                raise ValueError(f"Container name {op.get('container_name')!r} matched 0 native containers")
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
        elif kind in ("batch_set_parameters", "set_mass_props"):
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
            si = int(op["section_index"])
            raw_drv = list(op.get("drivers") or [])
            if si < 1 or len(raw_drv) != 3:
                raise ValueError("set_driver_group requires section_index >= 1 and exactly 3 drivers")
            drv = [int(d) for d in raw_drv]
            if len(set(drv)) != 3 or any(d < 0 or d > 7 for d in drv):
                raise ValueError(f"set_driver_group requires 3 distinct driver indices in 0..7 (got {drv})")
            prev_drv = list(vsp.GetDriverGroup(gid, si))
            vsp.SetDriverGroup(gid, si, drv[0], drv[1], drv[2])
            vsp.Update()
            act_drv = list(vsp.GetDriverGroup(gid, si))
            if act_drv != drv:
                raise ValueError("Native driver combination is invalid or was recomputed")
            any_mutated = True
            readback.append({"kind": kind, "geometry_id": gid, "details": {"section_index": si, "drivers": act_drv, "previous_drivers": prev_drv}})
        elif kind == "add_parm_link":
            readback.append(apply_add_parm_link(op))
            any_mutated = True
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
