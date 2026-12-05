"""Minimal HTTP service for the Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field


CACHE_DIR = Path(os.environ.get("WEBVSP_NATIVE_CACHE_DIR", "/tmp/vsp-worker-cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)
VSPAERO_BIN = Path("/usr/local/bin/vspaero")
OPENMP_THREADS = max(1, min(int(os.environ.get("WEBVSP_NATIVE_NCPU", "8")), os.cpu_count() or 4))


def _solver_build_hash() -> str:
    h = hashlib.sha256()
    if VSPAERO_BIN.is_file():
        h.update(VSPAERO_BIN.read_bytes())
    h.update(b":native-openmp-v1")
    return h.hexdigest()


SOLVER_BUILD = _solver_build_hash()
app = FastAPI(title="WebVSP Native OpenVSP Worker", version="3.55.0")


class ExecuteRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    timeout_s: int = Field(default=300, ge=5, le=900)


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _cache_write(sha: str, raw: bytes) -> Path:
    if not _HEX64.fullmatch(sha):
        raise ValueError("Invalid snapshot_sha256")
    cached = CACHE_DIR / f"{sha}.vsp3"
    if not cached.is_file():
        tmp = CACHE_DIR / f"{sha}.{uuid.uuid4().hex}.tmp"
        try:
            tmp.write_bytes(raw)
            tmp.replace(cached)
        finally:
            tmp.unlink(missing_ok=True)
    return cached


def _resolve_snapshot(args: dict[str, Any]) -> tuple[Path | None, str]:
    sha = args.get("snapshot_sha256")
    b64 = args.get("snapshot_base64")
    if not sha:
        return None, ""
    if not isinstance(sha, str) or not _HEX64.fullmatch(sha):
        raise ValueError("Invalid snapshot_sha256")
    cached = CACHE_DIR / f"{sha}.vsp3"
    if b64:
        raw = base64.b64decode(b64, validate=True)
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError("Snapshot integrity mismatch")
        return _cache_write(sha, raw), sha
    if cached.is_file():
        return cached, sha
    return None, sha


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {
        "ok": True,
        "engine": "native_openvsp",
        "version": "3.55.0",
        "openmp_threads": OPENMP_THREADS,
        "solver_build": SOLVER_BUILD,
    }


@app.get("/solver_build")
def solver_build() -> dict[str, str]:
    return {"solver_build": SOLVER_BUILD}


@app.post("/execute")
def execute(req: ExecuteRequest) -> dict[str, Any]:
    if req.operation == "solver_build":
        return {"solver_build": SOLVER_BUILD}
    args = dict(req.args)
    snap_path: Path | None = None
    snap_sha = ""
    if req.operation != "blank_base":
        try:
            snap_path, snap_sha = _resolve_snapshot(args)
        except Exception as exc:
            return {"ok": False, "code": "INVALID_ARGUMENT", "message": str(exc), "effect_state": "no_change"}
        if snap_sha and snap_path is None:
            return {"ok": False, "code": "SNAPSHOT_MISS", "message": "Snapshot handle not cached on native worker.", "effect_state": "no_change"}
        args.pop("snapshot_base64", None)

    with tempfile.NamedTemporaryFile(prefix="vsp-out-", suffix=".json", delete=False) as tf:
        out_path = Path(tf.name)
    payload = json.dumps({
        "operation": req.operation,
        "args": args,
        "snapshot_file": str(snap_path) if snap_path else None,
        "snapshot_sha256": snap_sha,
        "output_file": str(out_path),
    })
    env = {
        **os.environ,
        "OMP_NUM_THREADS": str(OPENMP_THREADS),
    }
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "native_worker.vsp_runner"],
            input=payload,
            text=True,
            capture_output=True,
            timeout=req.timeout_s,
            env=env,
        )
        raw_out = out_path.read_text(encoding="utf-8") if out_path.is_file() else ""
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": "HOST_TIMEOUT", "message": f"Native worker exceeded {req.timeout_s}s timeout.", "effect_state": "no_change"}
    finally:
        out_path.unlink(missing_ok=True)
    if not raw_out.strip():
        return {
            "ok": False,
            "code": "NATIVE_WORKER_FAILED",
            "message": (proc.stderr or proc.stdout or f"Native worker exited with status {proc.returncode}").strip()[-500:],
            "effect_state": "no_change",
        }
    try:
        result = json.loads(raw_out)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "code": "NATIVE_WORKER_FAILED",
            "message": f"Invalid JSON from native worker: {raw_out[-300:]}",
            "effect_state": "no_change",
        }
    if isinstance(result, dict) and isinstance(result.get("snapshot_sha256"), str):
        if result.get("snapshot_base64"):
            raw = base64.b64decode(result["snapshot_base64"])
            _cache_write(result["snapshot_sha256"], raw)
        result["snapshot_cache_protocol"] = 1
    return result
