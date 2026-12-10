"""Hardened HTTP service for the Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar."""
from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
import weakref
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from pydantic import BaseModel, Field

from native_worker.config import (
    CACHE_DIR,
    CACHE_MAX_BYTES,
    MAX_CONCURRENCY,
    OPENMP_THREADS,
    RUNS_DIR,
    STEP_MARKER,
    VSPAERO_BIN,
    WARM_POOL_ENABLED,
    build_worker_env,
)
from native_worker.worker_pool import WarmWorkerPool, kill_process_group_pid

CACHE_DIR.mkdir(parents=True, exist_ok=True)
RUNS_DIR.mkdir(parents=True, exist_ok=True)
for _dir in (CACHE_DIR, RUNS_DIR):
    try:
        os.chmod(_dir, 0o700)
    except OSError:
        pass

_CACHE_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
_ACTIVE_JOBS = 0
_INFLIGHT_SHAS: dict[str, int] = {}
# Content-addressed cache entries whose SHA-256 has been verified by this process:
# sha -> (st_size, st_mtime_ns), avoiding full-file SHA-256 re-hashing under _CACHE_LOCK.
_VERIFIED_CACHE: dict[str, tuple[int, int]] = {}
_SEM_BY_LOOP: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)

_DISCONNECT_POLL_S = 0.25


def _exec_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _SEM_BY_LOOP.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(MAX_CONCURRENCY)
        _SEM_BY_LOOP[loop] = sem
    return sem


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
_POOL_BY_LOOP: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, WarmWorkerPool] = (
    weakref.WeakKeyDictionary()
)


def _warm_pool() -> WarmWorkerPool:
    loop = asyncio.get_running_loop()
    pool = _POOL_BY_LOOP.get(loop)
    if pool is None:
        pool = WarmWorkerPool(MAX_CONCURRENCY)
        _POOL_BY_LOOP[loop] = pool
    return pool


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    if WARM_POOL_ENABLED:
        await _warm_pool().prewarm()
    try:
        yield
    finally:
        for pool in list(_POOL_BY_LOOP.values()):
            await pool.shutdown()


app = FastAPI(title="WebVSP Native OpenVSP Worker", version="3.55.0", lifespan=_lifespan)


class ExecuteRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    timeout_s: int = Field(default=300, ge=5, le=900)


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class _PinGuard:
    """Thread-safe per-request cache-pin coordinator preventing pin leaks on cancel races."""

    def __init__(self) -> None:
        self._cancelled = False
        self._pinned: list[str] = []

    @property
    def is_cancelled(self) -> bool:
        with _STATE_LOCK:
            return self._cancelled

    def try_pin(self, sha: str) -> bool:
        if not sha:
            return False
        with _STATE_LOCK:
            if self._cancelled:
                return False
            _INFLIGHT_SHAS[sha] = _INFLIGHT_SHAS.get(sha, 0) + 1
            self._pinned.append(sha)
            return True

    def release_all(self) -> None:
        with _STATE_LOCK:
            self._cancelled = True
            for sha in self._pinned:
                remaining = _INFLIGHT_SHAS.get(sha, 1) - 1
                if remaining <= 0:
                    _INFLIGHT_SHAS.pop(sha, None)
                else:
                    _INFLIGHT_SHAS[sha] = remaining
            self._pinned.clear()


def _cache_usage_bytes() -> int:
    total = 0
    for entry in CACHE_DIR.glob("*.vsp3"):
        try:
            total += entry.stat().st_size
        except OSError:
            continue
    return total


def _evict_cache_locked(protected_sha: str = "", reserve_bytes: int = 0) -> None:
    entries: list[tuple[float, int, str, Path]] = []
    total = 0
    for path in CACHE_DIR.glob("*.vsp3"):
        try:
            st = path.stat()
        except OSError:
            continue
        total += st.st_size
        entries.append((st.st_mtime, st.st_size, path.stem, path))
    target_limit = max(0, CACHE_MAX_BYTES - max(0, reserve_bytes))
    if total <= target_limit:
        return
    with _STATE_LOCK:
        pinned = {sha for sha, cnt in _INFLIGHT_SHAS.items() if cnt > 0}
    if protected_sha:
        pinned.add(protected_sha)
    entries.sort(key=lambda item: (item[0], item[2]))
    for _mtime, size, stem, path in entries:
        if total <= target_limit:
            break
        if stem in pinned:
            continue
        try:
            path.unlink(missing_ok=True)
            _VERIFIED_CACHE.pop(stem, None)
            total -= size
        except OSError:
            continue


def _touch_and_record_locked(cached: Path, sha: str) -> None:
    try:
        os.utime(cached, None)
    except OSError:
        pass
    try:
        st = cached.stat()
        _VERIFIED_CACHE[sha] = (st.st_size, st.st_mtime_ns)
    except OSError:
        _VERIFIED_CACHE.pop(sha, None)


def _ensure_cache_dir() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(CACHE_DIR, 0o700)
    except OSError:
        pass


def _stat_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def _verify_cached_file(cached: Path, sha: str, *, pin_guard: _PinGuard | None = None) -> bool:
    """Verify cache entry integrity without holding _CACHE_LOCK during SHA-256 hashing."""
    if not isinstance(sha, str) or not _HEX64.fullmatch(sha):
        return False
    with _CACHE_LOCK:
        sig = _stat_sig(cached)
        if sig is None:
            _VERIFIED_CACHE.pop(sha, None)
            return False
        if _VERIFIED_CACHE.get(sha) == sig:
            _touch_and_record_locked(cached, sha)
            if pin_guard is not None and not pin_guard.try_pin(sha):
                return False
            return True

    # Cold cache entry (e.g. after restart): read & hash outside _CACHE_LOCK.
    try:
        actual = hashlib.sha256(cached.read_bytes()).hexdigest()
    except OSError:
        return False

    with _CACHE_LOCK:
        cur_sig = _stat_sig(cached)
        if cur_sig is None:
            _VERIFIED_CACHE.pop(sha, None)
            return False
        if actual != sha:
            if cur_sig == sig:
                with contextlib.suppress(OSError):
                    cached.unlink(missing_ok=True)
                _VERIFIED_CACHE.pop(sha, None)
            return False
        if cur_sig != sig and _VERIFIED_CACHE.get(sha) != cur_sig:
            return False
        _touch_and_record_locked(cached, sha)
        if pin_guard is not None and not pin_guard.try_pin(sha):
            return False
        return True


def _cache_write(sha: str, raw: bytes, *, pin_guard: _PinGuard | None = None) -> Path:
    if not isinstance(sha, str) or not _HEX64.fullmatch(sha):
        raise ValueError("Invalid snapshot_sha256")
    actual = hashlib.sha256(raw).hexdigest()
    if actual != sha:
        raise ValueError(f"Snapshot SHA-256 mismatch: expected {sha[:12]}, got {actual[:12]}")
    _ensure_cache_dir()
    cached = CACHE_DIR / f"{sha}.vsp3"
    # Fast path: already verified in cache -> skip temp file write entirely.
    if _verify_cached_file(cached, sha, pin_guard=pin_guard):
        return cached
    if pin_guard is not None and pin_guard.is_cancelled:
        return cached
    # Evict before writing temp file so a near-full tmpfs does not hit ENOSPC before LRU reclaim.
    with _CACHE_LOCK:
        _ensure_cache_dir()
        _evict_cache_locked(protected_sha=sha, reserve_bytes=len(raw))
    tmp = CACHE_DIR / f"{sha}.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_bytes(raw)
        with _CACHE_LOCK:
            _ensure_cache_dir()
            sig = _stat_sig(cached)
            if sig is not None and _VERIFIED_CACHE.get(sha) == sig:
                _touch_and_record_locked(cached, sha)
                if pin_guard is not None:
                    pin_guard.try_pin(sha)
                return cached
            _evict_cache_locked(protected_sha=sha, reserve_bytes=len(raw))
            tmp.replace(cached)
            st = cached.stat()
            _VERIFIED_CACHE[sha] = (st.st_size, st.st_mtime_ns)
            _evict_cache_locked(protected_sha=sha)
            if pin_guard is not None:
                pin_guard.try_pin(sha)
            return cached
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def _resolve_snapshot(args: dict[str, Any], *, pin_guard: _PinGuard | None = None) -> tuple[Path | None, str]:
    sha = args.get("snapshot_sha256")
    b64 = args.get("snapshot_base64")
    if not sha:
        return None, ""
    if not isinstance(sha, str) or not _HEX64.fullmatch(sha):
        raise ValueError("Invalid snapshot_sha256")
    if b64:
        raw = base64.b64decode(b64, validate=True)
        return _cache_write(sha, raw, pin_guard=pin_guard), sha
    cached = CACHE_DIR / f"{sha}.vsp3"
    if _verify_cached_file(cached, sha, pin_guard=pin_guard):
        return cached, sha
    return None, sha


def _child_env(workdir: Path) -> dict[str, str]:
    return build_worker_env(workdir)


def _kill_process_group_pid(pid: int) -> None:
    kill_process_group_pid(pid)


async def _acquire_slot(sem: asyncio.Semaphore, request: Request) -> bool:
    """Acquire concurrency slot while aborting promptly if the HTTP client disconnects."""
    acquire_task = asyncio.create_task(sem.acquire())
    try:
        while True:
            done, _ = await asyncio.wait({acquire_task}, timeout=_DISCONNECT_POLL_S)
            if done:
                acquire_task.result()
                return True
            if await request.is_disconnected():
                acquire_task.cancel()
                try:
                    await acquire_task
                except asyncio.CancelledError:
                    return False
                # Acquired right as cancel raced — release immediately.
                sem.release()
                return False
    except BaseException:
        if not acquire_task.done():
            acquire_task.cancel()
            try:
                await acquire_task
            except asyncio.CancelledError:
                pass
            else:
                sem.release()
        elif not acquire_task.cancelled() and acquire_task.exception() is None:
            sem.release()
        raise


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    with _STATE_LOCK:
        active = _ACTIVE_JOBS
    pool_stats: dict[str, int] = {}
    if WARM_POOL_ENABLED and _POOL_BY_LOOP:
        for pool in list(_POOL_BY_LOOP.values()):
            for k, v in pool.stats().items():
                pool_stats[k] = pool_stats.get(k, 0) + v
    return {
        "ok": True,
        "engine": "native_openvsp",
        "version": "3.55.0",
        "openmp_threads": OPENMP_THREADS,
        "max_concurrency": MAX_CONCURRENCY,
        "active_jobs": active,
        "warm_pool_enabled": WARM_POOL_ENABLED,
        **pool_stats,
        "cache_bytes": _cache_usage_bytes(),
        "cache_max_bytes": CACHE_MAX_BYTES,
        "step_export": STEP_EXPORT_AVAILABLE,
        "render_views": True,
        "solver_build": SOLVER_BUILD,
    }


@app.get("/solver_build")
def solver_build() -> dict[str, str]:
    return {"solver_build": SOLVER_BUILD}


@app.post("/execute")
async def execute(req: ExecuteRequest, request: Request) -> dict[str, Any]:
    global _ACTIVE_JOBS
    if req.operation == "solver_build":
        return {"solver_build": SOLVER_BUILD}

    sem = _exec_semaphore()
    if not await _acquire_slot(sem, request):
        return {
            "ok": False,
            "code": "CLIENT_DISCONNECTED",
            "message": "Client disconnected while waiting for native worker slot.",
            "effect_state": "no_change",
        }

    args = dict(req.args)
    snap_path: Path | None = None
    snap_sha = ""
    pin_guard = _PinGuard()
    raw_out = ""
    stdout = ""
    stderr = ""
    returncode = -1
    try:
        # Resolve and pin snapshot AFTER acquiring the concurrency slot so queued bursts
        # can never pin more than MAX_CONCURRENCY snapshots and overflow /tmp tmpfs.
        if req.operation != "blank_base":
            try:
                snap_path, snap_sha = await asyncio.to_thread(_resolve_snapshot, args, pin_guard=pin_guard)
            except OSError as exc:
                return {"ok": False, "code": "CACHE_WRITE_FAILED", "message": f"Snapshot cache I/O error: {exc}", "effect_state": "no_change"}
            except Exception as exc:
                return {"ok": False, "code": "INVALID_ARGUMENT", "message": str(exc), "effect_state": "no_change"}
            if snap_sha and snap_path is None:
                return {"ok": False, "code": "SNAPSHOT_MISS", "message": "Snapshot handle not cached on native worker.", "effect_state": "no_change"}
            args.pop("snapshot_base64", None)

        with _STATE_LOCK:
            _ACTIVE_JOBS += 1
        job_dir = RUNS_DIR / f"job-{uuid.uuid4().hex}"
        workdir = job_dir / "work"
        out_path = job_dir / "result.json"
        proc: asyncio.subprocess.Process | None = None
        comm_task: asyncio.Task[tuple[bytes, bytes]] | None = None
        try:
            workdir.mkdir(parents=True, exist_ok=True)
            if snap_sha and snap_path is not None and not snap_path.is_file():
                return {
                    "ok": False,
                    "code": "SNAPSHOT_MISS",
                    "message": "Snapshot handle evicted before execution.",
                    "effect_state": "no_change",
                }
            job_payload = {
                "operation": req.operation,
                "args": args,
                "snapshot_file": str(snap_path) if snap_path else None,
                "snapshot_sha256": snap_sha,
                "output_file": str(out_path),
                "workdir": str(workdir),
                "log_file": str(job_dir / "worker.log"),
            }
            if WARM_POOL_ENABLED:
                try:
                    status, log_tail, returncode = await _warm_pool().run_job(
                        job_payload, timeout_s=req.timeout_s, request=request
                    )
                except Exception as exc:  # noqa: BLE001 - never leak HTTP 500 from warm pool
                    return {
                        "ok": False,
                        "code": "NATIVE_WORKER_FAILED",
                        "message": f"Warm worker pool error: {exc}",
                        "effect_state": "no_change",
                    }
                stderr = log_tail
                if status == "HOST_TIMEOUT":
                    return {
                        "ok": False,
                        "code": "HOST_TIMEOUT",
                        "message": f"Native worker exceeded {req.timeout_s}s timeout.",
                        "effect_state": "no_change",
                    }
                if status == "CLIENT_DISCONNECTED":
                    return {
                        "ok": False,
                        "code": "CLIENT_DISCONNECTED",
                        "message": "Client disconnected; native worker process group terminated.",
                        "effect_state": "no_change",
                    }
            else:
                payload = json.dumps(job_payload).encode("utf-8")
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-B",
                    "-m",
                    "native_worker.vsp_runner",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=_child_env(workdir),
                    start_new_session=True,
                )
                comm_task = asyncio.create_task(proc.communicate(input=payload))
                deadline = time.monotonic() + req.timeout_s
                while True:
                    if comm_task.done():
                        out_b, err_b = comm_task.result()
                        stdout = out_b.decode("utf-8", errors="replace")
                        stderr = err_b.decode("utf-8", errors="replace")
                        returncode = proc.returncode if proc.returncode is not None else -1
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        if proc.returncode is None:
                            _kill_process_group_pid(proc.pid)
                        try:
                            await asyncio.wait_for(comm_task, timeout=5)
                        except TimeoutError:
                            comm_task.cancel()
                            with contextlib.suppress(asyncio.CancelledError, Exception):
                                await comm_task
                        return {
                            "ok": False,
                            "code": "HOST_TIMEOUT",
                            "message": f"Native worker exceeded {req.timeout_s}s timeout.",
                            "effect_state": "no_change",
                        }
                    done, _ = await asyncio.wait({comm_task}, timeout=min(_DISCONNECT_POLL_S, remaining))
                    if done:
                        out_b, err_b = comm_task.result()
                        stdout = out_b.decode("utf-8", errors="replace")
                        stderr = err_b.decode("utf-8", errors="replace")
                        returncode = proc.returncode if proc.returncode is not None else -1
                        break
                    if await request.is_disconnected():
                        if comm_task.done():
                            out_b, err_b = comm_task.result()
                            stdout = out_b.decode("utf-8", errors="replace")
                            stderr = err_b.decode("utf-8", errors="replace")
                            returncode = proc.returncode if proc.returncode is not None else -1
                            break
                        if proc.returncode is None:
                            _kill_process_group_pid(proc.pid)
                        try:
                            await asyncio.wait_for(comm_task, timeout=5)
                        except TimeoutError:
                            comm_task.cancel()
                            with contextlib.suppress(asyncio.CancelledError, Exception):
                                await comm_task
                        return {
                            "ok": False,
                            "code": "CLIENT_DISCONNECTED",
                            "message": "Client disconnected; native worker process group terminated.",
                            "effect_state": "no_change",
                        }
            raw_out = out_path.read_text(encoding="utf-8") if out_path.is_file() else ""
        finally:
            try:
                if proc is not None and proc.returncode is None:
                    _kill_process_group_pid(proc.pid)
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(proc.wait(), timeout=5)
                if comm_task is not None and not comm_task.done():
                    comm_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await comm_task
            finally:
                shutil.rmtree(job_dir, ignore_errors=True)
                with _STATE_LOCK:
                    _ACTIVE_JOBS = max(0, _ACTIVE_JOBS - 1)
    finally:
        pin_guard.release_all()
        sem.release()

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
    if isinstance(result, dict) and result.get("ok") is False:
        log_chunks = [chunk.strip() for chunk in (stderr, stdout) if chunk and chunk.strip()]
        if log_chunks:
            combined_tail = "\n".join(log_chunks)[-1200:]
            diag = result.get("diagnostic")
            if not isinstance(diag, dict):
                diag = {}
                result["diagnostic"] = diag
            diag.setdefault("solver_log_tail", combined_tail)
    if isinstance(result, dict) and isinstance(result.get("snapshot_sha256"), str):
        has_b64_key = "snapshot_base64" in result and result.get("snapshot_base64") is not None
        if has_b64_key:
            raw_b64 = result.get("snapshot_base64")
            if not isinstance(raw_b64, str) or not raw_b64:
                return {
                    "ok": False,
                    "code": "SNAPSHOT_INTEGRITY_MISMATCH",
                    "message": "Native worker returned an empty or non-string snapshot_base64 payload.",
                    "effect_state": "no_change",
                }
            try:
                raw = base64.b64decode(raw_b64, validate=True)
            except (ValueError, TypeError, binascii.Error) as exc:
                return {
                    "ok": False,
                    "code": "SNAPSHOT_INTEGRITY_MISMATCH",
                    "message": f"Native worker output failed snapshot base64 decode: {exc}",
                    "effect_state": "no_change",
                }
            try:
                await asyncio.to_thread(_cache_write, result["snapshot_sha256"], raw)
                result["snapshot_cache_protocol"] = 1
            except ValueError as exc:
                return {
                    "ok": False,
                    "code": "SNAPSHOT_INTEGRITY_MISMATCH",
                    "message": f"Native worker output failed snapshot integrity check: {exc}",
                    "effect_state": "no_change",
                }
            except OSError:
                result.pop("snapshot_cache_protocol", None)
        else:
            cached_path = CACHE_DIR / f"{result['snapshot_sha256']}.vsp3"
            if await asyncio.to_thread(_verify_cached_file, cached_path, result["snapshot_sha256"]):
                result["snapshot_cache_protocol"] = 1
    return result
