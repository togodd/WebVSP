"""Small, dependency-free guards for long evaluation runs.

The browser matrix owns a Chromium, a backend and a frozen source tree per case.
If one of those is interrupted, the next case must not inherit a process or a
/var/tmp tree from it. These helpers keep the harness bounded and fail early on
memory pressure instead of taking the whole WSL VM down.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
import time
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

MIN_AVAILABLE_BYTES = 3 * 1024 ** 3
WATCHDOG_MIN_AVAILABLE_BYTES = int(2.5 * 1024 ** 3)
WATCHDOG_MAX_TREE_RSS_BYTES = int(4.5 * 1024 ** 3)
MAX_TMP_PATH = 60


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


def wait_for_http(process: subprocess.Popen, url: str, *, label: str, timeout: float,
                  validate: Callable | None = None) -> None:
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        if (code := process.poll()) is not None:
            raise RuntimeError(f"{label} exited {code} before becoming ready")
        try:
            with urllib.request.urlopen(url, timeout=min(1, remaining)) as response:
                if (validate is None or validate(response)) and process.poll() is None:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(min(.25, max(0, deadline - time.monotonic())))
    raise RuntimeError(f"{label} did not become ready at {url} within {timeout:g}s")


def terminate_process(process: subprocess.Popen, timeout: float = 15) -> None:
    # The leader can exit before Chromium/Vite. The group still belongs
    # to this evaluation and is the unit of cleanup on POSIX.
    if process.poll() is not None and os.name != "posix":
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
        if os.name != "posix":
            process.kill()
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.wait(timeout=timeout)


def terminate_processes(processes: list[subprocess.Popen], timeout: float = 15) -> None:
    """Stop children in reverse launch order, so drivers die before their server."""
    for process in reversed(list(processes)):
        terminate_process(process, timeout=timeout)


def cleanup_tree(path: Path | str | None, *, keep: bool = False) -> None:
    """Delete a temporary tree unless the caller explicitly asks to preserve it."""
    if path is not None and not keep:
        shutil.rmtree(path, ignore_errors=True)


def normalize_tmp_environment(environ=None) -> None:
    """Keep Chromium's Unix socket path below the platform limit."""
    environ = os.environ if environ is None else environ
    for key in ("TMPDIR", "TMP", "TEMP"):
        if len(str(environ.get(key, ""))) > MAX_TMP_PATH:
            environ[key] = "/tmp" if os.name == "posix" else environ.get(key, "")


def _children(pid: int) -> list[int]:
    try:
        raw = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
        return [int(value) for value in raw]
    except (OSError, ValueError):
        return []


def process_tree_rss(pid: int) -> int:
    total = 0
    pending = [pid]
    seen = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            for line in Path(f"/proc/{current}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) * 1024
                    break
        except (OSError, ValueError, IndexError):
            pass
        pending.extend(_children(current))
    return total


def kill_processes(processes: Iterable[subprocess.Popen], timeout: float = 5) -> None:
    for process in reversed(list(processes)):
        if process.poll() is not None and os.name != "posix":
            continue
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            pass


class MemoryWatchdog:
    """Stop a long evaluation before WSL reaches an unrecoverable OOM."""

    def __init__(
        self,
        processes: Callable[[], Iterable[subprocess.Popen | int]],
        *,
        interval: float = 1.0,
        min_available: int = WATCHDOG_MIN_AVAILABLE_BYTES,
        max_tree_rss: int = WATCHDOG_MAX_TREE_RSS_BYTES,
        memory: Callable[[], int | None] = available_memory_bytes,
        rss: Callable[[int], int] = process_tree_rss,
        on_trigger: Callable[[str], None] | None = None,
    ):
        self.processes = processes
        self.interval = interval
        self.min_available = min_available
        self.max_tree_rss = max_tree_rss
        self.memory = memory
        self.rss = rss
        self.on_trigger = on_trigger
        self.reason: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check(self) -> str | None:
        available = self.memory()
        if available is not None and available < self.min_available:
            return f"MemAvailable {available / 1024 ** 3:.2f} GiB < {self.min_available / 1024 ** 3:.2f} GiB"
        pids = [item.pid if hasattr(item, "pid") else int(item) for item in self.processes()]
        total = sum(self.rss(pid) for pid in pids)
        if total > self.max_tree_rss:
            return f"process tree RSS {total / 1024 ** 3:.2f} GiB > {self.max_tree_rss / 1024 ** 3:.2f} GiB"
        return None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="eval-memory-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=max(1.0, self.interval * 2))

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            reason = self.check()
            if reason:
                self.reason = reason
                if self.on_trigger:
                    self.on_trigger(reason)
                return
