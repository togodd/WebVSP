"""Single source of truth for Linux native OpenVSP worker configuration and shared constants.

Kept free of `openvsp` imports so both the FastAPI parent process (`server.py`)
and per-job OpenVSP child processes (`common.py`, `ops_*.py`) share one config authority.
"""
from __future__ import annotations

import os
from pathlib import Path

CACHE_DIR = Path(os.environ.get("WEBVSP_NATIVE_CACHE_DIR", "/tmp/vsp-worker-cache"))
RUNS_DIR = Path(os.environ.get("WEBVSP_NATIVE_RUNS_DIR", "/tmp/vsp-worker-runs"))

VSPAERO_BIN = Path(os.environ.get("WEBVSP_NATIVE_VSPAERO_BIN", "/usr/local/bin/vspaero"))
VSPAERO_BIN_DIR = str(VSPAERO_BIN.parent)

OPENMP_THREADS = max(
    1,
    min(int(os.environ.get("WEBVSP_NATIVE_NCPU", "8")), os.cpu_count() or 4),
)
DEFAULT_NCPU = OPENMP_THREADS
MAX_CONCURRENCY = max(1, min(int(os.environ.get("WEBVSP_NATIVE_MAX_CONCURRENCY", "2")), 16))
CACHE_MAX_BYTES = max(
    1024 * 1024,
    int(os.environ.get("WEBVSP_NATIVE_CACHE_MAX_BYTES", str(1024 * 1024 * 1024))),
)
STEP_MARKER = Path("/opt/openvsp/.step_enabled")

MAX_PRODUCT_BYTES = 32 * 1024 * 1024
HEADLINE_TOTALS = frozenset({
    "TotalSpan",
    "TotalArea",
    "TotalChord",
    "TotalAR",
    "TotalProjectedSpan",
    "TotalLength",
})
