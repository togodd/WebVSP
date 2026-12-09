"""Browser WASM WebSocket executor, dual-executor router, and engine executor factory."""
from __future__ import annotations

from typing import Any

from app.agent3.browser_target import (
    ISOLATED_BROWSER_CALLS,
    READ_ONLY_CALLS,
    call_browser,
)
from app.agent3.observability import active_tool_call
from app.agent3.ports import EngineExecutor as EngineExecutor
from app.agent3.run_audit import audited_browser_call
from app.agent3.tools import ToolError
from app.compute.native_executor import (
    NativeExecError,
    NativeOpenVspExecutor,
    NativeWorkerUnavailable,
    compact_snapshot_args,
    hydrate_snapshot_dict,
)
from app.config import native_worker_config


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
        if api in READ_ONLY_CALLS - ISOLATED_BROWSER_CALLS and runtime.state.hosts.session(session) is None:
            live_sessions = runtime.state.hosts.sessions() if hasattr(runtime.state.hosts, "sessions") else {}
            if len(live_sessions) == 1:
                candidate = next(iter(live_sessions))
                if isinstance(candidate, str):
                    session = candidate
        handles = runtime.state.hosts.snapshot_handles(session)
        compact = (
            compact_snapshot_args(args, lambda sha: sha in handles)
            if api.startswith("engineering_design_")
            else dict(args)
        )
        result = audited_browser_call(lambda: dispatch(compact), api, routed=runtime.state.hosts.session(session) is not None)
        if (
            isinstance(result, dict)
            and result.get("code") == "SNAPSHOT_MISS"
            and result.get("effect_state") == "no_change"
        ):
            runtime.state.hosts.clear_snapshots(session)
            hydrated = hydrate_snapshot_dict(runtime, args)
            if hydrated != compact:
                result = audited_browser_call(
                    lambda: dispatch(hydrated), api, routed=runtime.state.hosts.session(session) is not None
                )
        if isinstance(result, dict):
            if result.get("snapshot_cache_protocol") in {1, 2}:
                result = dict(result)
                result.pop("snapshot_cache_protocol")
                if isinstance(result.get("snapshot_sha256"), str):
                    runtime.state.hosts.remember_snapshot(session, result["snapshot_sha256"])
            if result.get("ok") is not False and api.startswith("engineering_design_"):
                in_sha = args.get("snapshot_sha256")
                if isinstance(in_sha, str) and len(in_sha) == 64:
                    runtime.state.hosts.remember_snapshot(session, in_sha)
        return result


class RoutingEngineExecutor:
    """Routes isolated compute to optional NativeOpenVspExecutor with transparent browser fallback."""

    def __init__(self, runtime, browser: BrowserWasmExecutor, native: NativeOpenVspExecutor | None, mode: str):
        self.runtime = runtime
        self.browser = browser
        self.native = native
        self.mode = mode  # "browser" | "auto" | "native"

    def _has_browser(self) -> bool:
        session = getattr(self.runtime, "_browser_session", None)
        return bool(session and self.runtime.state.hosts.session(session) is not None)

    def _use_native(self, operation: str, args: dict[str, Any] | None = None) -> bool:
        if self.mode == "browser" or self.native is None:
            return False
        if not self.native.supports(operation, args):
            return False
        if self.mode == "native":
            return True
        return self.native.is_capable(operation, args)

    def has_snapshot(self, snapshot_sha256: str, api: str | None = None) -> bool:
        if api == "candidate_apply":
            return self.browser.has_snapshot(snapshot_sha256)
        if api == "render_views" and self.mode == "auto" and self._has_browser():
            return self.browser.has_snapshot(snapshot_sha256)
        if self.mode == "native":
            return self.native is not None and self.native.has_snapshot(snapshot_sha256)
        if self.mode == "browser":
            return self.browser.has_snapshot(snapshot_sha256)
        if self.native is not None and (
            self.native.is_capable("render_views") if api == "render_views" else self.native.is_healthy()
        ):
            return self.native.has_snapshot(snapshot_sha256)
        return self.browser.has_snapshot(snapshot_sha256)

    def handles_offline(self, api: str, args: dict[str, Any] | None = None) -> bool:
        if self.mode == "browser" or self.native is None:
            return False
        if not self.native.supports(api, args):
            return False
        return self.mode == "native" or self.native.is_capable(api, args)

    def _dispatch(self, operation: str, args: dict[str, Any], browser_call):
        if self._use_native(operation, args):
            try:
                return self.native.execute(operation, args)
            except NativeExecError as error:
                raise ToolError(
                    str(error),
                    code=error.code or "NATIVE_EXEC_ERROR",
                    effect_state=error.effect_state,
                    next_action=error.next_action,
                    **({"diagnostic": error.diagnostic} if isinstance(error.diagnostic, dict) else {}),
                ) from error
            except NativeWorkerUnavailable as error:
                if self.mode == "native":
                    raise ToolError(
                        "Native OpenVSP sidecar is required (WEBVSP_ENGINE_EXECUTOR=native) but unreachable.",
                        code="NATIVE_WORKER_UNAVAILABLE",
                        effect_state="no_change",
                        next_action="Start the native-worker sidecar or switch WEBVSP_ENGINE_EXECUTOR=auto.",
                    ) from error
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
        if self.mode == "browser" or self.native is None:
            return self.browser.render_views(args)
        if self.mode == "native":
            return self._dispatch("render_views", args, lambda: self.browser.render_views(args))
        if self._has_browser():
            try:
                return self.browser.render_views(args)
            except ToolError as error:
                if error.data.get("code") in {"HOST_OFFLINE", "ISOLATED_INTERRUPTED"} and self._use_native("render_views", args):
                    try:
                        return self.native.render_views(args)
                    except NativeExecError as native_err:
                        raise ToolError(
                            str(native_err),
                            code=native_err.code or "NATIVE_EXEC_ERROR",
                            effect_state=native_err.effect_state,
                            next_action=native_err.next_action,
                            **({"diagnostic": native_err.diagnostic} if isinstance(native_err.diagnostic, dict) else {}),
                        ) from native_err
                    except NativeWorkerUnavailable:
                        raise error from None
                raise
        return self._dispatch("render_views", args, lambda: self.browser.render_views(args))


def build_engine_executor(runtime) -> RoutingEngineExecutor:
    browser = BrowserWasmExecutor(runtime)
    url, mode = native_worker_config()
    native = NativeOpenVspExecutor(runtime, url) if url else None
    return RoutingEngineExecutor(runtime, browser, native, mode)
