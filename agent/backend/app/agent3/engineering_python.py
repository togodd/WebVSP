"""Bounded, thread-safe backend Python execution for `aerolib` multi-physics, ledger & artifact scripts.

Geometry modeling scripts (`import openvsp` / `import vspkit`) run on Native Sidecar
or Browser WASM; conceptual aero/sizing/weights/dynamics/performance/ledger/artifact
analysis scripts run here with direct access to `aerolib`, `aerosandbox`, `neuralfoil`,
`scipy`, `numpy`, `pint`, `ambiance`, and the active project's `/work` directory.
"""
from __future__ import annotations

import ast
import builtins
import contextvars
import difflib
import inspect
import io
import json
import math
import re
import threading
import time
import traceback
import types
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.agent3.ledger.repo import SQLiteLedgerRepo
from app.agent3.ledger.service import LedgerService
from app.engineering import aerolib

_MAX_STDOUT_CHARS = 64_000
_DEFAULT_TIMEOUT_S = 60.0

_SAFE_IO_MODULE = types.ModuleType("io")
_SAFE_IO_MODULE.StringIO = io.StringIO  # type: ignore[attr-defined]
_SAFE_IO_MODULE.BytesIO = io.BytesIO  # type: ignore[attr-defined]

_ALLOWED_IMPORTS = frozenset({
    "aerolib",
    "aerosandbox",
    "neuralfoil",
    "numpy",
    "scipy",
    "pint",
    "ambiance",
    "casadi",
    "io",
    "math",
    "cmath",
    "statistics",
    "json",
    "csv",
    "re",
    "itertools",
    "functools",
    "collections",
    "dataclasses",
    "datetime",
    "decimal",
    "fractions",
    "random",
    "typing",
    "enum",
    "copy",
    "bisect",
    "heapq",
    "string",
    "textwrap",
})

_FORBIDDEN_ATTR_OR_IMPORT_NAMES = frozenset({
    "builtins",
    "os",
    "sys",
    "subprocess",
    "importlib",
    "ctypes",
    "posix",
    "nt",
    "shutil",
    "pathlib",
    "socket",
    "inspect",
    "threading",
    "multiprocessing",
    "signal",
    "gc",
    "code",
})

_BLOCKED_BUILTINS = frozenset({
    "eval",
    "exec",
    "compile",
    "__import__",
    "breakpoint",
    "input",
    "getattr",
    "setattr",
    "delattr",
    "vars",
    "globals",
    "locals",
    "open",
    "print",
})

_VSP_IMPORTS = frozenset({"openvsp", "vspkit", "vsp"})
_ENG_IMPORTS = frozenset({"aerolib", "aero", "aerosandbox", "neuralfoil", "casadi", "pint", "ambiance"})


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
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
        elif isinstance(node, ast.Name):
            used_names.add(node.id)

    has_vsp = bool(imports & _VSP_IMPORTS) or "vk" in used_names or "vsp" in used_names
    has_eng = bool(imports & _ENG_IMPORTS) or bool({"aero", "aerolib", "al"} & used_names)
    if has_vsp and has_eng and (imports & _VSP_IMPORTS) and (imports & _ENG_IMPORTS):
        raise ValueError(
            "Mixed imports detected: `openvsp`/`vspkit` and `aerolib` run in separate runtimes. "
            "Run conceptual sizing/analysis with `runtime='engineering'` (`import aerolib as al`) "
            "and 3D OpenVSP CAD modeling in a separate `runtime='vsp'` (`import openvsp as vsp; import vspkit as vk`) call."
        )
    if has_eng and not has_vsp:
        return "engineering"
    if has_vsp or has_explicit_snapshot:
        return "vsp"
    return "engineering"


def check_engineering_script_safety(code: str) -> None:
    """Minimal AST syntax + allowlist import check (no brittle domain API whitelist)."""
    tree = ast.parse(code, filename="<aerolib_script>")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                root = parts[0]
                if root == "io":
                    if len(parts) > 1:
                        raise ValueError("Only `import io` (with StringIO/BytesIO) is allowed.")
                    continue
                if root not in _ALLOWED_IMPORTS or any(p.startswith("_") or p in _FORBIDDEN_ATTR_OR_IMPORT_NAMES for p in parts):
                    raise ValueError(
                        f"Import of {alias.name!r} is not allowed in engineering Python scripts. "
                        "Use open('/work/...') for workspace files and `aero.artifacts` for project artifacts."
                    )
        elif isinstance(node, ast.ImportFrom):
            if not node.module:
                raise ValueError("Relative imports are not allowed in engineering Python scripts.")
            parts = node.module.split(".")
            root = parts[0]
            if root == "io":
                if len(parts) > 1:
                    raise ValueError("Only `from io import StringIO, BytesIO` is allowed.")
                for alias in node.names:
                    if alias.name not in {"StringIO", "BytesIO"}:
                        raise ValueError(f"Import of {alias.name!r} from 'io' is not allowed (only StringIO/BytesIO).")
                continue
            if root not in _ALLOWED_IMPORTS or any(p.startswith("_") or p in _FORBIDDEN_ATTR_OR_IMPORT_NAMES for p in parts):
                raise ValueError(
                    f"Import from {node.module!r} is not allowed in engineering Python scripts. "
                    "Use open('/work/...') for workspace files and `aero.artifacts` for project artifacts."
                )
            for alias in node.names:
                if alias.name == "*" or alias.name.startswith("_") or alias.name in _FORBIDDEN_ATTR_OR_IMPORT_NAMES:
                    raise ValueError(f"Import of {alias.name!r} from {node.module!r} is not allowed.")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _BLOCKED_BUILTINS - {"open", "print"}:
            raise ValueError(f"Call to {node.func.id!r} is not allowed in engineering Python scripts.")
        elif isinstance(node, ast.Attribute):
            if node.attr in _FORBIDDEN_ATTR_OR_IMPORT_NAMES:
                raise ValueError(f"Access to restricted attribute {node.attr!r} is not allowed.")
            if node.attr.startswith("_") and node.attr not in {
                "__len__",
                "__iter__",
                "__str__",
                "__repr__",
                "__doc__",
                "__name__",
                "_asdict",
                "_fields",
            }:
                raise ValueError(f"Access to private/dunder attribute {node.attr!r} is not allowed.")


class _BoundedBuffer:
    """In-memory text buffer capped during writes so print loops cannot OOM the process."""

    def __init__(self, limit: int = _MAX_STDOUT_CHARS):
        self._limit = limit
        self._chunks: list[str] = []
        self._size = 0
        self.truncated = False

    def write(self, text: str) -> int:
        if not text:
            return 0
        if self._size >= self._limit:
            self.truncated = True
            return len(text)
        remaining = self._limit - self._size
        if len(text) > remaining:
            self._chunks.append(text[:remaining])
            self._size = self._limit
            self.truncated = True
        else:
            self._chunks.append(text)
            self._size += len(text)
        return len(text)

    def flush(self) -> None:
        return None

    def getvalue(self) -> str:
        out = "".join(self._chunks)
        return f"{out}\n...[stdout truncated]" if self.truncated else out


def _resolve_work_path(work_dir: Path, raw_path: Any) -> tuple[Path, str]:
    if not isinstance(raw_path, (str, Path)):
        raise TypeError("Workspace file path must be a str or Path.")
    text = str(raw_path).strip()
    if not text or "\x00" in text:
        raise ValueError("Invalid workspace file path.")
    if text in {"/work", "/work/", ".", "./"}:
        rel = ""
    elif text.startswith("/work/"):
        rel = text[len("/work/"):]
    elif text.startswith("/"):
        raise PermissionError(f"Path {text!r} is outside /work.")
    else:
        rel = text
    root = work_dir.resolve()
    target = (root / rel).resolve() if rel else root
    if target != root and root not in target.parents:
        raise PermissionError(f"Path {text!r} escapes /work.")
    norm_rel = "" if target == root else str(target.relative_to(root))
    return target, norm_rel


def _make_scoped_open(work_dir: Path | None, written_paths: list[str]):
    def scoped_open(
        file: Any,
        mode: str = "r",
        buffering: int = -1,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ):
        if work_dir is None:
            raise PermissionError("No project /work directory is available for file I/O.")
        target, rel = _resolve_work_path(work_dir, file)
        is_write = any(ch in mode for ch in ("w", "a", "x", "+"))
        if is_write:
            if not rel:
                raise IsADirectoryError("Cannot open /work directory itself for writing.")
            target.parent.mkdir(parents=True, exist_ok=True)
            work_rel = f"/work/{rel}"
            if work_rel not in written_paths:
                written_paths.append(work_rel)
        return builtins.open(target, mode, buffering=buffering, encoding=encoding, errors=errors, newline=newline)

    return scoped_open


def _make_safe_builtins(
    work_dir: Path | None,
    stdout_buf: _BoundedBuffer,
    sandbox_aero: Any,
    written_paths: list[str],
) -> dict[str, Any]:
    allowed = {
        name: getattr(builtins, name)
        for name in dir(builtins)
        if not name.startswith("_") and name not in _BLOCKED_BUILTINS
    }
    real_import = builtins.__import__

    def guarded_import(name: str, globals_: Any = None, locals_: Any = None, fromlist: Any = (), level: int = 0):
        parts = str(name).split(".")
        root = parts[0]
        if level != 0 or any(p.startswith("_") or p in _FORBIDDEN_ATTR_OR_IMPORT_NAMES for p in parts):
            raise ImportError(f"Import of {name!r} is not allowed in engineering Python scripts.")
        if fromlist:
            for item in fromlist:
                s = str(item)
                if s == "*" or s.startswith("_") or s in _FORBIDDEN_ATTR_OR_IMPORT_NAMES:
                    raise ImportError(f"Import of {s!r} from {name!r} is not allowed.")
        if root == "aerolib":
            return sandbox_aero
        if root == "io":
            if len(parts) > 1:
                raise ImportError("Only `import io` (StringIO/BytesIO) is allowed.")
            if fromlist:
                for item in fromlist:
                    if str(item) not in {"StringIO", "BytesIO"}:
                        raise ImportError(f"Import of {item!r} from 'io' is not allowed.")
            return _SAFE_IO_MODULE
        if root not in _ALLOWED_IMPORTS:
            raise ImportError(f"Import of {root!r} is not allowed in engineering Python scripts.")
        return real_import(name, globals_, locals_, fromlist, level)

    def thread_safe_print(*args: Any, sep: str = " ", end: str = "\n", file: Any = None, flush: bool = False) -> None:
        target = stdout_buf if file is None else file
        builtins.print(*args, sep=sep, end=end, file=target, flush=flush)

    allowed["__import__"] = guarded_import
    allowed["print"] = thread_safe_print
    allowed["open"] = _make_scoped_open(work_dir, written_paths)
    return allowed


def _smart_error_hint(exc: BaseException, sandbox_aero: Any) -> str | None:
    """Attach actionable difflib + signature suggestions on AttributeError / TypeError."""
    msg = str(exc)
    if isinstance(exc, AttributeError):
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
    if isinstance(exc, TypeError) and "complex" in msg:
        return (
            "A negative number raised to a fractional power (e.g., cl**1.5 when cl < 0) produces a complex number in Python. "
            "Filter for positive values (cl > 0) or use max(0.0, cl)**1.5."
        )
    if isinstance(exc, TypeError) and ("unexpected keyword argument" in msg or "missing" in msg):
        for name in dir(sandbox_aero):
            if not name.startswith("_") and f"{name}()" in msg:
                fn = getattr(sandbox_aero, name, None)
                if callable(fn):
                    return f"Signature: aerolib.{name}{inspect.signature(fn)}"
    return None


def _safe_json_value(value: Any, max_chars: int = 16_000) -> str:
    if value is None:
        return ""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        text = repr(value)
    return text[:max_chars] + ("…[truncated]" if len(text) > max_chars else "")


def run_engineering_python(
    code: str,
    *,
    runtime: Any,
    project_id: str,
    work_dir: Path | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Execute a backend `aerolib` engineering script in a bounded, thread-safe sandbox."""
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
    import numpy as np

    if work_dir is not None:
        work_dir.mkdir(parents=True, exist_ok=True)

    service = LedgerService(SQLiteLedgerRepo(runtime.state.database), runtime.state, runtime=runtime)
    before_version = service.repo.read(project_id).get("version")
    sandbox_aero = aerolib.make_sandbox_module()
    stdout_buf = _BoundedBuffer()
    written_paths: list[str] = []
    ns: dict[str, Any] = {
        "__builtins__": _make_safe_builtins(work_dir, stdout_buf, sandbox_aero, written_paths),
        "__name__": "__main__",
        "aerolib": sandbox_aero,
        "aero": sandbox_aero,
        "al": sandbox_aero,
        "np": np,
        "math": math,
        "json": json,
    }
    compiled = compile(code, "<aerolib_script>", "exec")
    started = time.perf_counter()
    outcome: dict[str, Any] = {}

    def _exec_body() -> None:
        token = aerolib.bind_project_context(
            project_id,
            runtime.state,
            service,
            work_dir=work_dir,
            written_paths=written_paths,
        )
        try:
            exec(compiled, ns, ns)  # noqa: S102 - bounded engineering sandbox
            outcome["ok"] = True
        except BaseException as exc:  # noqa: BLE001 - catch SystemExit/KeyboardInterrupt too so RunQueue worker never dies
            outcome["ok"] = False
            outcome["exc"] = exc
            outcome["tb"] = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)[-4:])[:2400]
        finally:
            aerolib.reset_project_context(token)

    ctx = contextvars.copy_context()
    worker = threading.Thread(target=ctx.run, args=(_exec_body,), name="aerolib-exec", daemon=True)
    worker.start()
    worker.join(timeout=max(1.0, float(timeout_s)))
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

    if worker.is_alive():
        return {
            "ok": False,
            "runtime": "engineering",
            "error": f"TimeoutError: engineering Python script exceeded {timeout_s:g}s limit.",
            "hint": "Reduce grid resolution or avoid unbounded loops.",
            "traceback": "",
            "stdout": stdout_buf.getvalue()[:12_000],
            "elapsed_ms": elapsed_ms,
        }

    if not outcome.get("ok"):
        exc = outcome.get("exc") or RuntimeError("Engineering Python script failed.")
        hint = _smart_error_hint(exc, sandbox_aero)
        code_lines = code.splitlines()
        line_no: int | None = None
        if exc.__traceback__ is not None:
            for frame in reversed(traceback.extract_tb(exc.__traceback__)):
                if frame.filename == "<aerolib_script>":
                    line_no = frame.lineno
                    break
        code_snippet = ""
        if isinstance(line_no, int) and 1 <= line_no <= len(code_lines):
            code_snippet = f" (line {line_no}: {code_lines[line_no - 1].strip()})"
        if isinstance(exc, ValidationError):
            detail = "; ".join(
                f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
                for item in exc.errors(include_input=False, include_url=False)[:5]
            )
            err_msg = f"ValidationError: {detail}{code_snippet}"
            tb_clean = ""
        else:
            clean_exc = re.sub(r"\s*For further information visit https://errors\.pydantic\.dev/\S+", "", str(exc))
            err_msg = f"{type(exc).__name__}: {clean_exc}{code_snippet}"
            tb_clean = re.sub(
                r"\s*For further information visit https://errors\.pydantic\.dev/\S+",
                "",
                outcome.get("tb", ""),
            )
        return {
            "ok": False,
            "runtime": "engineering",
            "error": err_msg,
            "hint": hint,
            "traceback": tb_clean,
            "stdout": stdout_buf.getvalue()[:12_000],
            "elapsed_ms": elapsed_ms,
        }

    after_version = service.repo.read(project_id).get("version")
    return {
        "ok": True,
        "runtime": "engineering",
        "stdout": stdout_buf.getvalue()[:24_000],
        "value": _safe_json_value(ns.get("RESULT")),
        "ledger_updated": after_version != before_version,
        "ledger_version": after_version,
        "files_written": written_paths[:50],
        "elapsed_ms": elapsed_ms,
    }
