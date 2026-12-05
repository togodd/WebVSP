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

    def browser_call(self, api: str, args: dict):
        return self._browser_executor.request(api, args)
