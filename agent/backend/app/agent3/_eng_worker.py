"""Isolated child worker process for backend `aerolib` engineering Python scripts.

Runs with a stripped environment (zero provider API keys or backend DB paths),
RLIMIT_CPU / RLIMIT_FSIZE bounds, CPython `sys.addaudithook` filesystem & syscall
lockdown, blocked frame-traversal / C-level NumPy/SciPy/CasADi file APIs, and a
framed JSON-RPC bridge back to the parent process for trusted `aerolib` / `ledger`
/ `artifacts` operations.
"""
from __future__ import annotations

import base64
import builtins
import io
import json
import math
import os
import resource
import string as _stdlib_string
import sys
import traceback
import types
from pathlib import Path
from typing import Any

_MAX_STDOUT_CHARS = 64_000

_SAFE_IO_MODULE = types.ModuleType("io")
_SAFE_IO_MODULE.StringIO = io.StringIO  # type: ignore[attr-defined]
_SAFE_IO_MODULE.BytesIO = io.BytesIO  # type: ignore[attr-defined]

_SAFE_STRING_MODULE = types.ModuleType("string")
for _sconst in (
    "ascii_letters",
    "ascii_lowercase",
    "ascii_uppercase",
    "digits",
    "hexdigits",
    "octdigits",
    "punctuation",
    "whitespace",
    "printable",
):
    setattr(_SAFE_STRING_MODULE, _sconst, getattr(_stdlib_string, _sconst))

_ALLOWED_STRING_ATTRS = frozenset({
    "ascii_letters",
    "ascii_lowercase",
    "ascii_uppercase",
    "digits",
    "hexdigits",
    "octdigits",
    "punctuation",
    "whitespace",
    "printable",
})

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
    "hashlib",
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
    "ctypeslib",
    "load_library",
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
    # Frame / generator / coroutine / traceback traversal escapes
    "gi_frame",
    "gi_code",
    "cr_frame",
    "cr_code",
    "ag_frame",
    "ag_code",
    "f_back",
    "f_builtins",
    "f_globals",
    "f_locals",
    "f_code",
    "tb_frame",
    "tb_next",
    "co_code",
    "func_globals",
    "im_func",
    "im_self",
    # String formatter attribute-traversal escapes
    "Formatter",
    "Template",
    "get_field",
    "get_value",
    # Direct C/C++ raw-fopen file I/O APIs that bypass Python's scoped open()
    "fromfile",
    "tofile",
    "memmap",
    "loadtxt",
    "savetxt",
    "genfromtxt",
    "recfromtxt",
    "recfromcsv",
    "save",
    "savez",
    "savez_compressed",
    "DataSource",
    "Importer",
    "external",
    "to_file",
    "from_file",
    "CodeGenerator",
    "DaeBuilder",
    "export_code",
})

_UNSAFE_LOADER_MODULES = frozenset({
    "pickle",
    "marshal",
    "shelve",
    "dill",
    "cloudpickle",
    "joblib",
    "numpy",
    "np",
    "torch",
    "yaml",
})

_UNSAFE_LOADER_ATTRS = frozenset({"load", "loads"})

_FORBIDDEN_SUBMODULES = frozenset({
    "scipy.io",
    "numpy.ctypeslib",
    "numpy.lib.npyio",
    "numpy.core.memmap",
    "numpy._core.memmap",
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

_AEROLIB_FUNCTIONS = frozenset({
    "atmosphere",
    "convert",
    "airfoil",
    "screen",
    "tradeoff",
    "sweep",
    "loads_weight",
    "class2_component_weights",
    "dynamics",
    "performance",
    "buildup",
    "mission_closure",
    "resolve_vehicle_taxonomy",
    "help",
})

_LEDGER_METHODS = frozenset({"get", "update", "bind", "import_csv", "rollback", "compare", "help"})
_ARTIFACT_METHODS = frozenset({"list", "read_bytes", "read_text", "read_json", "save_to_work", "help"})


def _json_default(obj: Any) -> Any:
    tolist = getattr(obj, "tolist", None)
    if callable(tolist):
        return tolist()
    item = getattr(obj, "item", None)
    if callable(item):
        try:
            return item()
        except Exception:  # noqa: BLE001
            pass
    return str(obj)


class _BoundedBuffer:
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


class _RpcError(RuntimeError):
    def __init__(self, exc_type: str, exc_msg: str, hint: str | None = None, is_validation: bool = False):
        super().__init__(exc_msg)
        self.exc_type = exc_type
        self.exc_msg = exc_msg
        self.hint = hint
        self.is_validation = is_validation


class _RpcClient:
    def __init__(self, in_stream: Any, out_stream: Any):
        self._in = in_stream
        self._out = out_stream

    def call(self, target: str, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        req = {
            "type": "rpc",
            "target": target,
            "method": method,
            "args": list(args),
            "kwargs": kwargs,
        }
        line = json.dumps(req, ensure_ascii=False, default=_json_default) + "\n"
        self._out.write(line)
        self._out.flush()
        resp_line = self._in.readline()
        if not resp_line:
            raise RuntimeError("Parent engineering RPC channel closed unexpectedly.")
        resp = json.loads(resp_line)
        if not resp.get("ok"):
            raise _RpcError(
                str(resp.get("exc_type") or "RuntimeError"),
                str(resp.get("exc_msg") or "aerolib call failed"),
                hint=resp.get("hint"),
                is_validation=bool(resp.get("is_validation")),
            )
        if resp.get("is_bytes"):
            return base64.b64decode(str(resp.get("result") or ""))
        return resp.get("result")


class _RemoteSubClient:
    def __init__(self, rpc: _RpcClient, target: str, methods: frozenset[str], docs: dict[str, str] | None = None):
        self._rpc = rpc
        self._target = target
        self._methods = methods
        doc_map = docs or {}
        for name in methods:
            setattr(self, name, self._make_method(name, doc_map.get(f"{target}.{name}", "")))

    def _make_method(self, name: str, doc: str):
        def _fn(*args: Any, **kwargs: Any) -> Any:
            return self._rpc.call(self._target, name, args, kwargs)

        _fn.__name__ = name
        _fn.__doc__ = doc or f"aerolib.{self._target}.{name}(...)"
        return _fn


def _make_proxy_aerolib(rpc: _RpcClient, docs: dict[str, str] | None = None) -> types.ModuleType:
    mod = types.ModuleType("aerolib")
    mod.__doc__ = "Sandboxed aerolib RPC facade."
    doc_map = docs or {}
    for fn_name in _AEROLIB_FUNCTIONS:
        def _make(name: str, doc: str):
            def _wrapper(*args: Any, **kwargs: Any) -> Any:
                return rpc.call("aerolib", name, args, kwargs)
            _wrapper.__name__ = name
            _wrapper.__doc__ = doc or f"aerolib.{name}(...)"
            return _wrapper
        setattr(mod, fn_name, _make(fn_name, doc_map.get(fn_name, "")))
    mod.ledger = _RemoteSubClient(rpc, "ledger", _LEDGER_METHODS, doc_map)  # type: ignore[attr-defined]
    mod.artifacts = _RemoteSubClient(rpc, "artifacts", _ARTIFACT_METHODS, doc_map)  # type: ignore[attr-defined]
    return mod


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
    cursor = root
    if rel:
        for part in [p for p in rel.replace("\\", "/").split("/") if p and p != "."]:
            if part == "..":
                raise PermissionError(f"Path {text!r} escapes /work.")
            cursor = cursor / part
            if cursor.is_symlink():
                raise PermissionError("Symlinks are forbidden inside /work.")
    target = cursor.resolve()
    if target != root and root not in target.parents:
        raise PermissionError(f"Path {text!r} escapes /work.")
    norm_rel = "" if target == root else str(target.relative_to(root))
    return target, norm_rel


def _make_scoped_open(
    work_dir: Path | None,
    written_paths: list[str],
    *,
    allow_work_write: bool,
    workspace_write_mode: str,
):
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
            if not allow_work_write:
                if workspace_write_mode == "deny":
                    raise PermissionError("POLICY_DENIED: Project policy forbids workspace writes (workspace_write=deny).")
                raise PermissionError(
                    "POLICY_ASK: Workspace writes require approval under workspace_write=ask. "
                    "Use `fs_write` to request approval instead of writing files inside `run_python`."
                )
            if not rel:
                raise IsADirectoryError("Cannot open /work directory itself for writing.")
            if target.suffix.lower() == ".vsp3":
                raise PermissionError(
                    "Direct .vsp3 writes are disabled in engineering Python; "
                    "build models in runtime='vsp' and save via fs_write(action='save_candidate')."
                )
            target.parent.mkdir(parents=True, exist_ok=True)
        handle = builtins.open(target, mode, buffering=buffering, encoding=encoding, errors=errors, newline=newline)
        if is_write:
            work_rel = f"/work/{rel}"
            if work_rel not in written_paths:
                written_paths.append(work_rel)
        return handle

    return scoped_open


def _install_audit_hook(work_dir: Path | None, tmp_dir: Path, allow_work_write: bool) -> None:
    """Install CPython audit hook locking down syscalls, ctypes, & filesystem access."""
    ro_roots: list[Path] = []
    site_roots: list[Path] = []
    for candidate in {
        sys.prefix,
        sys.base_prefix,
        sys.exec_prefix,
        sys.base_exec_prefix,
        "/usr/lib",
        "/usr/local/lib",
        "/usr/share",
        "/lib",
        "/lib64",
        *sys.path,
    }:
        if candidate:
            try:
                p = Path(candidate).resolve()
                if p.exists():
                    ro_roots.append(p)
                    if "site-packages" in p.parts or "dist-packages" in p.parts:
                        site_roots.append(p)
            except OSError:
                pass
    ro_exact = {
        Path("/dev/null"),
        Path("/dev/urandom"),
        Path("/dev/random"),
        Path("/etc/localtime"),
    }
    resolved_work = work_dir.resolve() if work_dir is not None else None
    resolved_tmp = tmp_dir.resolve()

    def _is_under(path: Path, root: Path) -> bool:
        return path == root or root in path.parents

    def _is_allowed_read(path: Path) -> bool:
        if path in ro_exact:
            return True
        if resolved_work is not None and _is_under(path, resolved_work):
            return True
        if _is_under(path, resolved_tmp):
            return True
        return any(_is_under(path, r) for r in ro_roots)

    def _is_allowed_write(path: Path) -> bool:
        if path == Path("/dev/null"):
            return True
        if _is_under(path, resolved_tmp):
            return True
        if allow_work_write and resolved_work is not None and _is_under(path, resolved_work):
            # Model persistence needs a separate save/overwrite decision.
            return path.suffix.lower() != '.vsp3'
        return False

    def _audit(event: str, args: tuple[Any, ...]) -> None:
        if event in {
            "subprocess.Popen",
            "os.system",
            "os.popen",
            "os.posix_spawn",
            "os.fork",
            "os.forkpty",
            "os.exec",
            "os.kill",
            "os.killpg",
            "os.symlink",
            "os.link",
            "socket.connect",
            "socket.bind",
            "socket.getaddrinfo",
            "socket.create_connection",
            "webbrowser.open",
            "urllib.Request",
            "http.client.connect",
            "ftplib.connect",
            "smtplib.connect",
        }:
            raise PermissionError(f"Sandbox blocked restricted operation: {event}")

        if event == "ctypes.dlopen":
            raw_lib = args[0] if args else None
            if raw_lib is not None:
                lib_str = os.fsdecode(raw_lib)
                if not lib_str.startswith("/"):
                    raise PermissionError(f"Sandbox blocked relative/system dlopen: {lib_str!r}")
                lib_path = Path(lib_str).resolve()
                if not any(_is_under(lib_path, r) for r in site_roots):
                    raise PermissionError(f"Sandbox blocked dlopen outside Python site-packages: {lib_path}")
        elif event == "ctypes.dlsym":
            sym = args[1] if len(args) > 1 else ""
            sym_str = sym.decode("utf-8", errors="ignore") if isinstance(sym, bytes) else str(sym)
            if not sym_str.startswith("PyCapsule_"):
                raise PermissionError(f"Sandbox blocked restricted ctypes symbol lookup: {sym_str!r}")
        elif event == "open":
            raw_path = args[0] if args else None
            mode = str(args[1] or "r") if len(args) > 1 else "r"
            flags = int(args[2] or 0) if len(args) > 2 and isinstance(args[2], int) else 0
            if isinstance(raw_path, int):
                return
            try:
                target = Path(os.fsdecode(raw_path)).resolve()
            except Exception as exc:  # noqa: BLE001
                raise PermissionError(f"Sandbox blocked invalid path open: {raw_path!r}") from exc
            is_write = any(ch in mode for ch in ("w", "a", "x", "+")) or bool(
                flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
            )
            if is_write:
                if not _is_allowed_write(target):
                    if (
                        allow_work_write
                        and resolved_work is not None
                        and _is_under(target, resolved_work)
                        and target.suffix.lower() == ".vsp3"
                    ):
                        raise PermissionError(
                            "Direct .vsp3 writes are disabled in engineering Python; "
                            "build models in runtime='vsp' and save via fs_write(action='save_candidate')."
                        )
                    raise PermissionError(f"Sandbox blocked write outside /work: {target}")
            elif not _is_allowed_read(target):
                raise PermissionError(f"Sandbox blocked read outside /work: {target}")
        elif event in {
            "os.remove",
            "os.unlink",
            "os.rmdir",
            "os.mkdir",
            "os.makedirs",
            "os.chmod",
            "os.chown",
            "os.truncate",
            "shutil.rmtree",
        }:
            raw_path = args[0] if args else None
            if raw_path is not None and not isinstance(raw_path, int):
                target = Path(os.fsdecode(raw_path)).resolve()
                if not _is_allowed_write(target):
                    raise PermissionError(f"Sandbox blocked filesystem mutation: {event}({target})")
        elif event in {"os.rename", "os.replace", "shutil.copyfile", "shutil.move"}:
            for raw_path in args[:2]:
                if raw_path is not None:
                    target = Path(os.fsdecode(raw_path)).resolve()
                    if not _is_allowed_write(target):
                        raise PermissionError(f"Sandbox blocked {event} outside /work: {target}")
        elif event in {"os.listdir", "os.scandir"}:
            raw_path = args[0] if args else "."
            if raw_path is not None and not isinstance(raw_path, int):
                target = Path(os.fsdecode(raw_path)).resolve()
                if not _is_allowed_read(target):
                    raise PermissionError(f"Sandbox blocked directory listing outside /work: {target}")

    sys.addaudithook(_audit)


def _make_safe_builtins(
    work_dir: Path | None,
    stdout_buf: _BoundedBuffer,
    sandbox_aero: Any,
    written_paths: list[str],
    *,
    allow_work_write: bool,
    workspace_write_mode: str,
) -> dict[str, Any]:
    allowed = {
        name: getattr(builtins, name)
        for name in dir(builtins)
        if not name.startswith("_") and name not in _BLOCKED_BUILTINS
    }
    real_import = builtins.__import__

    def guarded_import(name: str, globals_: Any = None, locals_: Any = None, fromlist: Any = (), level: int = 0):
        full_name = str(name)
        parts = full_name.split(".")
        root = parts[0]
        if (
            level != 0
            or full_name in _FORBIDDEN_SUBMODULES
            or any(full_name.startswith(sub + ".") for sub in _FORBIDDEN_SUBMODULES)
            or any(p.startswith("_") or p in _FORBIDDEN_ATTR_OR_IMPORT_NAMES for p in parts)
        ):
            raise ImportError(f"Import of {name!r} is not allowed in engineering Python scripts.")
        if fromlist:
            unsafe_loader_mod = any(p in _UNSAFE_LOADER_MODULES for p in parts)
            for item in fromlist:
                s = str(item)
                if (
                    s == "*"
                    or s.startswith("_")
                    or s in _FORBIDDEN_ATTR_OR_IMPORT_NAMES
                    or (unsafe_loader_mod and s in _UNSAFE_LOADER_ATTRS)
                ):
                    raise ImportError(f"Import of {s!r} from {name!r} is not allowed.")
                if f"{full_name}.{s}" in _FORBIDDEN_SUBMODULES:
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
        if root == "string":
            if len(parts) > 1:
                raise ImportError("Only `import string` (character constants) is allowed.")
            if fromlist:
                for item in fromlist:
                    if str(item) not in _ALLOWED_STRING_ATTRS:
                        raise ImportError(f"Import of {item!r} from 'string' is not allowed.")
            return _SAFE_STRING_MODULE
        if root not in _ALLOWED_IMPORTS:
            raise ImportError(f"Import of {root!r} is not allowed in engineering Python scripts.")
        return real_import(name, globals_, locals_, fromlist, level)

    def thread_safe_print(*args: Any, sep: str = " ", end: str = "\n", file: Any = None, flush: bool = False) -> None:
        target = stdout_buf if file is None else file
        builtins.print(*args, sep=sep, end=end, file=target, flush=flush)

    allowed["__import__"] = guarded_import
    allowed["print"] = thread_safe_print
    allowed["open"] = _make_scoped_open(
        work_dir,
        written_paths,
        allow_work_write=allow_work_write,
        workspace_write_mode=workspace_write_mode,
    )
    return allowed


def _safe_json_value(value: Any, max_chars: int = 16_000) -> str:
    if value is None:
        return ""
    try:
        text = json.dumps(value, ensure_ascii=False, default=_json_default)
    except Exception:  # noqa: BLE001
        text = repr(value)
    return text[:max_chars] + ("…[truncated]" if len(text) > max_chars else "")


def main() -> None:
    proto_in_fd = os.dup(0)
    proto_out_fd = os.dup(1)
    devnull_fd = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull_fd, 0)
    os.dup2(devnull_fd, 1)
    os.dup2(devnull_fd, 2)
    os.close(devnull_fd)

    proto_in = os.fdopen(proto_in_fd, "r", encoding="utf-8", buffering=1)
    proto_out = os.fdopen(proto_out_fd, "w", encoding="utf-8", buffering=1)

    raw_req = proto_in.readline()
    if not raw_req:
        return
    req = json.loads(raw_req)
    code = str(req.get("code") or "")
    work_dir_str = req.get("work_dir")
    work_dir = Path(work_dir_str) if work_dir_str else None
    tmp_dir = Path(str(req.get("tmp_dir") or "/tmp"))
    allow_work_write = bool(req.get("allow_work_write", True))
    workspace_write_mode = str(req.get("workspace_write_mode") or ("allow" if allow_work_write else "ask"))
    cpu_limit = max(2, int(float(req.get("timeout_s") or 60.0) + 5))

    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit))
    except (ValueError, OSError):
        pass
    try:
        fsize = 64 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
    except (ValueError, OSError):
        pass

    import numpy as np

    stdout_buf = _BoundedBuffer()
    sys.stdout = stdout_buf  # type: ignore[assignment]
    sys.stderr = stdout_buf  # type: ignore[assignment]

    rpc = _RpcClient(proto_in, proto_out)
    aero_docs = req.get("aero_docs") if isinstance(req.get("aero_docs"), dict) else {}
    sandbox_aero = _make_proxy_aerolib(rpc, aero_docs)
    written_paths: list[str] = []
    ns: dict[str, Any] = {
        "__builtins__": _make_safe_builtins(
            work_dir,
            stdout_buf,
            sandbox_aero,
            written_paths,
            allow_work_write=allow_work_write,
            workspace_write_mode=workspace_write_mode,
        ),
        "__name__": "__main__",
        "aerolib": sandbox_aero,
        "aero": sandbox_aero,
        "al": sandbox_aero,
        "np": np,
        "math": math,
        "json": json,
    }

    _install_audit_hook(work_dir, tmp_dir, allow_work_write)

    try:
        compiled = compile(code, "<aerolib_script>", "exec")
        exec(compiled, ns, ns)  # noqa: S102 - isolated child process sandbox
        result_msg = {
            "type": "done",
            "ok": True,
            "stdout": stdout_buf.getvalue()[:24_000],
            "value": _safe_json_value(ns.get("RESULT")),
            "files_written": written_paths[:50],
        }
    except _RpcError as exc:
        line_no: int | None = None
        if exc.__traceback__ is not None:
            for frame in reversed(traceback.extract_tb(exc.__traceback__)):
                if frame.filename == "<aerolib_script>":
                    line_no = frame.lineno
                    break
        result_msg = {
            "type": "done",
            "ok": False,
            "exc_type": exc.exc_type,
            "exc_msg": exc.exc_msg,
            "hint": exc.hint,
            "is_validation": exc.is_validation,
            "line_no": line_no,
            "tb": "" if exc.is_validation else "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)[-4:])[:2400],
            "stdout": stdout_buf.getvalue()[:12_000],
            "files_written": written_paths[:50],
        }
    except BaseException as exc:  # noqa: BLE001
        line_no = None
        if exc.__traceback__ is not None:
            for frame in reversed(traceback.extract_tb(exc.__traceback__)):
                if frame.filename == "<aerolib_script>":
                    line_no = frame.lineno
                    break
        result_msg = {
            "type": "done",
            "ok": False,
            "exc_type": type(exc).__name__,
            "exc_msg": str(exc),
            "hint": None,
            "is_validation": False,
            "line_no": line_no,
            "tb": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)[-4:])[:2400],
            "stdout": stdout_buf.getvalue()[:12_000],
            "files_written": written_paths[:50],
        }

    proto_out.write(json.dumps(result_msg, ensure_ascii=False, default=_json_default) + "\n")
    proto_out.flush()


if __name__ == "__main__":
    main()
