"""Unit and process-lifecycle tests for deploy/docker/supervisor.py."""
from __future__ import annotations

import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SUPERVISOR_PATH = REPO_ROOT / "deploy" / "docker" / "supervisor.py"


def _load_supervisor():
    spec = importlib.util.spec_from_file_location("webvsp_docker_supervisor", SUPERVISOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


supervisor = _load_supervisor()


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_pid_file(path: Path, timeout_s: float = 5.0) -> int:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if path.is_file():
            raw = path.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                return int(raw)
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for PID file {path}")


def _wait_for_pid_exit(pid: int, timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _write_dummy_scripts(tmp_path: Path) -> tuple[Path, Path, Path]:
    worker_script = tmp_path / "dummy_worker.py"
    worker_script.write_text(
        """
import json, os, pathlib, signal, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(sys.argv[1])
pid_file = pathlib.Path(sys.argv[2])
mode = sys.argv[3]
extra = pathlib.Path(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else None

pid_file.write_text(str(os.getpid()), encoding="utf-8")

if mode == "early_exit":
    sys.exit(2)

if mode == "hang_unready":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        time.sleep(0.2)

if mode == "detached_grandchild" and extra is not None:
    gc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import os, pathlib, signal, sys, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8'); "
            "time.sleep(60)",
            str(extra),
        ],
        start_new_session=True,
    )
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path == "/healthz":
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

server = HTTPServer(("127.0.0.1", port), Handler)

def _stop(*_args):
    threading.Thread(target=server.shutdown, daemon=True).start()

if mode != "detached_grandchild":
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

if mode == "crash_after_signal_file" and extra is not None:
    def _watch():
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if extra.is_file():
                os._exit(7)
            time.sleep(0.05)
    threading.Thread(target=_watch, daemon=True).start()

server.serve_forever(poll_interval=0.05)
server.server_close()
""".strip()
        + "\n",
        encoding="utf-8",
    )

    app_script = tmp_path / "dummy_app.py"
    app_script.write_text(
        """
import os, pathlib, signal, sys, time

pid_file = pathlib.Path(sys.argv[1])
mode = sys.argv[2]

pid_file.write_text(str(os.getpid()), encoding="utf-8")
if mode == "ignore_sigterm":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
else:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
signal.signal(signal.SIGINT, lambda *_: sys.exit(0))

if mode == "exit_3":
    time.sleep(0.15)
    sys.exit(3)

if mode == "exit_0":
    time.sleep(0.15)
    sys.exit(0)

while True:
    time.sleep(0.2)
""".strip()
        + "\n",
        encoding="utf-8",
    )

    runner_script = tmp_path / "run_supervisor.py"
    runner_script.write_text(
        f"""
import importlib.util, json, subprocess, sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("sup", {str(SUPERVISOR_PATH)!r})
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if cfg.get("spawn_unmanaged_child"):
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.1)"])
worker_spec = tuple(cfg["worker_spec"]) if cfg.get("worker_spec") else None
rc = mod.supervise(
    worker_spec=worker_spec,
    app_cmd=cfg["app_cmd"],
    app_env=cfg["app_env"],
    ready_timeout_s=cfg.get("ready_timeout_s", 5.0),
    shutdown_grace_s=cfg.get("shutdown_grace_s", 3.0),
    poll_interval_s=0.05,
)
raise SystemExit(rc)
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return worker_script, app_script, runner_script


def test_parse_embedded_worker_port(tmp_path: Path) -> None:
    openvsp_dir = tmp_path / "openvsp"
    openvsp_dir.mkdir()
    missing_dir = tmp_path / "missing"
    regular_file = tmp_path / "not_a_dir"
    regular_file.write_text("x", encoding="utf-8")

    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "auto", openvsp_dir) == 8099
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "", openvsp_dir) == 8099
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "native", openvsp_dir) == 8099
    assert supervisor.parse_embedded_worker_port("http://localhost:8199", "auto", openvsp_dir) == 8199
    assert supervisor.parse_embedded_worker_port("http://LOCALHOST:8199/", "auto", openvsp_dir) == 8199

    # Explicit embedded opt-out disables embedded worker even for loopback URLs.
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "auto", openvsp_dir, embedded_flag="0") is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "auto", openvsp_dir, embedded_flag="false") is None

    # External host, empty URL, portless loopback, browser mode, or missing OpenVSP disables embedded worker.
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://localhost/", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://vsp-worker:8099", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://10.0.0.12:8099", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("   ", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "browser", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "BROWSER", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "auto", missing_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099", "auto", regular_file) is None

    # Non-HTTP schemes, malformed/bracketed URLs, invalid ports, or extra components are rejected cleanly.
    assert supervisor.parse_embedded_worker_port("https://127.0.0.1:8099", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://[::1", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099]", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:0", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:65536", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:abc", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://127.0.0.1:8099/extra", "auto", openvsp_dir) is None
    assert supervisor.parse_embedded_worker_port("http://user@127.0.0.1:8099", "auto", openvsp_dir) is None


def test_parse_listen_port_and_commands_and_exit_codes() -> None:
    assert supervisor.parse_listen_port(None) == 8000
    assert supervisor.parse_listen_port("  ") == 8000
    assert supervisor.parse_listen_port(" 8090 ") == 8090
    with pytest.raises(ValueError):
        supervisor.parse_listen_port("abc")
    with pytest.raises(ValueError):
        supervisor.parse_listen_port("0")
    with pytest.raises(ValueError):
        supervisor.parse_listen_port("65536")

    assert "--timeout-graceful-shutdown" in supervisor.build_app_cmd(8000)
    assert "--timeout-graceful-shutdown" in supervisor.build_native_worker_cmd(8099)
    assert supervisor.DEFAULT_SHUTDOWN_GRACE_S < 10.0

    assert supervisor._failure_exit_code(7) == 7
    assert supervisor._failure_exit_code(-9) == 137
    assert supervisor._failure_exit_code(0) == 1


def test_main_rejects_port_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    openvsp_dir = tmp_path / "openvsp"
    openvsp_dir.mkdir()
    monkeypatch.setattr(supervisor, "DEFAULT_OPENVSP_DIR", openvsp_dir)
    rc = supervisor.main(
        environ={
            "PORT": "8099",
            "WEBVSP_NATIVE_WORKER_URL": "http://127.0.0.1:8099",
        },
        argv=[],
    )
    assert rc == 1


def test_ensure_private_dir_tolerates_chmod_eperm_when_writable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "fsgroup_mount"
    target.mkdir()

    def _fail_chmod(_path: Path, _mode: int) -> None:
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(os, "chmod", _fail_chmod)
    supervisor.ensure_private_dir(target)

    monkeypatch.setattr(os, "access", lambda _p, _m: False)
    with pytest.raises(PermissionError):
        supervisor.ensure_private_dir(target)


def test_build_native_worker_env_whitelists_and_strips_secrets() -> None:
    base = {
        "PATH": "/app/.venv/bin:/usr/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "PYTHONPATH": "/some/untrusted/path",
        "MPLBACKEND": "TkAgg",
        "WEBVSP_NATIVE_NCPU": "8",
        "WEBVSP_NATIVE_MAX_CONCURRENCY": "2",
        "WEBVSP_NATIVE_CACHE_DIR": "/tmp/vsp-worker-cache",
        "WEBVSP_NATIVE_RUNS_DIR": "/tmp/vsp-worker-runs",
        "WEBVSP_NATIVE_CACHE_MAX_BYTES": "1073741824",
        "WEBVSP_AGENT_LLM_API_KEY": "sk-secret-agent-key",
        "WEBVSP_AGENT_HOME": "/data",
        "OPENAI_API_KEY": "sk-secret-openai-key",
        "OPENAI_BASE_URL": "https://llm.corp.internal/v1",
        "HTTP_PROXY": "http://proxy.corp:8080",
        "HTTPS_PROXY": "http://proxy.corp:8080",
        "ALL_PROXY": "socks5://proxy.corp:1080",
        "http_proxy": "http://proxy.corp:8080",
        "https_proxy": "http://proxy.corp:8080",
        "all_proxy": "socks5://proxy.corp:1080",
        "NO_PROXY": "localhost,127.0.0.1",
        "UNRELATED_SECRET": "do-not-leak",
    }
    env = supervisor.build_native_worker_env(base)

    assert env == {
        "PATH": "/app/.venv/bin:/usr/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "WEBVSP_NATIVE_NCPU": "8",
        "WEBVSP_NATIVE_MAX_CONCURRENCY": "2",
        "WEBVSP_NATIVE_CACHE_DIR": "/tmp/vsp-worker-cache",
        "WEBVSP_NATIVE_RUNS_DIR": "/tmp/vsp-worker-runs",
        "WEBVSP_NATIVE_CACHE_MAX_BYTES": "1073741824",
        "PYTHONPATH": "/opt/openvsp:/opt/vspkit:/app",
        "MPLBACKEND": "Agg",
    }


def test_probe_worker_healthz_ignores_env_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    payload_ref = {"status": 200, "body": b'{"ok": true}'}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            self.send_response(payload_ref["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload_ref["body"])))
            self.end_headers()
            self.wfile.write(payload_ref["body"])

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
        url = f"http://127.0.0.1:{port}/healthz"
        assert supervisor.probe_worker_healthz(url, timeout_s=2.0) is True

        payload_ref["body"] = b'{"ok": false}'
        assert supervisor.probe_worker_healthz(url, timeout_s=2.0) is False

        payload_ref["status"] = 503
        payload_ref["body"] = b'{"ok": true}'
        assert supervisor.probe_worker_healthz(url, timeout_s=2.0) is False
    finally:
        server.shutdown()
        server.server_close()


def test_run_healthcheck_modes_and_external_auto_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openvsp_dir = tmp_path / "openvsp"
    openvsp_dir.mkdir()
    state = {"status": 200, "payload": {"status": "ok", "native_worker": {"configured": False, "healthy": False}}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            body = json.dumps(state["payload"]).encode("utf-8")
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")

        # Embedded loopback worker healthy -> pass (also trims PORT whitespace).
        state["payload"] = {
            "status": "ok",
            "native_worker": {"configured": True, "healthy": True, "executor_mode": "auto"},
        }
        assert supervisor.run_healthcheck(
            {"PORT": f" {port} ", "WEBVSP_NATIVE_WORKER_URL": "http://127.0.0.1:8099"},
            openvsp_dir=openvsp_dir,
        ) == 0

        # Embedded loopback worker unhealthy -> fail.
        state["payload"] = {
            "status": "ok",
            "native_worker": {"configured": True, "healthy": False, "executor_mode": "auto"},
        }
        assert supervisor.run_healthcheck(
            {"PORT": str(port), "WEBVSP_NATIVE_WORKER_URL": "http://127.0.0.1:8099"},
            openvsp_dir=openvsp_dir,
        ) == 1

        # External sidecar in 'auto' mode unhealthy -> pass (graceful browser WASM fallback).
        assert supervisor.run_healthcheck(
            {"PORT": str(port), "WEBVSP_NATIVE_WORKER_URL": "http://vsp-worker:8099"},
            openvsp_dir=openvsp_dir,
        ) == 0

        # External sidecar in strict 'native' mode unhealthy -> fail.
        state["payload"] = {
            "status": "ok",
            "native_worker": {"configured": True, "healthy": False, "executor_mode": "native"},
        }
        assert supervisor.run_healthcheck(
            {
                "PORT": str(port),
                "WEBVSP_NATIVE_WORKER_URL": "http://vsp-worker:8099",
                "WEBVSP_ENGINE_EXECUTOR": "native",
            },
            openvsp_dir=openvsp_dir,
        ) == 1

        # Strict 'native' mode with empty URL (configured=False) -> fail.
        state["payload"] = {
            "status": "ok",
            "native_worker": {"configured": False, "healthy": False, "executor_mode": "native"},
        }
        assert supervisor.run_healthcheck(
            {
                "PORT": str(port),
                "WEBVSP_NATIVE_WORKER_URL": "",
                "WEBVSP_ENGINE_EXECUTOR": "native",
            },
            openvsp_dir=openvsp_dir,
        ) == 1

        # Browser mode with configured URL -> pass.
        state["payload"] = {
            "status": "ok",
            "native_worker": {"configured": True, "healthy": False, "executor_mode": "browser"},
        }
        assert supervisor.run_healthcheck(
            {
                "PORT": str(port),
                "WEBVSP_NATIVE_WORKER_URL": "http://127.0.0.1:8099",
                "WEBVSP_ENGINE_EXECUTOR": "browser",
            },
            openvsp_dir=openvsp_dir,
        ) == 0
    finally:
        server.shutdown()
        server.server_close()


def test_supervisor_clean_sigterm_stops_both_children_and_reaps_unmanaged_zombie(tmp_path: Path) -> None:
    worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    port = _free_loopback_port()
    worker_pid_file = tmp_path / "worker.pid"
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "spawn_unmanaged_child": True,
            "worker_spec": [
                [sys.executable, str(worker_script), str(port), str(worker_pid_file), "serve"],
                {"PATH": os.environ.get("PATH", "")},
                f"http://127.0.0.1:{port}/healthz",
            ],
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "serve"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
        }),
        encoding="utf-8",
    )

    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    worker_pid: int | None = None
    app_pid: int | None = None
    try:
        worker_pid = _wait_for_pid_file(worker_pid_file)
        app_pid = _wait_for_pid_file(app_pid_file)
        # Allow unmanaged short-lived child to exit and be reaped without disturbing managed services.
        time.sleep(0.3)
        assert sup_proc.poll() is None
        assert _pid_alive(worker_pid)
        assert _pid_alive(app_pid)

        sup_proc.send_signal(signal.SIGTERM)
        rc = sup_proc.wait(timeout=5.0)
        assert rc == 0
        assert not _pid_alive(worker_pid)
        assert not _pid_alive(app_pid)
    finally:
        if sup_proc.poll() is None:
            sup_proc.kill()
            sup_proc.wait(timeout=3.0)
        for pid in (worker_pid, app_pid):
            if pid is not None and _pid_alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except OSError:
                    pass


def test_supervisor_worker_disabled_and_sigkill_escalation(tmp_path: Path) -> None:
    _worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "worker_spec": None,
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "ignore_sigterm"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
            "shutdown_grace_s": 0.3,
        }),
        encoding="utf-8",
    )

    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    app_pid: int | None = None
    try:
        app_pid = _wait_for_pid_file(app_pid_file)
        assert _pid_alive(app_pid)
        sup_proc.send_signal(signal.SIGTERM)
        rc = sup_proc.wait(timeout=5.0)
        assert rc == 0
        assert not _pid_alive(app_pid)
    finally:
        if sup_proc.poll() is None:
            sup_proc.kill()
            sup_proc.wait(timeout=3.0)
        if app_pid is not None and _pid_alive(app_pid):
            try:
                os.killpg(app_pid, signal.SIGKILL)
            except OSError:
                pass


def test_supervisor_kills_detached_start_new_session_grandchildren(tmp_path: Path) -> None:
    worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    port = _free_loopback_port()
    worker_pid_file = tmp_path / "worker.pid"
    grandchild_pid_file = tmp_path / "grandchild.pid"
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "worker_spec": [
                [
                    sys.executable,
                    str(worker_script),
                    str(port),
                    str(worker_pid_file),
                    "detached_grandchild",
                    str(grandchild_pid_file),
                ],
                {"PATH": os.environ.get("PATH", "")},
                f"http://127.0.0.1:{port}/healthz",
            ],
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "serve"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
            "shutdown_grace_s": 0.3,
        }),
        encoding="utf-8",
    )

    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    worker_pid: int | None = None
    gc_pid: int | None = None
    app_pid: int | None = None
    try:
        worker_pid = _wait_for_pid_file(worker_pid_file)
        gc_pid = _wait_for_pid_file(grandchild_pid_file)
        app_pid = _wait_for_pid_file(app_pid_file)
        assert _pid_alive(gc_pid)
        # Allow supervisor poll to observe the detached grandchild.
        time.sleep(0.15)

        sup_proc.send_signal(signal.SIGTERM)
        rc = sup_proc.wait(timeout=5.0)
        assert rc == 0
        assert not _pid_alive(worker_pid)
        assert not _pid_alive(app_pid)
        assert _wait_for_pid_exit(gc_pid, timeout_s=3.0)
    finally:
        if sup_proc.poll() is None:
            sup_proc.kill()
            sup_proc.wait(timeout=3.0)
        for pid in (worker_pid, gc_pid, app_pid):
            if pid is not None and _pid_alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except OSError:
                    pass


def test_supervisor_sigterm_during_worker_startup_exits_cleanly(tmp_path: Path) -> None:
    worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    port = _free_loopback_port()
    worker_pid_file = tmp_path / "worker.pid"
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "worker_spec": [
                [sys.executable, str(worker_script), str(port), str(worker_pid_file), "hang_unready"],
                {"PATH": os.environ.get("PATH", "")},
                f"http://127.0.0.1:{port}/healthz",
            ],
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "serve"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
            "ready_timeout_s": 10.0,
        }),
        encoding="utf-8",
    )

    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    worker_pid: int | None = None
    try:
        worker_pid = _wait_for_pid_file(worker_pid_file)
        sup_proc.send_signal(signal.SIGTERM)
        rc = sup_proc.wait(timeout=5.0)
        assert rc == 0
        assert not _pid_alive(worker_pid)
        assert not app_pid_file.exists()
    finally:
        if sup_proc.poll() is None:
            sup_proc.kill()
            sup_proc.wait(timeout=3.0)
        if worker_pid is not None and _pid_alive(worker_pid):
            try:
                os.killpg(worker_pid, signal.SIGKILL)
            except OSError:
                pass


def test_supervisor_unexpected_worker_exit_terminates_app_and_exits_nonzero(tmp_path: Path) -> None:
    worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    port = _free_loopback_port()
    worker_pid_file = tmp_path / "worker.pid"
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "worker_spec": [
                [
                    sys.executable,
                    str(worker_script),
                    str(port),
                    str(worker_pid_file),
                    "crash_after_signal_file",
                    str(app_pid_file),
                ],
                {"PATH": os.environ.get("PATH", "")},
                f"http://127.0.0.1:{port}/healthz",
            ],
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "serve"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
        }),
        encoding="utf-8",
    )

    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    worker_pid: int | None = None
    app_pid: int | None = None
    try:
        worker_pid = _wait_for_pid_file(worker_pid_file)
        app_pid = _wait_for_pid_file(app_pid_file)

        rc = sup_proc.wait(timeout=5.0)
        assert rc == 7
        assert not _pid_alive(worker_pid)
        assert not _pid_alive(app_pid)
    finally:
        if sup_proc.poll() is None:
            sup_proc.kill()
            sup_proc.wait(timeout=3.0)
        for pid in (worker_pid, app_pid):
            if pid is not None and _pid_alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except OSError:
                    pass


def test_supervisor_unexpected_app_exit_terminates_worker_and_exits_nonzero(tmp_path: Path) -> None:
    worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    port = _free_loopback_port()
    worker_pid_file = tmp_path / "worker.pid"
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "worker_spec": [
                [sys.executable, str(worker_script), str(port), str(worker_pid_file), "serve"],
                {"PATH": os.environ.get("PATH", "")},
                f"http://127.0.0.1:{port}/healthz",
            ],
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "exit_3"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
        }),
        encoding="utf-8",
    )

    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    worker_pid: int | None = None
    app_pid: int | None = None
    try:
        worker_pid = _wait_for_pid_file(worker_pid_file)
        app_pid = _wait_for_pid_file(app_pid_file)

        rc = sup_proc.wait(timeout=5.0)
        assert rc == 3
        assert not _pid_alive(worker_pid)
        assert not _pid_alive(app_pid)
    finally:
        if sup_proc.poll() is None:
            sup_proc.kill()
            sup_proc.wait(timeout=3.0)
        for pid in (worker_pid, app_pid):
            if pid is not None and _pid_alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except OSError:
                    pass


def test_supervisor_aborts_immediately_on_early_worker_exit(tmp_path: Path) -> None:
    worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    port = _free_loopback_port()
    worker_pid_file = tmp_path / "worker.pid"
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "worker_spec": [
                [sys.executable, str(worker_script), str(port), str(worker_pid_file), "early_exit"],
                {"PATH": os.environ.get("PATH", "")},
                f"http://127.0.0.1:{port}/healthz",
            ],
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "serve"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
            "ready_timeout_s": 10.0,
        }),
        encoding="utf-8",
    )

    t0 = time.monotonic()
    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    rc = sup_proc.wait(timeout=5.0)
    elapsed = time.monotonic() - t0
    assert rc == 2
    assert elapsed < 3.0
    assert not app_pid_file.exists()


def test_supervisor_readiness_timeout_terminates_worker_and_exits_nonzero(tmp_path: Path) -> None:
    worker_script, app_script, runner_script = _write_dummy_scripts(tmp_path)
    port = _free_loopback_port()
    worker_pid_file = tmp_path / "worker.pid"
    app_pid_file = tmp_path / "app.pid"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps({
            "worker_spec": [
                [sys.executable, str(worker_script), str(port), str(worker_pid_file), "hang_unready"],
                {"PATH": os.environ.get("PATH", "")},
                f"http://127.0.0.1:{port}/healthz",
            ],
            "app_cmd": [sys.executable, str(app_script), str(app_pid_file), "serve"],
            "app_env": {"PATH": os.environ.get("PATH", "")},
            "ready_timeout_s": 1.5,
        }),
        encoding="utf-8",
    )

    sup_proc = subprocess.Popen([sys.executable, str(runner_script), str(cfg_path)])
    worker_pid: int | None = None
    try:
        worker_pid = _wait_for_pid_file(worker_pid_file)
        rc = sup_proc.wait(timeout=5.0)
        assert rc == 1
        assert not _pid_alive(worker_pid)
        assert not app_pid_file.exists()
    finally:
        if sup_proc.poll() is None:
            sup_proc.kill()
            sup_proc.wait(timeout=3.0)
        if worker_pid is not None and _pid_alive(worker_pid):
            try:
                os.killpg(worker_pid, signal.SIGKILL)
            except OSError:
                pass
