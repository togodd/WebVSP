"""OpenVSP 3.55.0 child worker supporting both single-shot and persistent `--daemon` warm-pool mode."""
from __future__ import annotations

import contextlib
import ctypes
import gc
import json
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import WorkerDiagnosticError, sanitize_json
from native_worker.config import RUNS_DIR, set_job_temp_env
from native_worker.ops_analysis import (
    GENERIC_ANALYSES,
    run_comp_mass,
    run_generic_analysis,
)
from native_worker.ops_inspect import run_inspect
from native_worker.ops_model import run_blank, run_candidate_create, run_python
from native_worker.ops_render import run_render_views
from native_worker.ops_vspaero import run_vspaero

_STRUCTURED_CODE_RE = re.compile(r"^([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+):\s*(.*)$", re.DOTALL)


def extract_error_code(exc: Exception) -> str:
    """Preserve structured UPPER_SNAKE error codes prefixed on exception messages."""
    match = _STRUCTURED_CODE_RE.match(str(exc).strip())
    return match.group(1) if match else "NATIVE_WORKER_FAILED"


def _rss_bytes() -> int:
    try:
        fields = Path("/proc/self/statm").read_text(encoding="ascii").split()
        if len(fields) >= 2:
            return int(fields[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        pass
    return 0


_LIBC = None
with contextlib.suppress(Exception):
    _LIBC = ctypes.CDLL(None)


def _flush_c_stdio() -> None:
    """Flush C-level stdout/stderr buffers so OpenVSP output never bleeds across warm jobs."""
    if _LIBC is not None:
        with contextlib.suppress(Exception):
            _LIBC.fflush(None)


def _reset_vsp_state() -> None:
    """Reset OpenVSP global model/results/error state and temp dir cleanly between warm-pool jobs."""
    with contextlib.suppress(Exception):
        vsp.ClearVSPModel()
    with contextlib.suppress(Exception):
        vsp.DeleteAllResults()
    with contextlib.suppress(Exception):
        err_mgr = vsp.ErrorMgrSingleton.getInstance()
        while err_mgr.GetNumTotalErrors() > 0:
            err_mgr.PopLastError()
    with contextlib.suppress(OSError):
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        os.chdir(RUNS_DIR)
        set_job_temp_env(RUNS_DIR)
    gc.collect()


def _dispatch(
    op: str, args: dict[str, Any], snapshot_file: str | None, snapshot_sha: str, workdir: Path,
) -> dict[str, Any]:
    if op == "blank_base":
        return run_blank(workdir)
    if not snapshot_file or not Path(snapshot_file).is_file():
        raise ValueError("Missing frozen .vsp3 snapshot file")
    case_path = workdir / "case.vsp3"
    case_path.write_bytes(Path(snapshot_file).read_bytes())
    if op == "python":
        return run_python(case_path, args, workdir)

    vsp.ClearVSPModel()
    vsp.ReadVSPFile(str(case_path))
    vsp.SetVSP3FileName(str(case_path))
    vsp.Update()
    if op == "candidate_inspect":
        return run_inspect(snapshot_sha, args)
    if op == "candidate_create":
        return run_candidate_create(case_path, snapshot_sha, args, workdir)
    if op == "render_views":
        return run_render_views(snapshot_sha, args, workdir)
    if op == "native_analysis":
        options = args.get("options") or {}
        analysis = options.get("analysis")
        if analysis == "comp_mass":
            return run_comp_mass(snapshot_sha, options, workdir)
        if analysis == "vspaero_sweep":
            return run_vspaero(snapshot_sha, options, workdir, stability=False)
        if analysis == "vspaero_stability":
            return run_vspaero(snapshot_sha, options, workdir, stability=True)
        if analysis in GENERIC_ANALYSES:
            return run_generic_analysis(snapshot_sha, options, workdir)
        raise ValueError(f"Unsupported native_worker analysis: {analysis}")
    raise ValueError(f"Unsupported native_worker operation: {op}")


def _run_one_request(req: dict[str, Any], *, proto_write: Any = None) -> bool:
    """Execute one request dict, writing JSON to `output_file` (or stdout). Returns True on handled completion."""
    output_file = req.get("output_file")

    def _emit(payload: dict[str, Any]) -> None:
        encoded = json.dumps(sanitize_json(payload), allow_nan=False)
        if output_file:
            Path(output_file).write_text(encoded, encoding="utf-8")
        elif proto_write is not None:
            proto_write(encoded)
        else:
            sys.stdout.write(encoded)

    requested_workdir = req.get("workdir")
    with contextlib.ExitStack() as stack:
        if requested_workdir:
            workdir = Path(requested_workdir)
            workdir.mkdir(parents=True, exist_ok=True)
        else:
            workdir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="vsp-job-")))
        set_job_temp_env(workdir)
        os.chdir(workdir)
        try:
            out = _dispatch(
                req["operation"],
                req.get("args") or {},
                req.get("snapshot_file"),
                req.get("snapshot_sha256") or "",
                workdir,
            )
            _emit(out)
            return True
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - prevent sys.exit() in user scripts from killing daemon
            if isinstance(exc, SystemExit):
                code = "SCRIPT_EXITED"
                msg = f"Script called sys.exit({exc.code!r})."
            else:
                code = exc.code if isinstance(exc, WorkerDiagnosticError) else extract_error_code(exc)
                msg = exc.raw_message if isinstance(exc, WorkerDiagnosticError) else str(exc)
            err_payload: dict[str, Any] = {
                "ok": False,
                "code": code,
                "message": msg,
                "effect_state": "no_change",
                "trace": traceback.format_exc()[-800:],
            }
            if isinstance(exc, WorkerDiagnosticError):
                if exc.diagnostic:
                    err_payload["diagnostic"] = exc.diagnostic
                if exc.next_action:
                    err_payload["next_action"] = exc.next_action
            _emit(err_payload)
            return False


def _daemon_main() -> int:
    """Persistent warm-worker loop over a private duplicated stdout protocol FD."""
    # Claim private protocol FD and silence raw fd 1/2 BEFORE any extra imports so
    # noisy library output can never corrupt the ready handshake.
    proto_fd = os.dup(1)
    proto_out = os.fdopen(proto_fd, "w", encoding="utf-8", buffering=1)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull_fd, 1)
    os.dup2(devnull_fd, 2)
    os.close(devnull_fd)

    # Pre-import vspkit once so warm `python` jobs pay zero import latency.
    with contextlib.suppress(Exception):
        import vspkit  # noqa: F401

    # Signal ready to parent pool.
    proto_out.write(json.dumps({"ready": True, "pid": os.getpid(), "rss_bytes": _rss_bytes()}) + "\n")
    proto_out.flush()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            proto_out.write(json.dumps({"done": True, "ok": False, "error": f"Invalid JSON: {exc}", "rss_bytes": _rss_bytes()}) + "\n")
            proto_out.flush()
            continue
        if req.get("op") == "shutdown":
            break

        log_file = req.get("log_file")
        log_fd: int | None = None
        ok = False
        try:
            if log_file:
                Path(log_file).parent.mkdir(parents=True, exist_ok=True)
                log_fd = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                os.dup2(log_fd, 1)
                os.dup2(log_fd, 2)
            ok = _run_one_request(req)
        finally:
            with contextlib.suppress(Exception):
                sys.stdout.flush()
                sys.stderr.flush()
            _flush_c_stdio()
            if log_fd is not None:
                null_fd = os.open(os.devnull, os.O_WRONLY)
                os.dup2(null_fd, 1)
                os.dup2(null_fd, 2)
                os.close(null_fd)
                os.close(log_fd)
            _reset_vsp_state()

        proto_out.write(json.dumps({"done": True, "ok": ok, "rss_bytes": _rss_bytes()}) + "\n")
        proto_out.flush()

    with contextlib.suppress(Exception):
        proto_out.close()
    return 0


def main() -> int:
    if "--daemon" in sys.argv[1:]:
        return _daemon_main()
    req = json.loads(sys.stdin.read())
    _run_one_request(req)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
