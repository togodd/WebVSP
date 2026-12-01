import pytest
import resource_guard as guard
from resource_guard import MIN_AVAILABLE_BYTES, parse_meminfo
from run_v2_benchmark import frontend_preview_command, optimization_command


def test_meminfo_parser_reads_available_kibibytes():
    text = "MemTotal:       16384000 kB\nMemAvailable:    4194304 kB\n"
    assert parse_meminfo(text) == 4 * 1024 ** 3


def test_meminfo_parser_rejects_missing_or_malformed_lines():
    assert parse_meminfo("MemTotal: 100 kB\n") is None
    assert parse_meminfo("MemAvailable: nope kB\n") is None


def test_memory_guard_has_a_three_gib_threshold_and_fails_early(monkeypatch):
    assert MIN_AVAILABLE_BYTES == 3 * 1024 ** 3
    monkeypatch.setattr(guard, "available_memory_bytes", lambda: 4 * 1024 ** 3)
    guard.require_available_memory()
    monkeypatch.setattr(guard, "available_memory_bytes", lambda: 1024 ** 3)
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


def test_outer_benchmark_requests_a_preserved_frozen_tree(tmp_path):
    command = optimization_command("C1", tmp_path / "out", "480000", tmp_path / "source")
    assert command[-1] == "--keep-frozen"
    assert command[command.index("--cases") + 1] == "C1"


def test_outer_benchmark_uses_strict_dist_preview():
    command = frontend_preview_command(5194)
    assert command[:3] == ["npm", "run", "preview"]
    assert "5194" in command and "--strictPort" in command


def test_memory_watchdog_triggers_on_low_memory_and_large_process_tree():
    low = guard.MemoryWatchdog(
        list,
        memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES - 1,
        rss=lambda _pid: 0,
    )
    assert "MemAvailable" in low.check()
    large = guard.MemoryWatchdog(
        lambda: [123],
        memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES * 2,
        rss=lambda _pid: guard.WATCHDOG_MAX_TREE_RSS_BYTES + 1,
    )
    assert "process tree RSS" in large.check()
    healthy = guard.MemoryWatchdog(
        lambda: [123],
        memory=lambda: guard.WATCHDOG_MIN_AVAILABLE_BYTES * 2,
        rss=lambda _pid: guard.WATCHDOG_MAX_TREE_RSS_BYTES - 1,
    )
    assert healthy.check() is None


def test_overlong_tmp_paths_are_normalized():
    env = {"TMPDIR": "/very/long/" + "x" * 80, "TMP": "/short", "TEMP": "/another/" + "y" * 80}
    guard.normalize_tmp_environment(env)
    if guard.os.name == "posix":
        assert env["TMPDIR"] == "/tmp"
        assert env["TEMP"] == "/tmp"
    assert env["TMP"] == "/short"
