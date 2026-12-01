"""Service assembly and shutdown; routes depend only on the assembled state."""

from __future__ import annotations
import os
import threading
import weakref
from typing import Any
from app.artifacts.store import ArtifactStore
from app.compute.registry import HostRegistry
from app.config import Settings, load_env_file
from app.models.client import ChatClient, load_llm_config
from app.domain.schemas import (
    TaskType,
)
from app.agent3.evidence import ProjectEvidence
from app.agent3.store import AgentStore
from app.store.sqlite_store import Database
from app.tasks.runner import TaskRunner


class AppState(ProjectEvidence):
    _tracked: weakref.WeakSet[AppState] = weakref.WeakSet()
    _tracked_lock = threading.Lock()

    def __init__(self, settings: Settings):
        self._closed = False
        try:
            self._initialize(settings)
            with self._tracked_lock:
                self._tracked.add(self)
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    @classmethod
    def live_instances(cls) -> list[AppState]:
        with cls._tracked_lock:
            return list(cls._tracked)

    def _initialize(self, settings: Settings):
        load_env_file()
        self.settings = settings.ensure()
        self.database = Database(settings.database_path)
        self.database.init()
        self.llm = ChatClient(load_llm_config(), recorder=self._record_model_call)
        self.a3store = AgentStore(settings.database_path)
        from app.agent3.skills import ensure_builtin_skills

        ensure_builtin_skills(self.a3store)
        self.a3retry = "default"
        import os

        self.a3provider_fixed = os.environ.get("WEBVSP_AGENT_FIXED_PROVIDER") == "1"
        saved_provider = (
            None if self.a3provider_fixed else self.a3store.provider_settings()
        )
        if saved_provider:
            from dataclasses import replace as dataclass_replace

            self.llm.config = dataclass_replace(  # type: ignore[misc]
                self.llm.config,
                base_url=saved_provider["base_url"],
                api_key=saved_provider["api_key"],
                model=saved_provider["model"],
            )
            self.llm = ChatClient(self.llm.config, recorder=self._record_model_call)
            self.a3retry = saved_provider["retry"]
        self.a3checkpointer = _build_checkpointer(settings)
        from app.agent3.runs import RunService
        from app.agent3.tools_impl import build_registry

        def _factory(thread_id: str) -> Any:
            thread = self.a3store.get_thread(thread_id)
            from app.agent3.langchain_engine import LangChainRuntime

            runtime: Any = LangChainRuntime(self, self.a3store)
            runtime.registry = build_registry(
                runtime, thread.project_id if thread else ""
            )
            # Budgets and duplicate detection live on the run guard; without it a model can
            # repeat one calculation for the whole turn.
            runtime.registry.apply_run_guard(runtime)
            return runtime

        workers = _worker_count()
        self.a3runs = RunService(_factory, self.a3store, workers=workers)
        self.a3runs.reap_interrupted()
        self.artifacts = ArtifactStore(settings.artifacts_dir)
        self.hosts = HostRegistry()
        self.runner = TaskRunner(self.database, workers=workers, hosts=self.hosts)
        from app.agent3.isolated_jobs import collect_isolated_sweep

        self.runner.register(
            TaskType.isolated_vspaero,
            lambda context: collect_isolated_sweep(self, context),
        )
        self.runner.recover()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with self._tracked_lock:
            self._tracked.discard(self)
        hosts = getattr(self, "hosts", None)
        if hosts is not None:
            hosts.close()
        runs = getattr(self, "a3runs", None)
        runs_stopped = runs is None or runs.close(self)
        runner = getattr(self, "runner", None)
        if runner is not None:
            runner.close()
        # A worker still inside a third-party call must not lose its checkpointer.
        # The process owns that final connection until the worker exits.
        connection = getattr(getattr(self, "a3checkpointer", None), "conn", None)
        if runs_stopped and connection is not None:
            connection.close()

    def _record_model_call(self, call: dict[str, Any]) -> None:
        self.database.save_model_call(None, call)


def _build_checkpointer(settings: Settings):
    """A SQLite checkpointer beside the agent database; falls back to memory."""
    connection = None
    try:
        import sqlite3

        from langgraph.checkpoint.sqlite import SqliteSaver

        path = settings.database_path.parent / "checkpoints.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(path), check_same_thread=False)
        return SqliteSaver(connection)
    except Exception:  # noqa: BLE001 - the agent still works, just without persistence
        if connection is not None:
            connection.close()
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()


def _worker_count() -> int:
    raw = os.environ.get("WEBVSP_AGENT_WORKERS", "4")
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError("WEBVSP_AGENT_WORKERS must be an integer") from error
    if not 1 <= value <= 8:
        raise ValueError("WEBVSP_AGENT_WORKERS must be within 1..8")
    return value
