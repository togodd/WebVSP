"""Application composition for LangChain and the browser/native execution adapters."""
from app.agent3.engine_executor import EngineExecutor, build_engine_executor
from app.agent3.run_coordinator import RunCoordinator


class LangChainRuntime(RunCoordinator):
    def __init__(self, state, store):
        super().__init__(state, store)
        self._executor = build_engine_executor(self)
        self._browser_executor = self._executor.browser

    @property
    def executor(self) -> EngineExecutor:
        return self._executor

    def bind_browser(self, thread, run_id: str) -> None:
        self._browser_binding = True
        self._browser_session = self.store.run_host(run_id)
        self._browser_project = thread.project_id
        self._browser_run = run_id
        hosts = getattr(self.state, "hosts", None)
        self._started_with_browser = bool(
            self._browser_session
            and hosts is not None
            and hosts.session(self._browser_session) is not None
        )

    def has_live_browser(self) -> bool:
        session = getattr(self, "_browser_session", None)
        hosts = getattr(self.state, "hosts", None)
        if session and hosts is not None and hosts.session(session) is not None:
            return True
        if getattr(self, "_started_with_browser", False):
            return True
        # In pure browser mode (no native sidecar), a bound session id still represents a browser run.
        if self._executor.mode == "browser" and bool(session):
            return True
        return False

    def has_isolated_engine(self) -> bool:
        if self.has_live_browser():
            return True
        if self._executor.native is not None and self._executor.mode in {"native", "auto"}:
            return True
        return bool(getattr(self, "_browser_binding", False))

    def browser_call(self, api: str, args: dict):
        return self._browser_executor.request(api, args)
