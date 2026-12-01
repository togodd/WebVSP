"""Small, dependency-free guards for long evaluation runs.

The browser matrix owns a Chromium, a backend and a frozen source tree per case.
If one of those is interrupted, the next case must not inherit a process or a
/var/tmp tree from it. These helpers keep the harness bounded and fail early on
memory pressure instead of taking the whole WSL VM down.
"""
from __future__ import annotations

import os
import signal
import shutil
import subprocess
from pathlib import Path

MIN_AVAILABLE_BYTES = 3 * 1024 ** 3


def parse_meminfo(text: str) -> int | None:
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            fields = line.split()
            if len(fields) >= 2:
                try:
                    return int(fields[1]) * 1024
                except ValueError:
                    return None
    return None


def available_memory_bytes() -> int | None:
    try:
        return parse_meminfo(Path("/proc/meminfo").read_text())
    except OSError:
        return None


def require_available_memory(minimum: int = MIN_AVAILABLE_BYTES) -> None:
    value = available_memory_bytes()
    if value is not None and value < minimum:
        raise SystemExit(
            "Evaluation stopped: available memory "
            f"{value / 1024 ** 3:.2f} GiB is below {minimum / 1024 ** 3:.1f} GiB. "
            "Close idle containers/browsers and retry."
        )


def start_process(command: list[str], **kwargs) -> subprocess.Popen:
    """Start a process in its own group so a timeout can reap it and its children."""
    return subprocess.Popen(command, start_new_session=os.name == "posix", **kwargs)


def terminate_process(process: subprocess.Popen, timeout: float = 15) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        process.wait(timeout=timeout)


def terminate_processes(processes: list[subprocess.Popen], timeout: float = 15) -> None:
    """Stop children in reverse launch order, so drivers die before their server."""
    for process in reversed(list(processes)):
        terminate_process(process, timeout=timeout)


def cleanup_tree(path: Path | str | None, *, keep: bool = False) -> None:
    """Delete a temporary tree unless the caller explicitly asks to preserve it."""
    if path is not None and not keep:
        shutil.rmtree(path, ignore_errors=True)
