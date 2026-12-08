"""Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar HTTP client & executor."""
from __future__ import annotations

import base64
import json
import os
import threading
import time
from typing import Any

import httpx

from app.agent3.browser_target import timeout_for
from app.agent3.tools import ToolError
from app.compute.host import Cancelled

NATIVE_SUPPORTED_ANALYSES = frozenset({
    "comp_mass",
    "parasite_drag",
    "wave_drag",
    "vspaero_sweep",
    "vspaero_stability",
    "blade_element",
    "geometry_check",
    "surface_intersection",
    "fea_mesh",
    "export_cad",
    "planar_slice",
    "projection",
    "degen_geom",
    "surface_patches",
    "degen_geom_mesh",
})
NATIVE_SUPPORTED_OPS = frozenset({
    "solver_build",
    "blank_base",
    "python",
    "native_analysis",
    "candidate_inspect",
    "candidate_create",
    "render_views",
})

_NATIVE_PROBE_LOCK = threading.Lock()
_NATIVE_PROBE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def native_worker_config() -> tuple[str, str]:
    url = (os.environ.get("WEBVSP_NATIVE_WORKER_URL") or "").strip().rstrip("/")
    mode = (os.environ.get("WEBVSP_ENGINE_EXECUTOR") or "").strip().lower()
    if mode not in {"browser", "auto", "native"}:
        mode = "auto" if url else "browser"
    return url, mode


def invalidate_native_worker_health(base_url: str) -> None:
    key = base_url.rstrip("/")
    with _NATIVE_PROBE_LOCK:
        _NATIVE_PROBE_CACHE.pop(key, None)


def probe_native_worker(*, force: bool = False, base_url: str | None = None) -> dict[str, Any]:
    """Probe the Linux native OpenVSP Sidecar with a shared 5 s cache."""
    cfg_url, mode = native_worker_config()
    url = (base_url or cfg_url).rstrip("/")
    if not url or (base_url is None and mode == "browser"):
        return {
            "configured": bool(url),
            "healthy": False,
            "executor_mode": mode,
            "step_export": False,
            "render_views": False,
        }
    now = time.monotonic()
    with _NATIVE_PROBE_LOCK:
        cached = _NATIVE_PROBE_CACHE.get(url)
        if not force and cached and (now - cached[0]) < 5.0:
            return dict(cached[1])

    result: dict[str, Any] = {
        "configured": True,
        "healthy": False,
        "executor_mode": mode,
        "step_export": False,
        "render_views": False,
    }
    try:
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            resp = client.get(f"{url}/healthz")
            if resp.status_code == 200:
                payload = resp.json()
                result = {
                    "configured": True,
                    "healthy": bool(payload.get("ok", True)),
                    "executor_mode": mode,
                    "version": payload.get("version"),
                    "openmp_threads": payload.get("openmp_threads"),
                    "max_concurrency": payload.get("max_concurrency"),
                    "active_jobs": payload.get("active_jobs"),
                    "cache_bytes": payload.get("cache_bytes"),
                    "cache_max_bytes": payload.get("cache_max_bytes"),
                    "step_export": bool(payload.get("step_export", False)),
                    "render_views": bool(payload.get("render_views", False)),
                }
    except Exception:
        result["healthy"] = False

    with _NATIVE_PROBE_LOCK:
        _NATIVE_PROBE_CACHE[url] = (now, dict(result))
    return result


class NativeWorkerUnavailable(RuntimeError):
    """Raised before dispatch when the optional native Sidecar is unreachable."""


def post_native_execute(
    base_url: str,
    operation: str,
    args: dict[str, Any],
    timeout_s: int,
    *,
    cancel: Any = None,
) -> dict[str, Any]:
    """Cancellable HTTP POST to the native OpenVSP Sidecar `/execute` endpoint."""
    if cancel is not None and cancel.is_set():
        raise Cancelled(f"{operation} cancelled before native dispatch")
    url = base_url.rstrip("/")
    body = json.dumps({"operation": operation, "args": args, "timeout_s": timeout_s}).encode("utf-8")
    client = httpx.Client(
        timeout=httpx.Timeout(float(timeout_s + 10), connect=10.0),
        trust_env=False,
    )
    outcome: dict[str, Any] = {}
    done = threading.Event()

    def _worker() -> None:
        try:
            resp = client.post(
                f"{url}/execute",
                content=body,
                headers={"Content-Type": "application/json"},
            )
            outcome["response"] = resp
        except BaseException as exc:  # noqa: BLE001
            outcome["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    try:
        while not done.wait(0.15):
            if cancel is not None and cancel.is_set():
                try:
                    client.close()
                except Exception:
                    pass
                raise Cancelled(f"{operation} cancelled while waiting on native worker")
    finally:
        try:
            client.close()
        except Exception:
            pass

    if cancel is not None and cancel.is_set():
        raise Cancelled(f"{operation} cancelled during native worker execution")

    err = outcome.get("error")
    if err is not None:
        if isinstance(err, httpx.TimeoutException):
            raise ToolError(
                f"The native OpenVSP worker exceeded its {timeout_s} s budget.",
                code="HOST_TIMEOUT",
                effect_state="no_change",
                next_action="retry_native_worker",
            ) from err
        invalidate_native_worker_health(url)
        raise NativeWorkerUnavailable(f"Native OpenVSP sidecar unreachable: {err}") from err

    resp = outcome["response"]
    if resp.status_code >= 500:
        invalidate_native_worker_health(url)
        raw_err = (resp.text or "")[:600]
        raise NativeWorkerUnavailable(
            f"Native OpenVSP sidecar HTTP {resp.status_code}: {raw_err or resp.reason_phrase}"
        )
    if resp.status_code >= 400:
        raw_err = (resp.text or "")[:600]
        raise ToolError(
            f"Native OpenVSP worker rejected {operation} (HTTP {resp.status_code}): {raw_err or resp.reason_phrase}",
            code="NATIVE_EXEC_ERROR",
            effect_state="no_change",
        )
    return resp.json()


def hydrate_snapshot_dict(runtime: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Load snapshot bytes from local artifact storage if omitted during handle compaction."""
    out = dict(args)
    if not out.get("snapshot_base64") and isinstance(out.get("snapshot_sha256"), str):
        try:
            raw = runtime.state.artifacts.read_bytes(out["snapshot_sha256"])
            out["snapshot_base64"] = base64.b64encode(raw).decode("ascii")
        except Exception:
            pass
    base = out.get("base")
    if isinstance(base, dict) and not base.get("snapshot_base64") and isinstance(base.get("snapshot_sha256"), str):
        try:
            raw = runtime.state.artifacts.read_bytes(base["snapshot_sha256"])
            out["base"] = {**base, "snapshot_base64": base64.b64encode(raw).decode("ascii")}
        except Exception:
            pass
    return out


class NativeOpenVspExecutor:
    """HTTP adapter for the optional Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar."""

    _cache_lock = threading.Lock()
    _known_snapshots: dict[str, set[str]] = {}

    def __init__(self, runtime, base_url: str):
        self.runtime = runtime
        self.base_url = base_url.rstrip("/")

    def has_snapshot(self, snapshot_sha256: str) -> bool:
        with self._cache_lock:
            return snapshot_sha256 in self._known_snapshots.get(self.base_url, ())

    def remember_snapshot(self, snapshot_sha256: str) -> None:
        if isinstance(snapshot_sha256, str) and len(snapshot_sha256) == 64:
            with self._cache_lock:
                self._known_snapshots.setdefault(self.base_url, set()).add(snapshot_sha256)

    def clear_snapshots(self) -> None:
        with self._cache_lock:
            self._known_snapshots.pop(self.base_url, None)

    def is_healthy(self, *, force: bool = False) -> bool:
        return bool(probe_native_worker(force=force, base_url=self.base_url).get("healthy"))

    def is_capable(self, operation: str, args: dict[str, Any] | None = None, *, force: bool = False) -> bool:
        if not self.supports(operation, args):
            return False
        probe = probe_native_worker(force=force, base_url=self.base_url)
        if not probe.get("healthy"):
            return False
        if operation == "render_views":
            return bool(probe.get("render_views"))
        return True

    def supports(self, operation: str, args: dict[str, Any] | None = None) -> bool:
        if operation not in NATIVE_SUPPORTED_OPS:
            return False
        if operation == "native_analysis":
            analysis = ((args or {}).get("options") or {}).get("analysis")
            return analysis in NATIVE_SUPPORTED_ANALYSES
        return True

    def handles_offline(self, api: str, args: dict[str, Any] | None = None) -> bool:
        return self.is_capable(api, args)

    def _post_execute(self, operation: str, args: dict[str, Any], timeout_s: int) -> dict[str, Any]:
        cancel = self.runtime.current_cancel() if hasattr(self.runtime, "current_cancel") else None
        return post_native_execute(self.base_url, operation, args, timeout_s, cancel=cancel)

    def execute(self, operation: str, args: dict[str, Any]) -> Any:
        timeout_s = timeout_for(f"engineering_design_{operation}")
        sha = args.get("snapshot_sha256")
        base_obj = args.get("base") if isinstance(args.get("base"), dict) else None
        base_sha = base_obj.get("snapshot_sha256") if base_obj else None
        compact = dict(args)
        if isinstance(sha, str) and self.has_snapshot(sha):
            compact.pop("snapshot_base64", None)
            compact.pop("snapshot_artifact", None)
        if isinstance(base_sha, str) and base_obj is not None and self.has_snapshot(base_sha):
            base_copy = dict(base_obj)
            base_copy.pop("snapshot_base64", None)
            base_copy.pop("snapshot_artifact", None)
            compact["base"] = base_copy
        compact = hydrate_snapshot_dict(self.runtime, compact) if (
            (isinstance(sha, str) and not self.has_snapshot(sha))
            or (isinstance(base_sha, str) and not self.has_snapshot(base_sha))
        ) else compact
        result = self._post_execute(operation, compact, timeout_s)
        if (
            isinstance(result, dict)
            and result.get("code") == "SNAPSHOT_MISS"
            and result.get("effect_state") == "no_change"
        ):
            self.clear_snapshots()
            hydrated = hydrate_snapshot_dict(self.runtime, args)
            result = self._post_execute(operation, hydrated, timeout_s)
        if isinstance(result, dict):
            if result.get("snapshot_cache_protocol") in {1, 2}:
                result = dict(result)
                result.pop("snapshot_cache_protocol", None)
            if result.get("ok") is not False:
                if isinstance(sha, str):
                    self.remember_snapshot(sha)
                if isinstance(base_sha, str):
                    self.remember_snapshot(base_sha)
                out_sha = result.get("snapshot_sha256")
                if isinstance(out_sha, str):
                    self.remember_snapshot(out_sha)
        return result

    def inspect(self, operation: str, args: dict[str, Any]) -> Any:
        return self.execute(operation, args)

    def apply_patch(self, operation: str, args: dict[str, Any]) -> Any:
        return self.execute(operation, args)

    def run_python(self, args: dict[str, Any]) -> Any:
        return self.execute("python", args)

    def run_analysis(self, args: dict[str, Any]) -> Any:
        return self.execute("native_analysis", args)

    def render_views(self, args: dict[str, Any]) -> Any:
        return self.execute("render_views", args)
