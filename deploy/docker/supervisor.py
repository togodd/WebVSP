"""Container PID-1 supervisor for all-in-one WebVSP (embedded native_worker + FastAPI)."""
from __future__ import annotations

import contextlib
import http.client
import json
import os
import select
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_APP_PORT = 8000
DEFAULT_WORKER_PORT = 8099
DEFAULT_OPENVSP_DIR = Path("/opt/openvsp")
DEFAULT_WORKER_CACHE_DIR = "/tmp/vsp-worker-cache"
DEFAULT_WORKER_RUNS_DIR = "/tmp/vsp-worker-runs"
DEFAULT_WORKER_READY_TIMEOUT_S = 60.0
DEFAULT_SHUTDOWN_GRACE_S = 8.0
DEFAULT_POLL_INTERVAL_S = 0.25
APP_GRACEFUL_SHUTDOWN_S = 5
WORKER_GRACEFUL_SHUTDOWN_S = 4

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
_FALSY_FLAGS = frozenset({"0", "false", "off", "no"})
_WORKER_ENV_EXACT = frozenset({
    "PATH",
    "LANG",
    "LC_ALL",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONUNBUFFERED",
})
_WORKER_ENV_PREFIX = "WEBVSP_NATIVE_"
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass
class ManagedProcess:
    name: str
    proc: subprocess.Popen[bytes]
    exit_code: int | None = None


def parse_listen_port(raw_port: str | None, default: int = DEFAULT_APP_PORT) -> int:
    text = (raw_port or "").strip()
    if not text:
        return default
    try:
        port = int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid PORT value: {raw_port!r}") from exc
    if not 1 <= port <= 65535:
        raise ValueError(f"PORT out of range (1..65535): {port}")
    return port


def parse_ready_timeout(raw_timeout: str | None, default: float = DEFAULT_WORKER_READY_TIMEOUT_S) -> float:
    text = (raw_timeout or "").strip()
    if not text:
        return default
    try:
        val = float(text)
    except ValueError:
        return default
    if not 5.0 <= val <= 300.0:
        return max(5.0, min(300.0, val))
    return val


def parse_embedded_worker_port(
    worker_url: str,
    executor_mode: str,
    openvsp_dir: Path = DEFAULT_OPENVSP_DIR,
    embedded_flag: str = "",
) -> int | None:
    if (embedded_flag or "").strip().lower() in _FALSY_FLAGS:
        return None
    if (executor_mode or "").strip().lower() == "browser":
        return None
    raw_url = (worker_url or "").strip()
    if not raw_url or not Path(openvsp_dir).is_dir():
        return None
    try:
        parsed = urlsplit(raw_url)
    except ValueError:
        return None
    if parsed.scheme.lower() != "http":
        return None
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        return None
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    if parsed.path not in {"", "/"}:
        return None
    if parsed.netloc.endswith(":"):
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None or not 1 <= port <= 65535:
        return None
    return port


def build_native_worker_env(base_env: Mapping[str, str]) -> dict[str, str]:
    env = {
        key: value
        for key, value in base_env.items()
        if key in _WORKER_ENV_EXACT or key.startswith(_WORKER_ENV_PREFIX)
    }
    env["PYTHONPATH"] = "/opt/openvsp:/opt/vspkit:/app"
    env["MPLBACKEND"] = "Agg"
    return env


def build_native_worker_cmd(port: int, python_exe: str = sys.executable) -> list[str]:
    return [
        python_exe,
        "-m",
        "uvicorn",
        "native_worker.server:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--timeout-graceful-shutdown",
        str(WORKER_GRACEFUL_SHUTDOWN_S),
    ]


def build_app_cmd(port: int, python_exe: str = sys.executable) -> list[str]:
    return [
        python_exe,
        "-m",
        "uvicorn",
        "app.api.entry:app",
        "--host",
        "0.0.0.0",
        "--port",
        str(port),
        "--proxy-headers",
        "--forwarded-allow-ips=*",
        "--ws-ping-interval",
        "120",
        "--ws-ping-timeout",
        "900",
        "--ws-max-size",
        "67108864",
        "--timeout-graceful-shutdown",
        str(APP_GRACEFUL_SHUTDOWN_S),
    ]


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    if not os.access(path, os.W_OK | os.X_OK):
        raise PermissionError(f"Directory is not writable: {path}")


def probe_worker_healthz(url: str, timeout_s: float = 2.0) -> bool:
    try:
        with _NO_PROXY_OPENER.open(url, timeout=timeout_s) as resp:
            if resp.status != 200:
                return False
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return False
    return isinstance(payload, dict) and payload.get("ok") is True


def run_healthcheck(
    environ: Mapping[str, str] | None = None,
    *,
    openvsp_dir: Path = DEFAULT_OPENVSP_DIR,
    timeout_s: float = 3.0,
) -> int:
    """Container healthcheck: require WebVSP ok, plus native_worker healthy when embedded or strict native."""
    env = os.environ if environ is None else environ
    try:
        port = parse_listen_port(env.get("PORT"), default=DEFAULT_APP_PORT)
    except ValueError:
        return 1
    url = f"http://127.0.0.1:{port}/api/health"
    try:
        with _NO_PROXY_OPENER.open(url, timeout=timeout_s) as resp:
            if resp.status != 200:
                return 1
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return 1
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return 1

    nw = payload.get("native_worker") or {}
    if not isinstance(nw, dict):
        return 1
    mode = str(nw.get("executor_mode") or "").strip().lower()
    if mode == "native":
        return 0 if nw.get("healthy") is True else 1
    if not nw.get("configured") or mode == "browser":
        return 0
    embedded = parse_embedded_worker_port(
        env.get("WEBVSP_NATIVE_WORKER_URL", ""),
        env.get("WEBVSP_ENGINE_EXECUTOR", ""),
        openvsp_dir=openvsp_dir,
        embedded_flag=env.get("WEBVSP_EMBEDDED_NATIVE_WORKER", ""),
    ) is not None
    # External sidecars in 'auto' mode degrade transparently to browser WASM; only embedded
    # workers owned by this container fail the container healthcheck here.
    if embedded:
        return 0 if nw.get("healthy") is True else 1
    return 0


def _read_proc_ppid_and_start(pid: int) -> tuple[int, int] | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rparen = stat.rfind(")")
    if rparen < 0:
        return None
    fields = stat[rparen + 2 :].split()
    if len(fields) < 20:
        return None
    try:
        return int(fields[1]), int(fields[19])
    except ValueError:
        return None


def _collect_descendants(root_pids: set[int]) -> dict[int, int]:
    """Walk Linux /proc to find live descendant PIDs and their start-time ticks (prevents PID reuse)."""
    if not root_pids:
        return {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return {}
    children_by_ppid: dict[int, list[tuple[int, int]]] = {}
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        info = _read_proc_ppid_and_start(pid)
        if info is None:
            continue
        ppid, start_ticks = info
        children_by_ppid.setdefault(ppid, []).append((pid, start_ticks))

    descendants: dict[int, int] = {}
    stack = list(root_pids)
    seen = set(root_pids)
    while stack:
        current = stack.pop()
        for child_pid, start_ticks in children_by_ppid.get(current, ()):
            if child_pid not in seen:
                seen.add(child_pid)
                descendants[child_pid] = start_ticks
                stack.append(child_pid)
    return descendants


def _refresh_tracked_descendants(tracked: dict[int, int], root_pids: set[int]) -> None:
    live_now = _collect_descendants(root_pids)
    for pid in list(tracked):
        if pid in live_now:
            tracked[pid] = live_now[pid]
            continue
        info = _read_proc_ppid_and_start(pid)
        if info is None or info[1] != tracked[pid]:
            tracked.pop(pid, None)
    tracked.update(live_now)


def _reap_children(managed_by_pid: dict[int, ManagedProcess]) -> list[ManagedProcess]:
    exited: list[ManagedProcess] = []
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            break
        if pid == 0:
            break
        code = os.waitstatus_to_exitcode(status)
        child = managed_by_pid.get(pid)
        if child is not None and child.exit_code is None:
            child.exit_code = code
            child.proc.returncode = code
            exited.append(child)
    return exited


def _send_group_signal(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        pass
    except PermissionError:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, sig)


def _kill_descendants(tracked: Mapping[int, int], sig: int) -> None:
    my_pid = os.getpid()
    my_pgid = os.getpgid(0)
    for pid, expected_start in tracked.items():
        if pid <= 1 or pid == my_pid:
            continue
        info = _read_proc_ppid_and_start(pid)
        if info is None or info[1] != expected_start:
            continue
        try:
            pgid = os.getpgid(pid)
        except OSError:
            pgid = -1
        if pgid > 1 and pgid != my_pgid:
            _send_group_signal(pgid, sig)
        else:
            with contextlib.suppress(OSError):
                os.kill(pid, sig)


def _wait_event(wake_r: int, timeout_s: float) -> None:
    if timeout_s <= 0:
        return
    try:
        readable, _, _ = select.select([wake_r], [], [], timeout_s)
    except InterruptedError:
        return
    if readable:
        while True:
            try:
                chunk = os.read(wake_r, 4096)
                if not chunk:
                    break
            except BlockingIOError:
                break


def _failure_exit_code(exit_code: int) -> int:
    if exit_code > 0:
        return exit_code
    if exit_code < 0:
        return 128 + (-exit_code)
    return 1


def _terminate_managed(
    managed: list[ManagedProcess],
    managed_by_pid: dict[int, ManagedProcess],
    wake_r: int,
    *,
    grace_s: float,
    poll_interval_s: float,
    tracked_descendants: dict[int, int],
) -> None:
    _reap_children(managed_by_pid)
    alive = [child for child in managed if child.exit_code is None]
    _refresh_tracked_descendants(tracked_descendants, {child.proc.pid for child in alive})

    if alive:
        for child in reversed(alive):
            _send_group_signal(child.proc.pid, signal.SIGTERM)

        deadline = time.monotonic() + max(0.0, grace_s)
        while True:
            _reap_children(managed_by_pid)
            alive = [child for child in managed if child.exit_code is None]
            _refresh_tracked_descendants(tracked_descendants, {child.proc.pid for child in alive})
            if not alive:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            _wait_event(wake_r, min(poll_interval_s, remaining))

        for child in reversed(alive):
            _send_group_signal(child.proc.pid, signal.SIGKILL)

    # Also force-kill any detached start_new_session=True grandchildren (e.g., WarmWorkerPool
    # vsp_runner/vspaero or _eng_worker) that survived parent teardown.
    if tracked_descendants:
        _kill_descendants(tracked_descendants, signal.SIGKILL)

    kill_deadline = time.monotonic() + 3.0
    while True:
        _reap_children(managed_by_pid)
        if all(child.exit_code is not None for child in managed):
            return
        remaining = kill_deadline - time.monotonic()
        if remaining <= 0:
            return
        _wait_event(wake_r, min(poll_interval_s, remaining))


def supervise(
    *,
    worker_spec: tuple[Sequence[str], Mapping[str, str], str] | None,
    app_cmd: Sequence[str],
    app_env: Mapping[str, str],
    ready_timeout_s: float = DEFAULT_WORKER_READY_TIMEOUT_S,
    shutdown_grace_s: float = DEFAULT_SHUTDOWN_GRACE_S,
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
) -> int:
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(wake_w, False)

    shutdown_signal: int | None = None

    def _on_shutdown(signum: int, _frame: object) -> None:
        nonlocal shutdown_signal
        if shutdown_signal is None:
            shutdown_signal = signum

    def _on_sigchld(_signum: int, _frame: object) -> None:
        return

    prev_term = signal.signal(signal.SIGTERM, _on_shutdown)
    prev_int = signal.signal(signal.SIGINT, _on_shutdown)
    prev_chld = signal.signal(signal.SIGCHLD, _on_sigchld)
    prev_wakeup = signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)

    managed: list[ManagedProcess] = []
    managed_by_pid: dict[int, ManagedProcess] = {}
    tracked_descendants: dict[int, int] = {}

    try:
        if worker_spec is not None:
            worker_cmd, worker_env, healthz_url = worker_spec
            worker_proc = subprocess.Popen(
                list(worker_cmd),
                env=dict(worker_env),
                start_new_session=True,
            )
            worker_child = ManagedProcess(name="native_worker", proc=worker_proc)
            managed.append(worker_child)
            managed_by_pid[worker_proc.pid] = worker_child

            deadline = time.monotonic() + ready_timeout_s
            ready = False
            while True:
                _reap_children(managed_by_pid)
                _refresh_tracked_descendants(tracked_descendants, {worker_proc.pid})
                if shutdown_signal is not None:
                    return 0
                if worker_child.exit_code is not None:
                    print(
                        f"ERROR: embedded native_worker exited during startup with code {worker_child.exit_code}.",
                        file=sys.stderr,
                        flush=True,
                    )
                    return _failure_exit_code(worker_child.exit_code)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if probe_worker_healthz(healthz_url, timeout_s=min(2.0, remaining)):
                    ready = True
                    break
                if shutdown_signal is not None:
                    return 0
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                _wait_event(wake_r, min(poll_interval_s, remaining))

            if not ready:
                print(
                    f"ERROR: embedded native_worker failed to pass {healthz_url} within {ready_timeout_s:.0f}s.",
                    file=sys.stderr,
                    flush=True,
                )
                return 1
            print(f"Embedded native_worker is healthy ({healthz_url}).", flush=True)

        if shutdown_signal is not None:
            return 0

        print(f"Starting WebVSP ({' '.join(str(part) for part in app_cmd)})...", flush=True)
        app_proc = subprocess.Popen(
            list(app_cmd),
            env=dict(app_env),
            start_new_session=True,
        )
        app_child = ManagedProcess(name="webvsp", proc=app_proc)
        managed.append(app_child)
        managed_by_pid[app_proc.pid] = app_child

        while True:
            exited = _reap_children(managed_by_pid)
            alive_pids = {child.proc.pid for child in managed if child.exit_code is None}
            _refresh_tracked_descendants(tracked_descendants, alive_pids)
            if shutdown_signal is not None:
                return 0
            if exited:
                first = exited[0]
                code = first.exit_code if first.exit_code is not None else 1
                print(
                    f"ERROR: managed process '{first.name}' exited unexpectedly with code {code}.",
                    file=sys.stderr,
                    flush=True,
                )
                return _failure_exit_code(code)
            _wait_event(wake_r, poll_interval_s)
    finally:
        try:
            _terminate_managed(
                managed,
                managed_by_pid,
                wake_r,
                grace_s=shutdown_grace_s,
                poll_interval_s=poll_interval_s,
                tracked_descendants=tracked_descendants,
            )
        finally:
            signal.set_wakeup_fd(prev_wakeup)
            signal.signal(signal.SIGTERM, prev_term)
            signal.signal(signal.SIGINT, prev_int)
            signal.signal(signal.SIGCHLD, prev_chld)
            os.close(wake_r)
            os.close(wake_w)


def main(environ: Mapping[str, str] | None = None, argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    env = dict(os.environ if environ is None else environ)
    if args == ["--healthcheck"]:
        return run_healthcheck(env)

    try:
        app_port = parse_listen_port(env.get("PORT"), default=DEFAULT_APP_PORT)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1

    worker_url = env.get("WEBVSP_NATIVE_WORKER_URL", "")
    executor_mode = env.get("WEBVSP_ENGINE_EXECUTOR", "")
    embedded_flag = env.get("WEBVSP_EMBEDDED_NATIVE_WORKER", "")
    worker_port = parse_embedded_worker_port(
        worker_url,
        executor_mode,
        DEFAULT_OPENVSP_DIR,
        embedded_flag=embedded_flag,
    )

    worker_spec: tuple[list[str], dict[str, str], str] | None = None
    if worker_port is not None:
        if worker_port == app_port:
            print(
                f"ERROR: embedded native_worker port ({worker_port}) conflicts with WebVSP PORT ({app_port}).",
                file=sys.stderr,
                flush=True,
            )
            return 1
        worker_env = build_native_worker_env(env)
        cache_dir = Path(worker_env.get("WEBVSP_NATIVE_CACHE_DIR") or DEFAULT_WORKER_CACHE_DIR)
        runs_dir = Path(worker_env.get("WEBVSP_NATIVE_RUNS_DIR") or DEFAULT_WORKER_RUNS_DIR)
        ensure_private_dir(cache_dir)
        ensure_private_dir(runs_dir)
        worker_spec = (
            build_native_worker_cmd(worker_port),
            worker_env,
            f"http://127.0.0.1:{worker_port}/healthz",
        )
        print(f"Starting embedded native_worker on 127.0.0.1:{worker_port}...", flush=True)
    else:
        print(
            f"Skipping embedded native_worker (url={worker_url or '<unset>'}, mode={executor_mode or 'auto'}).",
            flush=True,
        )

    return supervise(
        worker_spec=worker_spec,
        app_cmd=build_app_cmd(app_port),
        app_env=env,
        ready_timeout_s=parse_ready_timeout(env.get("WEBVSP_NATIVE_READY_TIMEOUT_S")),
    )


if __name__ == "__main__":
    raise SystemExit(main())
