"""Model creation and Python execution for native OpenVSP."""
from __future__ import annotations

import base64
import binascii
import contextlib
import copy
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
    WorkerDiagnosticError,
    geom_tree,
    sha256_bytes,
)
from native_worker.config import VSPAERO_BIN_DIR, set_components_dir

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


def _patch_vec3d_sequence_protocol(raw_module: Any) -> None:
    """Give SWIG openvsp.vec3d Python sequence ergonomics matching browser WASM vectors."""
    vec_cls = getattr(raw_module, "vec3d", None)
    if vec_cls is None or not isinstance(vec_cls, type):
        return
    if not hasattr(vec_cls, "__len__"):
        vec_cls.__len__ = lambda self: 3
    if not hasattr(vec_cls, "__iter__"):
        vec_cls.__iter__ = lambda self: iter((float(self.x()), float(self.y()), float(self.z())))
    if not hasattr(vec_cls, "__getitem__"):
        def _vec_getitem(self, idx):
            coords = (float(self.x()), float(self.y()), float(self.z()))
            return coords[idx]
        vec_cls.__getitem__ = _vec_getitem
    if not hasattr(vec_cls, "to_list"):
        vec_cls.to_list = lambda self: [float(self.x()), float(self.y()), float(self.z())]


class _SafeVspModule(types.ModuleType):
    """ModuleType wrapper over native openvsp that unwraps pure geometry receipt dicts and enriches errors."""

    def __init__(self, raw_module: Any):
        super().__init__(getattr(raw_module, "__name__", "openvsp"))
        _patch_vec3d_sequence_protocol(raw_module)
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
            if name == "GetUWTess01" and len(clean_args) == 2 and not clean_kwargs:
                # Match 2-arg convenience calls by filling default u/w tessellation counts (0, 0).
                clean_args = (clean_args[0], clean_args[1], 0, 0)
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
                doc = getattr(attr, "__doc__", None) or ""
                sig_line = doc.strip().splitlines()[0][:180] if doc.strip() else ""
                sig_note = f" | Signature: {sig_line}" if sig_line else ""
                raise TypeError(f"{exc}{detail}{sig_note}") from exc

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
    base_path = workdir / "python-baseline.vsp3"
    vsp.WriteVSPFile(str(base_path), vsp.SET_ALL)
    serialized_base_sha256 = sha256_bytes(base_path.read_bytes())
    base_path.unlink()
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
        raw_params = args.get("params")
        if isinstance(raw_params, dict):
            ns["PARAMS"] = copy.deepcopy(raw_params)
        try:
            with contextlib.redirect_stdout(stdout_buf):
                exec(compile(code, "<run_python>", "exec"), ns, ns)
        except Exception as exc:
            raw_msg = str(exc)
            if raw_msg.startswith("SOLVER_LAUNCH_LIMIT_EXCEEDED:"):
                raise
            code_lines = code.splitlines()
            tb_entries = traceback.extract_tb(exc.__traceback__)
            user_frame = next((f for f in reversed(tb_entries) if f.filename == "<run_python>"), None)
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
            loc_suffix = f" (at <run_python> line {line_no}: {code_line})" if line_no else ""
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
                    f"Edit line {line_no} ({code_line}) in {args.get('script_path')} with fs_write(action='edit', ...) and re-run run_python to fix {type(exc).__name__}."
                    if (line_no and args.get("script_path"))
                    else (
                        f"Fix line {line_no} ({code_line}) directly in your inline run_python `code` argument and retry."
                        if line_no
                        else f"Fix {type(exc).__name__} in your OpenVSP Python script using the diagnostic/traceback."
                    )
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
        "serialized_base_sha256": serialized_base_sha256,
        "stdout": stdout_buf.getvalue()[:64000],
        "value": "",
        "profile": None,
        "model_summary": model_summary,
        "summary_error": summary_error,
        "solver_launches": solver_launches,
    }
