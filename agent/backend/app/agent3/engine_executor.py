"""Native execution port and browser WebSocket adapter."""
from __future__ import annotations
from typing import Any
from app.agent3.observability import active_tool_call
from app.agent3.browser_target import ISOLATED_BROWSER_CALLS, READ_ONLY_CALLS, call_browser
from app.agent3.run_audit import audited_browser_call
from typing import Protocol


class EngineExecutor(Protocol):
    def inspect(self, operation: str, args: dict[str, Any]) -> Any: ...
    def apply_patch(self, operation: str, args: dict[str, Any]) -> Any: ...
    def run_python(self, args: dict[str, Any]) -> Any: ...
    def run_analysis(self, args: dict[str, Any]) -> Any: ...
    def render_views(self, args: dict[str, Any]) -> Any: ...


class BrowserWasmExecutor:
    def __init__(self, runtime):
        self.runtime = runtime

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
        thread_id, run_id = getattr(runtime, '_thread_id', None), runtime._browser_run
        def publish_progress(payload):
            runtime.store.append_event(thread_id, 'tool_progress', {**payload, 'api':api,
                'call_id': call_id, 'tool': tool}, run_id)
        def dispatch(payload):
            token = browser_progress.set(publish_progress if thread_id else None)
            try:
                return call_browser(runtime.state, session, runtime._browser_project, run_id, api, payload, runtime.current_cancel())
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
        if api.startswith('engineering_design_'):
            if args.get('snapshot_sha256') in handles:
                compact.pop('snapshot_base64', None)
                compact.pop('snapshot_artifact', None)
            base = args.get('base')
            if isinstance(base, dict) and base.get('snapshot_sha256') in handles:
                compact['base'] = {key: value for key, value in base.items() if key not in {'snapshot_base64', 'snapshot_artifact'}}
        result = audited_browser_call(lambda: dispatch(compact), api, routed=runtime.state.hosts.session(session) is not None)
        if (compact != args and isinstance(result, dict) and result.get('code') == 'SNAPSHOT_MISS'
                and result.get('effect_state') == 'no_change'):
            # An explicit pre-dispatch cache miss is the only retryable write response.
            runtime.state.hosts.clear_snapshots(session)
            result = audited_browser_call(lambda: dispatch(args), api, routed=runtime.state.hosts.session(session) is not None)
        if isinstance(result, dict) and result.get('snapshot_cache_protocol') in {1, 2}:
            result = dict(result)
            result.pop('snapshot_cache_protocol')
            if isinstance(result.get('snapshot_sha256'), str):
                runtime.state.hosts.remember_snapshot(session, result['snapshot_sha256'])
        return result
