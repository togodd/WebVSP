"""Single source of truth for Linux native OpenVSP worker configuration and shared constants.

Kept free of `openvsp` imports so both the FastAPI parent process (`server.py`)
and per-job OpenVSP child processes (`common.py`, `ops_*.py`) share one config authority.
"""
from __future__ import annotations

import os
import tempfile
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
WARM_POOL_ENABLED = os.environ.get("WEBVSP_NATIVE_WARM_POOL", "1").strip().lower() not in {"0", "false", "off"}
WORKER_MAX_JOBS = max(1, min(int(os.environ.get("WEBVSP_NATIVE_WORKER_MAX_JOBS", "50")), 500))
WORKER_MAX_RSS_BYTES = max(
    256 * 1024 * 1024,
    int(os.environ.get("WEBVSP_NATIVE_WORKER_MAX_RSS_MB", "1536")) * 1024 * 1024,
)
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


def set_components_dir(path: str | None) -> str | None:
    """Update WEBVSP_COMPONENTS_DIR for per-job staged reusable components and return previous value."""
    prev = os.environ.get("WEBVSP_COMPONENTS_DIR")
    if path is None:
        os.environ.pop("WEBVSP_COMPONENTS_DIR", None)
    else:
        os.environ["WEBVSP_COMPONENTS_DIR"] = path
    return prev


_ENV_WHITELIST = ("PATH", "PYTHONPATH", "LANG", "LC_ALL", "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED")


def set_job_temp_env(workdir: Path) -> None:
    """Point HOME/TMPDIR and Python's cached tempfile.tempdir at the active isolated job workdir."""
    os.environ["HOME"] = str(workdir)
    os.environ["TMPDIR"] = str(workdir)
    tempfile.tempdir = str(workdir)


def build_worker_env(workdir: Path) -> dict[str, str]:
    """Construct minimal whitelisted environment for native_worker child processes."""
    env = {k: os.environ[k] for k in _ENV_WHITELIST if k in os.environ}
    env["HOME"] = str(workdir)
    env["TMPDIR"] = str(workdir)
    env["OMP_NUM_THREADS"] = str(OPENMP_THREADS)
    env["WEBVSP_NATIVE_NCPU"] = str(OPENMP_THREADS)
    env["WEBVSP_NATIVE_VSPAERO_BIN"] = str(VSPAERO_BIN)
    env["WEBVSP_NATIVE_RUNS_DIR"] = str(RUNS_DIR)
    return env
