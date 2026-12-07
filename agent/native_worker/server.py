"""Hardened HTTP service for the Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field


CACHE_DIR = Path(os.environ.get("WEBVSP_NATIVE_CACHE_DIR", "/tmp/vsp-worker-cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)
RUNS_DIR = Path(os.environ.get("WEBVSP_NATIVE_RUNS_DIR", "/tmp/vsp-worker-runs"))
RUNS_DIR.mkdir(parents=True, exist_ok=True)

VSPAERO_BIN = Path("/usr/local/bin/vspaero")
OPENMP_THREADS = max(1, min(int(os.environ.get("WEBVSP_NATIVE_NCPU", "8")), os.cpu_count() or 4))
MAX_CONCURRENCY = max(1, min(int(os.environ.get("WEBVSP_NATIVE_MAX_CONCURRENCY", "2")), 16))
CACHE_MAX_BYTES = max(
    1024 * 1024,
    int(os.environ.get("WEBVSP_NATIVE_CACHE_MAX_BYTES", str(2 * 1024 * 1024 * 1024))),
)
STEP_MARKER = Path("/opt/openvsp/.step_enabled")

_EXEC_SEM = threading.BoundedSemaphore(MAX_CONCURRENCY)
_CACHE_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
_ACTIVE_JOBS = 0
_INFLIGHT_SHAS: dict[str, int] = {}

_ENV_WHITELIST = ("PATH", "PYTHONPATH", "LANG", "LC_ALL")


def _solver_build_hash() -> str:
    h = hashlib.sha256()
    if VSPAERO_BIN.is_file():
        h.update(VSPAERO_BIN.read_bytes())
    h.update(b":native-openmp-v2")
    if STEP_MARKER.is_file():
        h.update(b":step-ap203")
    return h.hexdigest()


SOLVER_BUILD = _solver_build_hash()
STEP_EXPORT_AVAILABLE = STEP_MARKER.is_file()
app = FastAPI(title="WebVSP Native OpenVSP Worker", version="3.55.0")


class ExecuteRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    timeout_s: int = Field(default=300, ge=5, le=900)


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _cache_usage_bytes() -> int:
    total = 0
    for entry in CACHE_DIR.glob("*.vsp3"):
        try:
            total += entry.stat().st_size
        except OSError:
            continue
    return total


def _evict_cache_locked(protected_sha: str = "") -> None:
    entries: list[tuple[float, int, str, Path]] = []
    total = 0
    for path in CACHE_DIR.glob("*.vsp3"):
        try:
            st = path.stat()
        except OSError:
            continue
        total += st.st_size
        entries.append((st.st_mtime, st.st_size, path.stem, path))
    if total <= CACHE_MAX_BYTES:
        return
    with _STATE_LOCK:
        pinned = {sha for sha, cnt in _INFLIGHT_SHAS.items() if cnt > 0}
    if protected_sha:
        pinned.add(protected_sha)
    entries.sort(key=lambda item: (item[0], item[2]))
    for _mtime, size, stem, path in entries:
        if total <= CACHE_MAX_BYTES:
            break
        if stem in pinned:
            continue
        try:
            path.unlink(missing_ok=True)
            total -= size
        except OSError:
            continue


def _touch_cache(path: Path) -> None:
    try:
        os.utime(path, None)
    except OSError:
        pass


def _cache_write(sha: str, raw: bytes) -> Path:
    if not _HEX64.fullmatch(sha):
        raise ValueError("Invalid snapshot_sha256")
    with _CACHE_LOCK:
        cached = CACHE_DIR / f"{sha}.vsp3"
        if cached.is_file():
            _touch_cache(cached)
            return cached
        tmp = CACHE_DIR / f"{sha}.{uuid.uuid4().hex}.tmp"
        try:
            tmp.write_bytes(raw)
            tmp.replace(cached)
        finally:
            tmp.unlink(missing_ok=True)
        _evict_cache_locked(protected_sha=sha)
        return cached


def _resolve_snapshot(args: dict[str, Any]) -> tuple[Path | None, str]:
    sha = args.get("snapshot_sha256")
    b64 = args.get("snapshot_base64")
    if not sha:
        return None, ""
    if not isinstance(sha, str) or not _HEX64.fullmatch(sha):
        raise ValueError("Invalid snapshot_sha256")
    if b64:
        raw = base64.b64decode(b64, validate=True)
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError("Snapshot integrity mismatch")
        return _cache_write(sha, raw), sha
    with _CACHE_LOCK:
        cached = CACHE_DIR / f"{sha}.vsp3"
        if cached.is_file():
            _touch_cache(cached)
            return cached, sha
    return None, sha


def _child_env(workdir: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_WHITELIST if k in os.environ}
    env["HOME"] = str(workdir)
    env["TMPDIR"] = str(workdir)
    env["OMP_NUM_THREADS"] = str(OPENMP_THREADS)
    env["WEBVSP_NATIVE_NCPU"] = str(OPENMP_THREADS)
    return env


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        proc.kill()


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    with _STATE_LOCK:
        active = _ACTIVE_JOBS
    return {
        "ok": True,
        "engine": "native_openvsp",
        "version": "3.55.0",
        "openmp_threads": OPENMP_THREADS,
        "max_concurrency": MAX_CONCURRENCY,
        "active_jobs": active,
        "cache_bytes": _cache_usage_bytes(),
        "cache_max_bytes": CACHE_MAX_BYTES,
        "step_export": STEP_EXPORT_AVAILABLE,
        "solver_build": SOLVER_BUILD,
    }


@app.get("/solver_build")
def solver_build() -> dict[str, str]:
    return {"solver_build": SOLVER_BUILD}


@app.post("/execute")
def execute(req: ExecuteRequest) -> dict[str, Any]:
    global _ACTIVE_JOBS
    if req.operation == "solver_build":
        return {"solver_build": SOLVER_BUILD}
    args = dict(req.args)
    snap_path: Path | None = None
    snap_sha = ""
    if req.operation != "blank_base":
        try:
            snap_path, snap_sha = _resolve_snapshot(args)
        except Exception as exc:
            return {"ok": False, "code": "INVALID_ARGUMENT", "message": str(exc), "effect_state": "no_change"}
        if snap_sha and snap_path is None:
            return {"ok": False, "code": "SNAPSHOT_MISS", "message": "Snapshot handle not cached on native worker.", "effect_state": "no_change"}
        args.pop("snapshot_base64", None)

    if snap_sha:
        with _STATE_LOCK:
            _INFLIGHT_SHAS[snap_sha] = _INFLIGHT_SHAS.get(snap_sha, 0) + 1

    try:
        with _EXEC_SEM:
            with _STATE_LOCK:
                _ACTIVE_JOBS += 1
            job_dir = RUNS_DIR / f"job-{uuid.uuid4().hex}"
            workdir = job_dir / "work"
            out_path = job_dir / "result.json"
            proc: subprocess.Popen[str] | None = None
            raw_out = ""
            stdout = ""
            stderr = ""
            returncode = -1
            try:
                workdir.mkdir(parents=True, exist_ok=True)
                if snap_sha and snap_path is not None and not snap_path.is_file():
                    return {
                        "ok": False,
                        "code": "SNAPSHOT_MISS",
                        "message": "Snapshot handle evicted before execution.",
                        "effect_state": "no_change",
                    }
                payload = json.dumps({
                    "operation": req.operation,
                    "args": args,
                    "snapshot_file": str(snap_path) if snap_path else None,
                    "snapshot_sha256": snap_sha,
                    "output_file": str(out_path),
                    "workdir": str(workdir),
                })
                proc = subprocess.Popen(
                    [sys.executable, "-m", "native_worker.vsp_runner"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=_child_env(workdir),
                    start_new_session=True,
                )
                try:
                    stdout, stderr = proc.communicate(input=payload, timeout=req.timeout_s)
                    returncode = proc.returncode
                except subprocess.TimeoutExpired:
                    _kill_process_group(proc)
                    try:
                        proc.communicate(timeout=5)
                    except Exception:
                        proc.wait()
                    return {
                        "ok": False,
                        "code": "HOST_TIMEOUT",
                        "message": f"Native worker exceeded {req.timeout_s}s timeout.",
                        "effect_state": "no_change",
                    }
                raw_out = out_path.read_text(encoding="utf-8") if out_path.is_file() else ""
            finally:
                if proc is not None and proc.poll() is None:
                    _kill_process_group(proc)
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        pass
                shutil.rmtree(job_dir, ignore_errors=True)
                with _STATE_LOCK:
                    _ACTIVE_JOBS = max(0, _ACTIVE_JOBS - 1)
    finally:
        if snap_sha:
            with _STATE_LOCK:
                remaining = _INFLIGHT_SHAS.get(snap_sha, 1) - 1
                if remaining <= 0:
                    _INFLIGHT_SHAS.pop(snap_sha, None)
                else:
                    _INFLIGHT_SHAS[snap_sha] = remaining

    if not raw_out.strip():
        return {
            "ok": False,
            "code": "NATIVE_WORKER_FAILED",
            "message": (stderr or stdout or f"Native worker exited with status {returncode}").strip()[-500:],
            "effect_state": "no_change",
        }
    try:
        result = json.loads(raw_out)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "code": "NATIVE_WORKER_FAILED",
            "message": f"Invalid JSON from native worker: {raw_out[-300:]}",
            "effect_state": "no_change",
        }
    if isinstance(result, dict) and isinstance(result.get("snapshot_sha256"), str):
        if result.get("snapshot_base64"):
            raw = base64.b64decode(result["snapshot_base64"])
            _cache_write(result["snapshot_sha256"], raw)
        result["snapshot_cache_protocol"] = 1
    return result
