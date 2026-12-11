"""Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar HTTP client & executor."""
from __future__ import annotations

import base64
import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Collection
from typing import Any

import httpx

from app.compute.host import HostError
from app.config import native_worker_config
from app.primitives import (
    NATIVE_SUPPORTED_ANALYSES,
    Cancelled,
    timeout_for,
)

logger = logging.getLogger(__name__)

NATIVE_SUPPORTED_OPS = frozenset({
    "solver_build",
    "blank_base",
    "python",
    "native_analysis",
    "candidate_inspect",
    "candidate_create",
    "render_views",
})

_MAX_KNOWN_SNAPSHOTS_PER_HOST = 512
_NATIVE_PROBE_LOCK = threading.Lock()
_NATIVE_PROBE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


class NativeWorkerUnavailable(RuntimeError):
    """Raised before dispatch when the optional native Sidecar is unreachable."""


class NativeExecError(HostError):
    """Raised when the native Sidecar times out, rejects a request, or returns invalid JSON."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "NATIVE_EXEC_ERROR",
        effect_state: str = "no_change",
        next_action: str | None = None,
        diagnostic: dict[str, Any] | None = None,
    ):
        super().__init__(message, code=code, possibly_dispatched=effect_state != "no_change")
        self.effect_state = effect_state
        self.next_action = next_action
        self.diagnostic = diagnostic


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
                    "warm_pool_enabled": bool(payload.get("warm_pool_enabled", False)),
                    "warm_workers_idle": payload.get("warm_workers_idle"),
                    "warm_workers_busy": payload.get("warm_workers_busy"),
                    "warm_jobs_served": payload.get("warm_jobs_served"),
                    "recycles": payload.get("recycles"),
                }
    except Exception as exc:  # noqa: BLE001 - unreachable sidecar degrades gracefully to browser
        logger.debug("Native worker probe failed for %s: %s", url, exc)
        result["healthy"] = False

    with _NATIVE_PROBE_LOCK:
        _NATIVE_PROBE_CACHE[url] = (now, dict(result))
    return result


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
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Closing cancelled native worker HTTP client raised: %s", exc)
                raise Cancelled(f"{operation} cancelled while waiting on native worker")
    finally:
        try:
            client.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Closing native worker HTTP client raised: %s", exc)

    if cancel is not None and cancel.is_set():
        raise Cancelled(f"{operation} cancelled during native worker execution")

    err = outcome.get("error")
    if err is not None:
        if isinstance(err, httpx.TimeoutException):
            raise NativeExecError(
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
        err_code = "NATIVE_EXEC_ERROR"
        err_next: str | None = None
        err_diag: dict[str, Any] | None = None
        err_msg = ""
        try:
            body_json = resp.json()
        except ValueError:
            body_json = None
        if isinstance(body_json, dict):
            if isinstance(body_json.get("code"), str) and body_json["code"].strip():
                err_code = body_json["code"].strip()[:64]
            if isinstance(body_json.get("message"), str) and body_json["message"].strip():
                err_msg = body_json["message"].strip()[:1200]
            if isinstance(body_json.get("next_action"), str) and body_json["next_action"].strip():
                err_next = body_json["next_action"].strip()[:600]
            if isinstance(body_json.get("diagnostic"), dict):
                err_diag = body_json["diagnostic"]
        raw_err = err_msg or (resp.text or "")[:600]
        raise NativeExecError(
            f"Native OpenVSP worker rejected {operation} (HTTP {resp.status_code}): {raw_err or resp.reason_phrase}",
            code=err_code,
            effect_state="no_change",
            next_action=err_next,
            diagnostic=err_diag,
        )
    try:
        decoded = resp.json()
    except ValueError as exc:
        invalidate_native_worker_health(url)
        raise NativeExecError(
            f"Native OpenVSP worker returned malformed JSON for {operation}: {exc}",
            code="NATIVE_EXEC_ERROR",
            effect_state="no_change",
        ) from exc
    if not isinstance(decoded, dict):
        raise NativeExecError(
            f"Native OpenVSP worker returned non-object JSON for {operation}",
            code="NATIVE_EXEC_ERROR",
            effect_state="no_change",
        )
    return decoded


def compact_snapshot_args(
    args: dict[str, Any], has_snapshot: Callable[[str], bool]
) -> dict[str, Any]:
    """Strip base64/artifact payloads for snapshot SHAs already cached on the target executor."""
    compact = dict(args)
    sha = args.get("snapshot_sha256")
    if isinstance(sha, str) and has_snapshot(sha):
        compact.pop("snapshot_base64", None)
        compact.pop("snapshot_artifact", None)
    base = args.get("base")
    if isinstance(base, dict):
        base_sha = base.get("snapshot_sha256")
        if isinstance(base_sha, str) and has_snapshot(base_sha):
            compact["base"] = {
                key: value
                for key, value in base.items()
                if key not in {"snapshot_base64", "snapshot_artifact"}
            }
    return compact


def hydrate_snapshot_dict(
    runtime: Any, args: dict[str, Any], *, skip: Collection[str] = ()
) -> dict[str, Any]:
    """Load snapshot bytes from local artifact storage if omitted during handle compaction."""
    out = dict(args)
    sha = out.get("snapshot_sha256")
    need_top = not out.get("snapshot_base64") and isinstance(sha, str) and sha not in skip
    base = out.get("base")
    base_sha = base.get("snapshot_sha256") if isinstance(base, dict) else None
    need_base = (
        isinstance(base, dict)
        and not base.get("snapshot_base64")
        and isinstance(base_sha, str)
        and base_sha not in skip
    )
    if not need_top and not need_base:
        return out
    artifacts = getattr(getattr(runtime, "state", None), "artifacts", None)
    if artifacts is None:
        return out
    if need_top and isinstance(sha, str):
        try:
            raw = artifacts.read_bytes(sha)
            out["snapshot_base64"] = base64.b64encode(raw).decode("ascii")
        except (OSError, ValueError) as exc:
            logger.warning("Failed to hydrate snapshot %s: %s", sha[:12], exc)
    if need_base and isinstance(base, dict) and isinstance(base_sha, str):
        try:
            raw = artifacts.read_bytes(base_sha)
            out["base"] = {**base, "snapshot_base64": base64.b64encode(raw).decode("ascii")}
        except (OSError, ValueError) as exc:
            logger.warning("Failed to hydrate base snapshot %s: %s", base_sha[:12], exc)
    return out


class NativeOpenVspExecutor:
    """HTTP adapter for the optional Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar."""

    _cache_lock = threading.Lock()
    _known_snapshots: dict[str, OrderedDict[str, None]] = {}

    def __init__(self, runtime: Any, base_url: str):
        self.runtime = runtime
        self.base_url = base_url.rstrip("/")

    def has_snapshot(self, snapshot_sha256: str) -> bool:
        with self._cache_lock:
            lru = self._known_snapshots.get(self.base_url)
            if lru is None or snapshot_sha256 not in lru:
                return False
            lru.move_to_end(snapshot_sha256)
            return True

    def remember_snapshot(self, snapshot_sha256: str) -> None:
        if isinstance(snapshot_sha256, str) and len(snapshot_sha256) == 64:
            with self._cache_lock:
                lru = self._known_snapshots.setdefault(self.base_url, OrderedDict())
                lru[snapshot_sha256] = None
                lru.move_to_end(snapshot_sha256)
                while len(lru) > _MAX_KNOWN_SNAPSHOTS_PER_HOST:
                    lru.popitem(last=False)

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
        cached: set[str] = set()
        if isinstance(sha, str) and self.has_snapshot(sha):
            cached.add(sha)
        if isinstance(base_sha, str) and self.has_snapshot(base_sha):
            cached.add(base_sha)
        compact = compact_snapshot_args(args, cached.__contains__)
        if (isinstance(sha, str) and sha not in cached) or (
            isinstance(base_sha, str) and base_sha not in cached
        ):
            compact = hydrate_snapshot_dict(self.runtime, compact, skip=cached)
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
