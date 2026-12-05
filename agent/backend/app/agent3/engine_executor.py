"""Native execution port, browser WebSocket adapter, and optional Linux native OpenVSP Sidecar adapter."""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Protocol

from app.agent3.browser_target import ISOLATED_BROWSER_CALLS, READ_ONLY_CALLS, call_browser, timeout_for
from app.agent3.observability import active_tool_call
from app.agent3.run_audit import audited_browser_call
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
})


class EngineExecutor(Protocol):
    def inspect(self, operation: str, args: dict[str, Any]) -> Any: ...
    def apply_patch(self, operation: str, args: dict[str, Any]) -> Any: ...
    def run_python(self, args: dict[str, Any]) -> Any: ...
    def run_analysis(self, args: dict[str, Any]) -> Any: ...
    def render_views(self, args: dict[str, Any]) -> Any: ...


class BrowserWasmExecutor:
    def __init__(self, runtime):
        self.runtime = runtime

    def has_snapshot(self, snapshot_sha256: str) -> bool:
        session = getattr(self.runtime, "_browser_session", None)
        if not session:
            return False
        return snapshot_sha256 in self.runtime.state.hosts.snapshot_handles(session)

    def handles_offline(self, api: str, args: dict[str, Any] | None = None) -> bool:
        return False

    def inspect(self, operation, args):
        return self.request("engineering_design_" + operation, args)

    def apply_patch(self, operation, args):
        return self.request("engineering_design_" + operation, args)

    def run_python(self, args):
        return self.request("engineering_design_python", args)

    def run_analysis(self, args):
        return self.request("engineering_design_native_analysis", args)

    def render_views(self, args):
        return self.request("engineering_design_render_views", args)

    def request(self, api: str, args: dict) -> Any:
        runtime = self.runtime
        from app.compute.websocket_host import browser_progress

        call_id, tool = active_tool_call.get()
        thread_id, run_id = getattr(runtime, "_thread_id", None), runtime._browser_run

        def publish_progress(payload):
            runtime.store.append_event(
                thread_id, "tool_progress", {**payload, "api": api, "call_id": call_id, "tool": tool}, run_id
            )

        def dispatch(payload):
            token = browser_progress.set(publish_progress if thread_id else None)
            try:
                return call_browser(
                    runtime.state, session, runtime._browser_project, run_id, api, payload, runtime.current_cancel()
                )
            finally:
                browser_progress.reset(token)

        session = runtime._browser_session
        # A sole live session is not necessarily the originating tab after a
        # reload. Let a read rediscover it, but do not persist that guess and
        # thereby redirect a later write or resume a previously dispatched write.
        if api in READ_ONLY_CALLS - ISOLATED_BROWSER_CALLS and runtime.state.hosts.session(session) is None:
            live_sessions = runtime.state.hosts.sessions() if hasattr(runtime.state.hosts, "sessions") else {}
            if len(live_sessions) == 1:
                candidate = next(iter(live_sessions))
                if isinstance(candidate, str):
                    session = candidate
        handles = runtime.state.hosts.snapshot_handles(session)
        compact = dict(args)
        if api.startswith("engineering_design_"):
            if args.get("snapshot_sha256") in handles:
                compact.pop("snapshot_base64", None)
                compact.pop("snapshot_artifact", None)
            base = args.get("base")
            if isinstance(base, dict) and base.get("snapshot_sha256") in handles:
                compact["base"] = {
                    key: value for key, value in base.items() if key not in {"snapshot_base64", "snapshot_artifact"}
                }
        result = audited_browser_call(lambda: dispatch(compact), api, routed=runtime.state.hosts.session(session) is not None)
        if (
            compact != args
            and isinstance(result, dict)
            and result.get("code") == "SNAPSHOT_MISS"
            and result.get("effect_state") == "no_change"
        ):
            # An explicit pre-dispatch cache miss is the only retryable write response.
            runtime.state.hosts.clear_snapshots(session)
            result = audited_browser_call(
                lambda: dispatch(args), api, routed=runtime.state.hosts.session(session) is not None
            )
        if isinstance(result, dict):
            if result.get("snapshot_cache_protocol") in {1, 2}:
                result = dict(result)
                result.pop("snapshot_cache_protocol")
                if isinstance(result.get("snapshot_sha256"), str):
                    runtime.state.hosts.remember_snapshot(session, result["snapshot_sha256"])
            # Also remember input snapshots decoded by the browser on successful isolated calls
            # so subsequent comp_mass / parasite_drag / vspaero runs skip redundant base64 transfer.
            if result.get("ok") is not False and api.startswith("engineering_design_"):
                in_sha = args.get("snapshot_sha256")
                if isinstance(in_sha, str) and len(in_sha) == 64:
                    runtime.state.hosts.remember_snapshot(session, in_sha)
        return result


class NativeWorkerUnavailable(RuntimeError):
    """Raised before dispatch when the optional native Sidecar is unreachable."""


class NativeOpenVspExecutor:
    """HTTP adapter for the optional Linux native headless OpenVSP 3.55.0 + OpenMP Sidecar."""

    _cache_lock = threading.Lock()
    _known_snapshots: dict[str, set[str]] = {}
    _health_cache: dict[str, tuple[float, bool]] = {}

    def __init__(self, runtime, base_url: str):
        self.runtime = runtime
        self.base_url = base_url.rstrip("/")
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _snapshots(self) -> set[str]:
        with self._cache_lock:
            return self._known_snapshots.setdefault(self.base_url, set())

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
        now = time.monotonic()
        with self._cache_lock:
            cached = self._health_cache.get(self.base_url)
            if not force and cached and (now - cached[0]) < 5.0:
                return cached[1]
        ok = False
        try:
            req = urllib.request.Request(f"{self.base_url}/healthz", method="GET")
            with self._opener.open(req, timeout=2.0) as resp:
                ok = resp.status == 200
        except Exception:
            ok = False
        with self._cache_lock:
            self._health_cache[self.base_url] = (now, ok)
        return ok

    def supports(self, operation: str, args: dict[str, Any] | None = None) -> bool:
        if operation not in NATIVE_SUPPORTED_OPS:
            return False
        if operation == "native_analysis":
            analysis = ((args or {}).get("options") or {}).get("analysis")
            return analysis in NATIVE_SUPPORTED_ANALYSES
        return True

    def handles_offline(self, api: str, args: dict[str, Any] | None = None) -> bool:
        return self.supports(api, args) and self.is_healthy()

    def _post_execute(self, operation: str, args: dict[str, Any], timeout_s: int) -> dict[str, Any]:
        cancel = self.runtime.current_cancel() if hasattr(self.runtime, "current_cancel") else None
        if cancel is not None and cancel.is_set():
            raise Cancelled(f"{operation} cancelled before native dispatch")
        body = json.dumps({"operation": operation, "args": args, "timeout_s": timeout_s}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/execute",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=timeout_s + 10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as error:
            with self._cache_lock:
                self._health_cache[self.base_url] = (time.monotonic(), False)
            raise NativeWorkerUnavailable(f"Native OpenVSP sidecar unreachable: {error.reason}") from error
        except TimeoutError as error:
            raise ToolError(
                f"The native OpenVSP worker exceeded its {timeout_s} s budget.",
                code="HOST_TIMEOUT",
                effect_state="no_change",
                next_action="retry_native_worker",
            ) from error

    def _hydrate_snapshot_args(self, args: dict[str, Any]) -> dict[str, Any]:
        """Load snapshot bytes from local artifact storage if omitted during handle compaction."""
        if args.get("snapshot_base64") or not args.get("snapshot_sha256"):
            return args
        sha = args["snapshot_sha256"]
        try:
            raw = self.runtime.state.artifacts.read_bytes(sha)
        except Exception:
            return args
        import base64
        return {**args, "snapshot_base64": base64.b64encode(raw).decode("ascii")}

    def execute(self, operation: str, args: dict[str, Any]) -> Any:
        timeout_s = timeout_for(f"engineering_design_{operation}")
        sha = args.get("snapshot_sha256")
        compact = dict(args)
        if isinstance(sha, str) and self.has_snapshot(sha):
            compact.pop("snapshot_base64", None)
            compact.pop("snapshot_artifact", None)
        else:
            compact = self._hydrate_snapshot_args(compact)
        result = self._post_execute(operation, compact, timeout_s)
        if (
            isinstance(result, dict)
            and result.get("code") == "SNAPSHOT_MISS"
            and result.get("effect_state") == "no_change"
        ):
            self.clear_snapshots()
            hydrated = self._hydrate_snapshot_args(args)
            result = self._post_execute(operation, hydrated, timeout_s)
        if isinstance(result, dict):
            if result.get("snapshot_cache_protocol") in {1, 2}:
                result = dict(result)
                result.pop("snapshot_cache_protocol", None)
            if result.get("ok") is not False:
                if isinstance(sha, str):
                    self.remember_snapshot(sha)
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
        raise NativeWorkerUnavailable("3D engineering view rendering runs in the browser viewport.")


class RoutingEngineExecutor:
    """Routes isolated compute to optional NativeOpenVspExecutor with transparent browser fallback."""

    def __init__(self, runtime, browser: BrowserWasmExecutor, native: NativeOpenVspExecutor | None, mode: str):
        self.runtime = runtime
        self.browser = browser
        self.native = native
        self.mode = mode  # "browser" | "auto" | "native"

    def _use_native(self, operation: str, args: dict[str, Any] | None = None) -> bool:
        if self.mode == "browser" or self.native is None:
            return False
        if not self.native.supports(operation, args):
            return False
        if self.mode == "native":
            return True
        return self.native.is_healthy()

    def has_snapshot(self, snapshot_sha256: str) -> bool:
        if self.mode != "browser" and self.native is not None and self.native.is_healthy():
            return self.native.has_snapshot(snapshot_sha256)
        return self.browser.has_snapshot(snapshot_sha256)

    def handles_offline(self, api: str, args: dict[str, Any] | None = None) -> bool:
        if self.mode == "browser" or self.native is None:
            return False
        if not self.native.supports(api, args):
            return False
        return self.mode == "native" or self.native.is_healthy()

    def _dispatch(self, operation: str, args: dict[str, Any], browser_call):
        if self._use_native(operation, args):
            try:
                return self.native.execute(operation, args)
            except NativeWorkerUnavailable:
                if self.mode == "native":
                    raise ToolError(
                        "Native OpenVSP sidecar is required (WEBVSP_ENGINE_EXECUTOR=native) but unreachable.",
                        code="HOST_OFFLINE",
                        effect_state="no_change",
                        next_action="Start the native-worker sidecar or switch WEBVSP_ENGINE_EXECUTOR=auto.",
                    )
        return browser_call()

    def inspect(self, operation: str, args: dict[str, Any]) -> Any:
        return self._dispatch(operation, args, lambda: self.browser.inspect(operation, args))

    def apply_patch(self, operation: str, args: dict[str, Any]) -> Any:
        return self._dispatch(operation, args, lambda: self.browser.apply_patch(operation, args))

    def run_python(self, args: dict[str, Any]) -> Any:
        return self._dispatch("python", args, lambda: self.browser.run_python(args))

    def run_analysis(self, args: dict[str, Any]) -> Any:
        return self._dispatch("native_analysis", args, lambda: self.browser.run_analysis(args))

    def render_views(self, args: dict[str, Any]) -> Any:
        return self.browser.render_views(args)


def build_engine_executor(runtime) -> RoutingEngineExecutor:
    browser = BrowserWasmExecutor(runtime)
    url = (os.environ.get("WEBVSP_NATIVE_WORKER_URL") or "").strip()
    raw_mode = (os.environ.get("WEBVSP_ENGINE_EXECUTOR") or "").strip().lower()
    if raw_mode in {"browser", "auto", "native"}:
        mode = raw_mode
    else:
        mode = "auto" if url else "browser"
    native = NativeOpenVspExecutor(runtime, url) if url else None
    return RoutingEngineExecutor(runtime, browser, native, mode)
