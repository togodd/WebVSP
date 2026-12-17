"""Bounded, subprocess-isolated backend Python execution for `aerolib` multi-physics, ledger & artifact scripts.

Geometry modeling scripts (`import openvsp` / `import vspkit`) run on Native Sidecar
or Browser WASM; conceptual aero/sizing/weights/dynamics/performance/ledger/artifact
analysis scripts run in a short-lived isolated child process (`app.agent3._eng_worker`)
with a stripped environment (zero API keys/DB paths), CPython `sys.addaudithook`
filesystem & syscall lockdown, blocked C-level NumPy/SciPy direct file APIs,
process-group `SIGKILL` timeout enforcement, and a framed JSON-RPC bridge back to
the parent process for trusted `aerolib` / `ledger` / `artifacts` operations.
"""
from __future__ import annotations

import ast
import base64
import difflib
import inspect
import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.agent3._eng_worker import (
    _ALLOWED_IMPORTS,
    _ALLOWED_STRING_ATTRS,
    _BLOCKED_BUILTINS,
    _FORBIDDEN_ATTR_OR_IMPORT_NAMES,
    _FORBIDDEN_SUBMODULES,
    _UNSAFE_LOADER_ATTRS,
    _UNSAFE_LOADER_MODULES,
)
from app.agent3.ledger.repo import SQLiteLedgerRepo
from app.agent3.ledger.service import LedgerService
from app.engineering import aerolib

_DEFAULT_TIMEOUT_S = 60.0
_WORKER_SCRIPT_PATH = str(Path(__file__).with_name("_eng_worker.py"))

_VSP_IMPORTS = frozenset({"openvsp", "vspkit", "vsp"})
_ENG_IMPORTS = frozenset({"aerolib", "aero", "aerosandbox", "neuralfoil", "casadi", "pint", "ambiance"})

_ALLOWED_DUNDER_ATTRS = frozenset({
    "__len__",
    "__iter__",
    "__str__",
    "__repr__",
    "__doc__",
    "__name__",
    "_asdict",
    "_fields",
})


def detect_python_runtime(code: str, *, has_explicit_snapshot: bool = False) -> str:
    """Choose 'engineering' vs 'vsp' from AST imports when runtime='auto'.

    Routes to 'vsp' ONLY when OpenVSP/vspkit is imported or referenced (or an explicit
    non-blank `snapshot_ref` was supplied); pure Python / numpy / scipy / json / csv /
    `/work` scripts default to the fast backend 'engineering' runtime.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return "vsp" if has_explicit_snapshot else "engineering"
    imports: set[str] = set()
    used_names: set[str] = set()
    has_vsp_attr_call = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
        elif isinstance(node, ast.Name):
            used_names.add(node.id)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in {"vk", "vsp", "vspkit", "openvsp"}
        ):
            has_vsp_attr_call = True

    vsp_imported = bool(imports & _VSP_IMPORTS)
    eng_imported = bool(imports & _ENG_IMPORTS)
    if vsp_imported and eng_imported:
        raise ValueError(
            "Mixed imports detected: `openvsp`/`vspkit` and `aerolib` run in separate runtimes. "
            "Run conceptual sizing/analysis with `runtime='engineering'` (`import aerolib as al`) "
            "and 3D OpenVSP CAD modeling in a separate `runtime='vsp'` (`import openvsp as vsp; import vspkit as vk`) call."
        )
    if vsp_imported:
        return "vsp"
    has_eng = eng_imported or bool({"aero", "aerolib", "al"} & used_names)
    if has_eng:
        return "engineering"
    if has_vsp_attr_call or has_explicit_snapshot:
        return "vsp"
    return "engineering"


def check_engineering_script_safety(code: str) -> None:
    """AST syntax + import allowlist + C-level raw file I/O blocklist."""
    tree = ast.parse(code, filename="<aerolib_script>")

    unsafe_loader_names: set[str] = set(_UNSAFE_LOADER_MODULES)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if any(p in _UNSAFE_LOADER_MODULES for p in parts):
                    unsafe_loader_names.add(alias.asname or parts[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            parts = node.module.split(".")
            if any(p in _UNSAFE_LOADER_MODULES for p in parts):
                for alias in node.names:
                    if alias.name != "*":
                        unsafe_loader_names.add(alias.asname or alias.name)
    changed = True
    while changed:
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                is_unsafe_val = (
                    (isinstance(node.value, ast.Name) and node.value.id in unsafe_loader_names)
                    or (isinstance(node.value, ast.Attribute) and node.value.attr in unsafe_loader_names)
                )
                if is_unsafe_val:
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id not in unsafe_loader_names:
                            unsafe_loader_names.add(target.id)
                            changed = True

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                full = alias.name
                parts = full.split(".")
                root = parts[0]
                if root == "io":
                    if len(parts) > 1:
                        raise ValueError("Only `import io` (with StringIO/BytesIO) is allowed.")
                    continue
                if root == "string":
                    if len(parts) > 1:
                        raise ValueError("Only `import string` (character constants) is allowed.")
                    continue
                if (
                    root not in _ALLOWED_IMPORTS
                    or full in _FORBIDDEN_SUBMODULES
                    or any(full.startswith(sub + ".") for sub in _FORBIDDEN_SUBMODULES)
                    or any(p.startswith("_") or p in _FORBIDDEN_ATTR_OR_IMPORT_NAMES for p in parts)
                ):
                    raise ValueError(
                        f"Import of {alias.name!r} is not allowed in engineering Python scripts. "
                        "Use open('/work/...') for workspace files and `aero.artifacts` for project artifacts."
                    )
        elif isinstance(node, ast.ImportFrom):
            if not node.module:
                raise ValueError("Relative imports are not allowed in engineering Python scripts.")
            full = node.module
            parts = full.split(".")
            root = parts[0]
            if root == "io":
                if len(parts) > 1:
                    raise ValueError("Only `from io import StringIO, BytesIO` is allowed.")
                for alias in node.names:
                    if alias.name not in {"StringIO", "BytesIO"}:
                        raise ValueError(f"Import of {alias.name!r} from 'io' is not allowed (only StringIO/BytesIO).")
                continue
            if root == "string":
                if len(parts) > 1:
                    raise ValueError("Only `from string import ...` (character constants) is allowed.")
                for alias in node.names:
                    if alias.name not in _ALLOWED_STRING_ATTRS:
                        raise ValueError(f"Import of {alias.name!r} from 'string' is not allowed.")
                continue
            if (
                root not in _ALLOWED_IMPORTS
                or full in _FORBIDDEN_SUBMODULES
                or any(full.startswith(sub + ".") for sub in _FORBIDDEN_SUBMODULES)
                or any(p.startswith("_") or p in _FORBIDDEN_ATTR_OR_IMPORT_NAMES for p in parts)
            ):
                raise ValueError(
                    f"Import from {node.module!r} is not allowed in engineering Python scripts. "
                    "Use open('/work/...') for workspace files and `aero.artifacts` for project artifacts."
                )
            unsafe_loader_mod = any(p in _UNSAFE_LOADER_MODULES for p in parts)
            for alias in node.names:
                if (
                    alias.name == "*"
                    or alias.name.startswith("_")
                    or alias.name in _FORBIDDEN_ATTR_OR_IMPORT_NAMES
                    or (unsafe_loader_mod and alias.name in _UNSAFE_LOADER_ATTRS)
                    or f"{full}.{alias.name}" in _FORBIDDEN_SUBMODULES
                ):
                    raise ValueError(f"Import of {alias.name!r} from {node.module!r} is not allowed.")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _BLOCKED_BUILTINS - {"open", "print"}:
            raise ValueError(f"Call to {node.func.id!r} is not allowed in engineering Python scripts.")
        elif isinstance(node, ast.Attribute):
            if node.attr in _FORBIDDEN_ATTR_OR_IMPORT_NAMES:
                raise ValueError(f"Access to restricted attribute {node.attr!r} is not allowed.")
            if node.attr in _UNSAFE_LOADER_ATTRS and (
                (isinstance(node.value, ast.Name) and node.value.id in unsafe_loader_names)
                or (isinstance(node.value, ast.Attribute) and node.value.attr in unsafe_loader_names)
            ):
                raise ValueError(f"Access to restricted loader attribute {node.attr!r} is not allowed.")
            if node.attr.startswith("_") and node.attr not in _ALLOWED_DUNDER_ATTRS:
                raise ValueError(f"Access to private/dunder attribute {node.attr!r} is not allowed.")


def _smart_error_hint(exc: BaseException | None, exc_type: str, msg: str, sandbox_aero: Any) -> str | None:
    """Attach actionable difflib + signature suggestions on AttributeError / TypeError."""
    if exc is not None and isinstance(exc, AttributeError):
        attr = getattr(exc, "name", None)
        obj = getattr(exc, "obj", None)
        if isinstance(attr, str) and obj is not None:
            candidates = [n for n in dir(obj) if not n.startswith("_")]
            matches = difflib.get_close_matches(attr, candidates, n=4, cutoff=0.45)
            if matches:
                sigs = []
                for m in matches:
                    member = getattr(obj, m, None)
                    if callable(member):
                        try:
                            sigs.append(f"{m}{inspect.signature(member)}")
                            continue
                        except (TypeError, ValueError):
                            pass
                    sigs.append(m)
                return f"Did you mean: {', '.join(sigs)}?"
    if exc_type == "AttributeError":
        if "has no attribute 'trapz'" in msg and "numpy" in msg:
            return "NumPy 2.x removed `np.trapz`; use `np.trapezoid(y, x)` instead."
        m_attr = re.search(r"has no attribute '([A-Za-z0-9_]+)'", msg)
        if m_attr and ("module 'aerolib'" in msg or "aerolib" in msg):
            candidates = [n for n in dir(sandbox_aero) if not n.startswith("_")]
            matches = difflib.get_close_matches(m_attr.group(1), candidates, n=4, cutoff=0.45)
            if matches:
                return f"Did you mean: {', '.join(matches)}?"
    if exc_type == "TypeError" and "complex" in msg:
        return (
            "A negative number raised to a fractional power (e.g., cl**1.5 when cl < 0) produces a complex number in Python. "
            "Filter for positive values (cl > 0) or use max(0.0, cl)**1.5."
        )
    if exc_type == "TypeError" and ("unexpected keyword argument" in msg or "missing" in msg):
        target = re.match(r"(?:TypeError:\s*)?([\w.]+)\(\)", msg)
        if target:
            parts = target[1].split(".")
            name = parts[-1]
            if not name.startswith("_"):
                if len(parts) == 1:
                    owner, path = sandbox_aero, "aerolib"
                else:
                    owner, path = next(
                        ((client, f"aerolib.{attr}") for attr in ("ledger", "artifacts")
                         if (client := getattr(sandbox_aero, attr, None)) is not None
                         and type(client).__name__ == parts[-2]),
                        (None, ""),
                    )
                fn = getattr(owner, name, None)
                if callable(fn):
                    return f"Signature: {path}.{name}{inspect.signature(fn)}"
    return None


def _clean_pydantic_url(text: str) -> str:
    return re.sub(r"\s*For further information visit https://errors\.pydantic\.dev/\S+", "", text)


def _stripped_worker_env(tmp_dir: str) -> dict[str, str]:
    """Minimal environment for the child worker — zero API keys, tokens, or backend DB paths."""
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": tmp_dir,
        "TMPDIR": tmp_dir,
        "OPENBLAS_NUM_THREADS": "2",
        "OMP_NUM_THREADS": "2",
        "MKL_NUM_THREADS": "2",
        "PYTHONNOUSERSITE": "1",
    }


def _dispatch_rpc(
    req: dict[str, Any],
    *,
    sandbox_aero: Any,
    allow_work_write: bool,
    workspace_write_mode: str,
) -> dict[str, Any]:
    target = str(req.get("target") or "")
    method = str(req.get("method") or "")
    args = req.get("args") if isinstance(req.get("args"), list) else []
    kwargs = req.get("kwargs") if isinstance(req.get("kwargs"), dict) else {}

    try:
        if target == "aerolib":
            fn = getattr(sandbox_aero, method, None)
        elif target == "ledger":
            fn = getattr(sandbox_aero.ledger, method, None)
        elif target == "artifacts":
            if method == 'save_to_work':
                destination = args[1] if len(args) > 1 else kwargs.get('path', '')
                if str(destination).strip().lower().endswith('.vsp3'):
                    raise PermissionError('Use fs_write save_candidate for model files.')
            if method == "save_to_work" and not allow_work_write:
                if workspace_write_mode == "deny":
                    raise PermissionError("POLICY_DENIED: Project policy forbids workspace writes (workspace_write=deny).")
                raise PermissionError(
                    "POLICY_ASK: Exporting artifacts into /work requires approval under workspace_write=ask. "
                    "Use `fs_write(action='save_artifact', artifact_ref=..., path='/work/...')` to trigger governed approval."
                )
            fn = getattr(sandbox_aero.artifacts, method, None)
        else:
            raise ValueError(f"Unknown RPC target: {target!r}")
        if not callable(fn):
            raise AttributeError(f"{target} has no callable method {method!r}")
        res = fn(*args, **kwargs)
        if isinstance(res, (bytes, bytearray)):
            return {"ok": True, "is_bytes": True, "result": base64.b64encode(bytes(res)).decode("ascii")}
        return {"ok": True, "is_bytes": False, "result": res}
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
            for item in exc.errors(include_input=False, include_url=False)[:5]
        )
        return {
            "ok": False,
            "exc_type": "ValidationError",
            "exc_msg": detail,
            "hint": None,
            "is_validation": True,
        }
    except BaseException as exc:  # noqa: BLE001
        msg = _clean_pydantic_url(str(exc))
        hint = _smart_error_hint(exc, type(exc).__name__, msg, sandbox_aero)
        return {
            "ok": False,
            "exc_type": type(exc).__name__,
            "exc_msg": msg,
            "hint": hint,
            "is_validation": False,
        }


def _kill_proc_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        pass


def run_engineering_python(
    code: str,
    *,
    runtime: Any,
    project_id: str,
    work_dir: Path | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
    allow_work_write: bool = True,
    workspace_write_mode: str = "allow",
) -> dict[str, Any]:
    """Execute a backend `aerolib` engineering script in an isolated subprocess sandbox."""
    try:
        check_engineering_script_safety(code)
    except SyntaxError as exc:
        return {
            "ok": False,
            "runtime": "engineering",
            "error": f"SyntaxError at line {exc.lineno}: {exc.msg}",
            "hint": "Fix the Python syntax error and retry.",
            "traceback": "",
            "stdout": "",
            "elapsed_ms": 0.0,
        }
    except ValueError as exc:
        return {
            "ok": False,
            "runtime": "engineering",
            "error": f"SecurityError: {exc}",
            "hint": "Use public aerolib / numpy / scipy / aerosandbox APIs and `/work/...` files only.",
            "traceback": "",
            "stdout": "",
            "elapsed_ms": 0.0,
        }

    if work_dir is not None:
        work_dir.mkdir(parents=True, exist_ok=True)

    service = LedgerService(SQLiteLedgerRepo(runtime.state.database), runtime.state, runtime=runtime)
    before_version = service.repo.read(project_id).get("version")
    sandbox_aero = aerolib.make_sandbox_module()
    parent_written_paths: list[str] = []
    started = time.perf_counter()
    limit_s = max(1.0, float(timeout_s))
    deadline = started + limit_s

    with tempfile.TemporaryDirectory(prefix="webvsp_eng_") as tmp_dir:
        cwd = str(work_dir) if work_dir is not None else tmp_dir
        proc = subprocess.Popen(
            [sys.executable, "-I", _WORKER_SCRIPT_PATH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=cwd,
            env=_stripped_worker_env(tmp_dir),
            start_new_session=True,
        )
        assert proc.stdin is not None and proc.stdout is not None

        token = aerolib.bind_project_context(
            project_id,
            runtime.state,
            service,
            work_dir=work_dir,
            written_paths=parent_written_paths,
        )
        outcome: dict[str, Any] | None = None
        timed_out = False
        try:
            aero_docs: dict[str, str] = {}
            for fn_name in dir(sandbox_aero):
                if fn_name.startswith("_"):
                    continue
                member = getattr(sandbox_aero, fn_name, None)
                if callable(member):
                    try:
                        sig = str(inspect.signature(member))
                    except (TypeError, ValueError):
                        sig = "(...)"
                    aero_docs[fn_name] = f"{fn_name}{sig}\n{(inspect.getdoc(member) or '').strip()}"
                elif fn_name in {"ledger", "artifacts"}:
                    for sub_name in dir(member):
                        if sub_name.startswith("_"):
                            continue
                        sub_fn = getattr(member, sub_name, None)
                        if callable(sub_fn):
                            try:
                                sig = str(inspect.signature(sub_fn))
                            except (TypeError, ValueError):
                                sig = "(...)"
                            aero_docs[f"{fn_name}.{sub_name}"] = (
                                f"{fn_name}.{sub_name}{sig}\n{(inspect.getdoc(sub_fn) or '').strip()}"
                            )
            init_payload = {
                "code": code,
                "work_dir": str(work_dir) if work_dir is not None else None,
                "tmp_dir": tmp_dir,
                "timeout_s": limit_s,
                "allow_work_write": bool(allow_work_write),
                "workspace_write_mode": workspace_write_mode,
                "aero_docs": aero_docs,
            }
            proc.stdin.write((json.dumps(init_payload, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()

            out_fd = proc.stdout.fileno()
            os.set_blocking(out_fd, False)
            buf = bytearray()
            eof = False
            while outcome is None:
                while b"\n" in buf:
                    nl = buf.index(b"\n")
                    raw_line = bytes(buf[:nl])
                    del buf[: nl + 1]
                    if not raw_line:
                        continue
                    msg = json.loads(raw_line.decode("utf-8"))
                    msg_type = msg.get("type")
                    if msg_type == "rpc":
                        resp = _dispatch_rpc(
                            msg,
                            sandbox_aero=sandbox_aero,
                            allow_work_write=allow_work_write,
                            workspace_write_mode=workspace_write_mode,
                        )
                        proc.stdin.write((json.dumps(resp, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
                        proc.stdin.flush()
                    elif msg_type == "done":
                        outcome = msg
                        break
                if outcome is not None or eof:
                    break
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    timed_out = True
                    break
                ready, _, _ = select.select([out_fd], [], [], min(remaining, 0.25))
                if not ready:
                    if proc.poll() is not None:
                        eof = True
                    continue
                try:
                    chunk = os.read(out_fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    eof = True
                else:
                    buf.extend(chunk)
        except BrokenPipeError:
            pass
        finally:
            aerolib.reset_project_context(token)
            try:
                proc.stdin.close()
            except OSError:
                pass
            if timed_out or proc.poll() is None:
                _kill_proc_group(proc)
            else:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    _kill_proc_group(proc)
            try:
                proc.stdout.close()
            except OSError:
                pass

    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

    if timed_out:
        return {
            "ok": False,
            "runtime": "engineering",
            "error": f"TimeoutError: engineering Python script exceeded {limit_s:g}s limit.",
            "hint": "Reduce grid resolution or avoid unbounded loops.",
            "traceback": "",
            "stdout": "",
            "elapsed_ms": elapsed_ms,
        }

    if outcome is None:
        return {
            "ok": False,
            "runtime": "engineering",
            "error": "RuntimeError: engineering Python worker exited unexpectedly (possible resource limit or memory crash).",
            "hint": "Reduce memory/grid size and retry.",
            "traceback": "",
            "stdout": "",
            "elapsed_ms": elapsed_ms,
        }

    if not outcome.get("ok"):
        exc_type = str(outcome.get("exc_type") or "RuntimeError")
        exc_msg = _clean_pydantic_url(str(outcome.get("exc_msg") or "Engineering Python script failed."))
        hint = outcome.get("hint") or _smart_error_hint(None, exc_type, exc_msg, sandbox_aero)
        line_no = outcome.get("line_no")
        code_lines = code.splitlines()
        code_snippet = ""
        if isinstance(line_no, int) and 1 <= line_no <= len(code_lines):
            code_snippet = f" (line {line_no}: {code_lines[line_no - 1].strip()})"
        err_msg = f"{exc_type}: {exc_msg}{code_snippet}"
        tb_clean = "" if outcome.get("is_validation") else _clean_pydantic_url(str(outcome.get("tb") or ""))
        return {
            "ok": False,
            "runtime": "engineering",
            "error": err_msg,
            "hint": hint,
            "traceback": tb_clean,
            "stdout": str(outcome.get("stdout") or "")[:12_000],
            "elapsed_ms": elapsed_ms,
        }

    child_written = outcome.get("files_written") if isinstance(outcome.get("files_written"), list) else []
    merged_written: list[str] = []
    for p in [*child_written, *parent_written_paths]:
        if isinstance(p, str) and p not in merged_written:
            merged_written.append(p)

    after_version = service.repo.read(project_id).get("version")
    return {
        "ok": True,
        "runtime": "engineering",
        "stdout": str(outcome.get("stdout") or "")[:24_000],
        "value": str(outcome.get("value") or ""),
        "ledger_updated": after_version != before_version,
        "ledger_version": after_version,
        "files_written": merged_written[:50],
        "elapsed_ms": elapsed_ms,
    }
