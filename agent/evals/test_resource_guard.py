import json
from types import SimpleNamespace

import pytest
import resource_guard as guard
from resource_guard import MIN_AVAILABLE_BYTES, parse_meminfo, parse_swap
from run_platform_evals import frontend_preview_command, platform_command


def test_meminfo_parser_reads_available_kibibytes():
    text = "MemTotal:       16384000 kB\nMemAvailable:    4194304 kB\n"
    assert parse_meminfo(text) == 4 * 1024 ** 3


def test_meminfo_parser_rejects_missing_or_malformed_lines():
    assert parse_meminfo("MemTotal: 100 kB\n") is None
    assert parse_meminfo("MemAvailable: nope kB\n") is None


def test_memory_guard_requires_more_than_four_gib(monkeypatch):
    assert MIN_AVAILABLE_BYTES == 4 * 1024 ** 3 + 1
    monkeypatch.setattr(guard, "available_memory_bytes", lambda: MIN_AVAILABLE_BYTES)
    guard.require_available_memory()
    monkeypatch.setattr(guard, "available_memory_bytes", lambda: 4 * 1024 ** 3)
    with pytest.raises(SystemExit):
        guard.require_available_memory()


def test_cleanup_tree_preserves_only_when_requested(tmp_path):
    kept = tmp_path / "kept"
    removed = tmp_path / "removed"
    kept.mkdir()
    removed.mkdir()
    (kept / "agent.db").write_text("keep")
    (removed / "agent.db").write_text("remove")
    guard.cleanup_tree(kept, keep=True)
    guard.cleanup_tree(removed)
    assert (kept / "agent.db").read_text() == "keep"
    assert not removed.exists()


def test_processes_terminate_in_reverse_launch_order(monkeypatch):
    seen = []
    monkeypatch.setattr(guard, "terminate_process", lambda process, timeout=15: seen.append(process))
    guard.terminate_processes(["server", "browser"], timeout=3)
    assert seen == ["browser", "server"]


@pytest.mark.skipif(guard.os.name != "posix", reason="POSIX process groups")
def test_termination_still_cleans_children_if_the_group_leader_already_exited(monkeypatch):
    seen = []
    monkeypatch.setattr(guard.os, "killpg", lambda group, signal: seen.append((group, signal)))
    process = SimpleNamespace(pid=123, poll=lambda: 1, wait=lambda **_: 1)
    guard.terminate_process(process)
    assert seen == [(123, guard.signal.SIGTERM), (123, guard.signal.SIGKILL)]


def test_outer_benchmark_only_keeps_frozen_trees_on_request(tmp_path):
    command = platform_command("E1", tmp_path / "out", "480000", tmp_path / "source")
    assert "--keep-frozen" not in command
    assert "--keep-frozen" in platform_command("E1", tmp_path / "out", "480000", tmp_path / "source", keep_frozen=True)
    assert command[command.index("--cases") + 1] == "E1"


def test_readiness_detects_child_exit_without_opening_http(monkeypatch):
    monkeypatch.setattr(guard.urllib.request, "urlopen", lambda *_a, **_kw: pytest.fail("Child already exited"))
    with pytest.raises(RuntimeError, match="backend exited 7"):
        guard.wait_for_http(SimpleNamespace(poll=lambda: 7), "http://localhost", label="backend", timeout=1)


def test_readiness_is_bounded_and_rejects_other_service(monkeypatch):
    from contextlib import nullcontext
    ticks = iter([0, .01, .02, .03])
    monkeypatch.setattr(guard.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(guard.time, "sleep", lambda _: None)
    monkeypatch.setattr(guard.urllib.request, "urlopen", lambda *_a, **_kw: nullcontext({"home": "other"}))
    with pytest.raises(RuntimeError, match="backend did not become ready"):
        guard.wait_for_http(SimpleNamespace(poll=lambda: None), "http://localhost", label="backend",
                            timeout=.025, validate=lambda response: response["home"] == "expected")


def test_outer_benchmark_uses_strict_dist_preview():
    command = frontend_preview_command(5194)
    assert command[:3] == ["npm", "run", "preview"]
    assert "5194" in command and "--strictPort" in command


def test_memory_watchdog_triggers_on_low_memory_and_large_process_tree():
    low = guard.MemoryWatchdog(
        list,
        memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES - 1,
        rss=lambda _pid: 0,
        swap=lambda: None,
    )
    assert "MemAvailable" in low.check()
    large = guard.MemoryWatchdog(
        lambda: [123],
        memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES * 2,
        rss=lambda _pid: guard.WATCHDOG_MAX_TREE_RSS_BYTES + 1,
        swap=lambda: None,
    )
    assert "process tree RSS" in large.check()
    healthy = guard.MemoryWatchdog(
        lambda: [123],
        memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES * 2,
        rss=lambda _pid: guard.WATCHDOG_MAX_TREE_RSS_BYTES - 1,
        swap=lambda: None,
    )
    assert healthy.check() is None
    assert healthy.peak_tree_bytes == guard.WATCHDOG_MAX_TREE_RSS_BYTES - 1
    assert healthy.min_available_observed == guard.WATCHDOG_MIN_AVAILABLE_BYTES * 2


def test_overlong_tmp_paths_are_normalized():
    env = {"TMPDIR": "/very/long/" + "x" * 80, "TMP": "/short", "TEMP": "/another/" + "y" * 80}
    guard.normalize_tmp_environment(env)
    if guard.os.name == "posix":
        assert env["TMPDIR"] == "/tmp"
        assert env["TEMP"] == "/tmp"
    assert env["TMP"] == "/short"


def test_backend_readiness_failure_never_launches_browser_or_keeps_case_home(tmp_path, monkeypatch):
    import sys
    import run_platform_case as case

    frozen = tmp_path / "frozen"
    frozen.mkdir()
    output = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["run_platform_case", "--output", str(output), "--cases", "E1"])
    monkeypatch.setattr(case.tempfile, "mkdtemp", lambda **_: str(frozen))
    monkeypatch.setattr(case, "load_env_file", lambda: None)
    monkeypatch.setattr(case, "require_available_memory", lambda: None)
    monkeypatch.setattr(case.signal, "signal", lambda *_: None)
    monkeypatch.setattr(case.logging, "disable", lambda *_: None)
    for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('HTTPS_PROXY', 'http://provider-proxy:10808')
    monkeypatch.setenv('NO_PROXY', 'existing.internal')
    monkeypatch.setenv('no_proxy', 'existing.internal')
    commands, stopped, environments = [], [], []
    process = SimpleNamespace(pid=123, poll=lambda: 1)

    def start(command, **kwargs):
        commands.append(command)
        environments.append(kwargs['env'])
        return process

    def readiness(*_args, **_kwargs):
        raise RuntimeError("backend did not become ready")

    monkeypatch.setattr(case, "start_process", start)
    monkeypatch.setattr(case, "wait_for_http", readiness)
    monkeypatch.setattr(case, "terminate_processes", lambda active, **_: stopped.extend(active))
    assert case.main() == 1
    assert len(commands) == 1 and "uvicorn" in commands[0]
    assert environments[0]['HTTPS_PROXY'] == 'http://provider-proxy:10808'
    for key in ('NO_PROXY', 'no_proxy'):
        assert {'existing.internal', 'localhost', '127.0.0.1', '::1'} <= set(environments[0][key].split(','))
    assert stopped == [process]
    report, = json.loads((output / "summary.json").read_text())
    assert not report['passed']
    assert "backend did not become ready" in report['checks'][0]['detail']
    assert not json.loads((output / "oom_guard.json").read_text())['triggered']
    assert not frozen.exists()

def test_swap_parser_and_watchdog_growth_guard():
    assert parse_swap("SwapTotal: 4194304 kB\nSwapFree: 3145728 kB\n") == (3 * 1024 ** 3, 1 * 1024 ** 3)
    assert parse_swap("SwapTotal: 0 kB\nSwapFree: 0 kB\n") is None
    start = (3 * 1024 ** 3, 1 * 1024 ** 3)
    grown = (1 * 1024 ** 3, 3 * 1024 ** 3)
    watchdog = guard.MemoryWatchdog(
        lambda: [123],
        memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES * 2,
        rss=lambda _pid: 0,
        swap=iter([start, grown]).__next__,
    )
    assert "swap use grew" in watchdog.check()
    low = guard.MemoryWatchdog(lambda: [123], memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES * 2,
                               rss=lambda _pid: 0, swap=lambda: (1, 0))
    assert "SwapFree" in low.check()



def test_driver_failure_keeps_available_evidence_and_kills_before_cleanup(tmp_path, monkeypatch):
    import subprocess
    import sys
    import run_platform_case as case

    frozen = tmp_path / "frozen"
    frozen.mkdir()
    output = tmp_path / "out"
    steps = []
    server = SimpleNamespace(pid=123, poll=lambda: None)
    driver = SimpleNamespace(pid=124, poll=lambda: 7)
    def wait(**kwargs):
        (output / "E1.json").write_text(json.dumps({"status": "waiting_question"}))
        return 7
    driver.wait = wait
    processes = iter([server, driver])
    monkeypatch.setattr(sys, "argv", ["run_platform_case", "--output", str(output), "--cases", "E1,E2"])
    monkeypatch.setattr(case.tempfile, "mkdtemp", lambda **_: str(frozen))
    monkeypatch.setattr(case, "load_env_file", lambda: None)
    monkeypatch.setattr(case, "require_available_memory", lambda: None)
    monkeypatch.setattr(case.logging, "disable", lambda *_: None)
    monkeypatch.setattr(case, "start_process", lambda *_a, **_kw: next(processes))
    monkeypatch.setattr(case, "wait_for_http", lambda *_a, **_kw: None)
    monkeypatch.setattr(case, "MemoryWatchdog", lambda *_a, **_kw: SimpleNamespace(
        start=lambda: None, stop=lambda: steps.append("watchdog"), reason=None,
        min_available_observed=5 * 1024 ** 3, peak_tree_bytes=100, peak_swap_growth_bytes=0))
    def terminate(active, timeout):
        assert active == [server, driver] and timeout == 40 and frozen.exists()
        steps.append("terminate")
        raise subprocess.TimeoutExpired("uvicorn", timeout)
    def kill(active):
        assert active == [server, driver] and frozen.exists()
        steps.append("kill")
        server.poll = lambda: 0
    def cleanup(path, keep):
        assert (output / "summary.json").is_file() and (output / "oom_guard.json").is_file()
        assert server.poll() == 0 and driver.poll() == 7
        steps.append("cleanup")
        guard.cleanup_tree(path, keep=keep)
    monkeypatch.setattr(case, "terminate_processes", terminate)
    monkeypatch.setattr(case, "kill_processes", kill)
    monkeypatch.setattr(case, "cleanup_tree", cleanup)
    assert case.main() == 1
    first, second = json.loads((output / "summary.json").read_text())
    assert first['checks'][0]['check'] == 'terminal_status'
    assert second['checks'][0]['detail'] == 'Browser driver exited 7'
    assert steps == ["watchdog", "terminate", "kill", "cleanup"]
    assert not frozen.exists()



@pytest.mark.skipif(guard.sys.platform != "linux", reason="Linux parent-death signal")
def test_native_child_guard_keeps_exit_status_and_process_group():
    import subprocess
    import sys

    child = guard.start_process([sys.executable, "-c",
        "import os, sys; print(os.getpid(), os.getpgrp()); sys.exit(3)"],
        stdout=subprocess.PIPE, text=True)
    output, _ = child.communicate(timeout=5)
    assert child.returncode == 3
    assert output.strip() == f"{child.pid} {child.pid}"
