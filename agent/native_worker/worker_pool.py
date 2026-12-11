"""Pre-warmed OpenVSP worker process pool eliminating cold Python+OpenVSP startup latency.

Each warm worker runs `python -B -m native_worker.vsp_runner --daemon` inside its own
POSIX session (`start_new_session=True`), so timeouts or client disconnects still kill
the entire process group (`os.killpg(pid, SIGKILL)`) including any child `vspaero` solver.
Workers recycle cleanly after `WORKER_MAX_JOBS` jobs, `WORKER_MAX_RSS_BYTES`, any
arbitrary-code `python` job (pre-spawning a fresh warm replacement asynchronously so the
next job still pays zero cold-start latency), or any abnormal exit/timeout/disconnect.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Request

from native_worker.config import (
    MAX_CONCURRENCY,
    RUNS_DIR,
    WORKER_MAX_JOBS,
    WORKER_MAX_RSS_BYTES,
    build_worker_env,
)

_DISCONNECT_POLL_S = 0.25
_READY_TIMEOUT_S = 30.0


def kill_process_group_pid(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def _base_worker_env() -> dict[str, str]:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return build_worker_env(RUNS_DIR)


@dataclass(eq=False)
class _WarmWorker:
    proc: asyncio.subprocess.Process
    jobs_run: int = 0
    last_rss_bytes: int = 0

    @property
    def alive(self) -> bool:
        return self.proc.returncode is None and self.proc.stdin is not None and self.proc.stdout is not None

    async def kill(self) -> None:
        if self.proc.stdin is not None:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
        if self.proc.returncode is None:
            kill_process_group_pid(self.proc.pid)
            with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
                await asyncio.wait_for(self.proc.wait(), timeout=3.0)


class WarmWorkerPool:
    """Bounded async pool of persistent warm OpenVSP child processes."""

    def __init__(self, max_size: int = MAX_CONCURRENCY) -> None:
        self._max_size = max(1, int(max_size))
        self._idle: list[_WarmWorker] = []
        self._active: set[_WarmWorker] = set()
        self._busy = 0
        self._spawning = 0
        self._warm_jobs_served = 0
        self._cold_spawns = 0
        self._recycles = 0
        self._closed = False
        self._lock = asyncio.Lock()
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._replenish_task: asyncio.Task[None] | None = None

    def stats(self) -> dict[str, int]:
        return {
            "warm_workers_idle": len(self._idle),
            "warm_workers_busy": self._busy,
            "warm_jobs_served": self._warm_jobs_served,
            "cold_spawns": self._cold_spawns,
            "recycles": self._recycles,
        }

    async def _spawn_worker(self) -> _WarmWorker:
        # Use a temporary file for startup stderr (never a 64 KiB pipe that could deadlock
        # before the child redirects fd 2 to /dev/null).
        stderr_tmp = tempfile.TemporaryFile(mode="w+b")
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-B",
                "-m",
                "native_worker.vsp_runner",
                "--daemon",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr_tmp,
                env=_base_worker_env(),
                start_new_session=True,
            )
            assert proc.stdout is not None
            try:
                raw = await asyncio.wait_for(proc.stdout.readline(), timeout=_READY_TIMEOUT_S)
                info = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
                if not isinstance(info, dict) or not info.get("ready"):
                    stderr_snippet = ""
                    with contextlib.suppress(OSError):
                        stderr_tmp.seek(0)
                        stderr_snippet = stderr_tmp.read().decode("utf-8", errors="replace").strip()[-2048:]
                    raise RuntimeError(
                        f"Warm worker failed ready handshake: stdout={raw!r}"
                        + (f" stderr={stderr_snippet!r}" if stderr_snippet else "")
                    )
                self._cold_spawns += 1
                return _WarmWorker(proc=proc, jobs_run=0, last_rss_bytes=int(info.get("rss_bytes") or 0))
            except BaseException:
                if proc.stdin is not None:
                    with contextlib.suppress(Exception):
                        proc.stdin.close()
                if proc.returncode is None:
                    kill_process_group_pid(proc.pid)
                    with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
                        await asyncio.wait_for(proc.wait(), timeout=3.0)
                raise
        finally:
            with contextlib.suppress(OSError):
                stderr_tmp.close()

    def _schedule_replenish(self) -> None:
        if self._closed:
            return
        if self._replenish_task is not None and not self._replenish_task.done():
            return
        task = asyncio.create_task(self.prewarm(count=min(2, self._max_size)))
        self._replenish_task = task
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def prewarm(self, count: int | None = None) -> None:
        target = min(self._max_size, count if count is not None else min(2, self._max_size))
        for _ in range(target):
            async with self._lock:
                if self._closed or (len(self._idle) + self._busy + self._spawning) >= target:
                    break
                self._spawning += 1
            worker: _WarmWorker | None = None
            try:
                try:
                    worker = await self._spawn_worker()
                except Exception:  # noqa: BLE001 - best-effort prewarm; execute will retry
                    break
                to_kill: _WarmWorker | None = None
                try:
                    async with self._lock:
                        if not self._closed and (len(self._idle) + self._busy) < target:
                            self._idle.append(worker)
                        else:
                            to_kill = worker
                except BaseException:
                    await worker.kill()
                    raise
                if to_kill is not None:
                    await to_kill.kill()
            finally:
                async with self._lock:
                    self._spawning = max(0, self._spawning - 1)

    async def shutdown(self) -> None:
        async with self._lock:
            self._closed = True
            workers = list(self._idle) + list(self._active)
            self._idle.clear()
            tasks = list(self._bg_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            with contextlib.suppress(Exception):
                await asyncio.gather(*tasks, return_exceptions=True)
        for worker in workers:
            await worker.kill()

    async def _acquire_worker(self, *, force_fresh: bool = False) -> tuple[_WarmWorker, bool]:
        """Acquire an idle warm worker (reused=True) or spawn a fresh one (reused=False)."""
        while True:
            stale: _WarmWorker | None = None
            if not force_fresh:
                async with self._lock:
                    if self._closed:
                        raise RuntimeError("WarmWorkerPool is shut down.")
                    while self._idle:
                        cand = self._idle.pop()
                        if cand.alive:
                            self._busy += 1
                            self._active.add(cand)
                            return cand, True
                        stale = cand
                        break
                if stale is not None:
                    await stale.kill()
                    continue
            else:
                async with self._lock:
                    if self._closed:
                        raise RuntimeError("WarmWorkerPool is shut down.")

            worker = await self._spawn_worker()
            try:
                async with self._lock:
                    if self._closed:
                        raise RuntimeError("WarmWorkerPool is shut down.")
                    self._busy += 1
                    self._active.add(worker)
                    return worker, False
            except BaseException:
                await worker.kill()
                raise

    async def _release_worker(self, worker: _WarmWorker, *, healthy: bool, replenish: bool = False) -> None:
        should_recycle = (
            not healthy
            or not worker.alive
            or worker.jobs_run >= WORKER_MAX_JOBS
            or worker.last_rss_bytes > WORKER_MAX_RSS_BYTES
        )
        should_kill = False
        should_replenish = False
        try:
            async with self._lock:
                self._busy = max(0, self._busy - 1)
                self._active.discard(worker)
                if not self._closed and not should_recycle and len(self._idle) < self._max_size:
                    self._idle.append(worker)
                    return
                if should_recycle:
                    self._recycles += 1
                should_kill = True
                warm_target = min(2, self._max_size)
                should_replenish = (
                    (replenish or healthy)
                    and not self._closed
                    and (len(self._idle) + self._busy) < warm_target
                )
        finally:
            if should_kill:
                await worker.kill()
        if should_replenish:
            self._schedule_replenish()

    async def _await_with_timeout_and_disconnect(
        self,
        task: asyncio.Task[Any],
        *,
        worker: _WarmWorker,
        deadline: float,
        request: Request,
    ) -> tuple[str, Any]:
        """Wait for `task`, enforcing deadline and client disconnect with process-group SIGKILL."""
        while True:
            if task.done():
                return "ok", task.result()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                await worker.kill()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                return "HOST_TIMEOUT", None
            done, _ = await asyncio.wait({task}, timeout=min(_DISCONNECT_POLL_S, remaining))
            if done:
                return "ok", task.result()
            if await request.is_disconnected():
                if task.done():
                    return "ok", task.result()
                await worker.kill()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                return "CLIENT_DISCONNECTED", None

    async def _execute_on_worker(
        self,
        worker: _WarmWorker,
        payload: dict[str, Any],
        *,
        timeout_s: float,
        request: Request,
        was_reused: bool,
    ) -> tuple[str, str, int, bool]:
        """Execute one payload on `worker`. Returns `(status, log_tail, rc, retry_fresh)`."""
        healthy = False
        is_python_op = payload.get("operation") == "python"
        log_path = Path(str(payload.get("log_file") or ""))
        output_path = Path(str(payload.get("output_file") or "")) if payload.get("output_file") else None
        deadline = time.monotonic() + timeout_s
        write_task: asyncio.Task[None] | None = None
        read_task: asyncio.Task[bytes] | None = None
        try:
            assert worker.proc.stdin is not None and worker.proc.stdout is not None
            line = (json.dumps(payload) + "\n").encode("utf-8")

            async def _write_and_drain() -> None:
                assert worker.proc.stdin is not None
                worker.proc.stdin.write(line)
                await worker.proc.stdin.drain()

            write_task = asyncio.create_task(_write_and_drain())
            try:
                w_status, _ = await self._await_with_timeout_and_disconnect(
                    write_task, worker=worker, deadline=deadline, request=request,
                )
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                await worker.kill()
                if was_reused:
                    return "RETRY_FRESH", str(exc), -1, True
                return "NATIVE_WORKER_FAILED", f"Worker stdin write failed: {exc}", -1, False

            if w_status != "ok":
                return w_status, _read_log_tail(log_path), -9, False

            read_task = asyncio.create_task(worker.proc.stdout.readline())
            try:
                r_status, raw_reply = await self._await_with_timeout_and_disconnect(
                    read_task, worker=worker, deadline=deadline, request=request,
                )
            except (ValueError, OSError) as exc:
                await worker.kill()
                return "NATIVE_WORKER_FAILED", f"Worker protocol read failed: {exc}", -1, False

            if r_status != "ok":
                return r_status, _read_log_tail(log_path), -9, False

            if not raw_reply:
                with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
                    await asyncio.wait_for(worker.proc.wait(), timeout=1.0)
                rc = worker.proc.returncode if worker.proc.returncode is not None else -1
                # Only retry fresh if the reused worker died BEFORE producing any job output/logs
                # (stale idle worker), never after a real mid-solve crash/OOM.
                produced_output = (
                    (output_path is not None and output_path.is_file())
                    or (log_path.is_file() and log_path.stat().st_size > 0)
                )
                if was_reused and not produced_output:
                    return "RETRY_FRESH", _read_log_tail(log_path), rc, True
                return "NATIVE_WORKER_FAILED", _read_log_tail(log_path), rc, False
            try:
                reply = json.loads(raw_reply.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                return "NATIVE_WORKER_FAILED", _read_log_tail(log_path), -1, False

            worker.jobs_run += 1
            worker.last_rss_bytes = int(reply.get("rss_bytes") or 0)
            self._warm_jobs_served += 1
            # Recycle after arbitrary `python` scripts so interpreter globals/sys.modules
            # can never bleed across jobs; async replenish keeps the next job warm.
            healthy = bool(reply.get("done")) and not is_python_op
            return "ok", _read_log_tail(log_path), 0, False
        except BaseException:
            for t in (write_task, read_task):
                if t is not None and not t.done():
                    t.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await t
            await worker.kill()
            raise
        finally:
            await self._release_worker(worker, healthy=healthy, replenish=is_python_op)

    async def run_job(
        self,
        payload: dict[str, Any],
        *,
        timeout_s: float,
        request: Request,
    ) -> tuple[str, str, int]:
        """Run one job on a warm worker. Returns `(status_code_or_ok, log_tail, returncode)`.

        status_code_or_ok is one of: `"ok"`, `"HOST_TIMEOUT"`, `"CLIENT_DISCONNECTED"`, `"NATIVE_WORKER_FAILED"`.
        """
        overall_deadline = time.monotonic() + max(1.0, float(timeout_s))
        for attempt in range(2):
            remaining_s = overall_deadline - time.monotonic()
            if remaining_s <= 1.0:
                return "HOST_TIMEOUT", "", -9
            if attempt > 0:
                # Reset per-job artifacts/workdir cleanly before retrying on a fresh worker.
                for key in ("output_file", "log_file"):
                    p_str = payload.get(key)
                    if p_str:
                        with contextlib.suppress(OSError):
                            Path(str(p_str)).unlink(missing_ok=True)
                wd_str = payload.get("workdir")
                if wd_str:
                    wd = Path(str(wd_str)).resolve()
                    runs_root = RUNS_DIR.resolve()
                    if runs_root in wd.parents and wd.is_dir():
                        with contextlib.suppress(OSError):
                            shutil.rmtree(wd)
                            wd.mkdir(parents=True, exist_ok=True)
            try:
                worker, was_reused = await self._acquire_worker(force_fresh=attempt > 0)
            except (RuntimeError, TimeoutError, OSError) as exc:
                return "NATIVE_WORKER_FAILED", f"Warm worker spawn failed: {exc}", -1

            remaining_s = overall_deadline - time.monotonic()
            if remaining_s <= 0.5:
                await self._release_worker(worker, healthy=True, replenish=False)
                return "HOST_TIMEOUT", "", -9
            status, log_tail, rc, retry_fresh = await self._execute_on_worker(
                worker, payload, timeout_s=remaining_s, request=request, was_reused=was_reused,
            )
            if retry_fresh:
                continue
            return status, log_tail, rc
        return "NATIVE_WORKER_FAILED", "Warm worker failed after retry on fresh process.", -1


def _read_log_tail(path: Path, max_chars: int = 2000) -> str:
    if not path or not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        return text[-max_chars:]
    except OSError:
        return ""
