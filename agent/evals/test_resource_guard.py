import pytest
import resource_guard as guard
from resource_guard import MIN_AVAILABLE_BYTES, parse_meminfo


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
