"""Service assembly and shutdown; routes depend only on the assembled state."""

from __future__ import annotations

import threading
import weakref
from dataclasses import replace as dataclass_replace
from typing import Any

from app.agent3.evidence import ProjectEvidence
from app.agent3.store import AgentStore
from app.artifacts.store import ArtifactStore
from app.compute.registry import HostRegistry
from app.config import Settings, agent_workers, fixed_provider_enabled, load_env_file
from app.models.client import ChatClient, load_llm_config
from app.store.maintenance import Housekeeper
from app.store.sqlite_store import Database
from app.tasks.runner import TaskRunner


class AppState:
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
        self.artifacts = ArtifactStore(settings.artifacts_dir)
        self.evidence = ProjectEvidence(self.database, self.artifacts)
        self.llm = ChatClient(load_llm_config(), recorder=self._record_model_call)
        self.a3store = AgentStore(settings.database_path, init_domain_db=False)
        from app.agent3.skill_registry import ensure_builtin_skills

        ensure_builtin_skills(self.a3store)
        self.a3retry = "default"
        self.a3provider_lock = threading.Lock()
        self.a3embedder_lock = threading.Lock()
        self.a3provider_fixed = fixed_provider_enabled()
        saved_provider = (
            None if self.a3provider_fixed else self.a3store.provider_settings()
        )
        if saved_provider:
            self.llm.config = dataclass_replace(  # type: ignore[misc]
                self.llm.config,
                base_url=saved_provider["base_url"],
                api_key=saved_provider["api_key"] or ("ollama" if saved_provider["active_provider_id"] else ""),
                model=saved_provider["model"],
            )
            self.llm = ChatClient(self.llm.config, recorder=self._record_model_call)
            self.a3retry = saved_provider["retry"]
        self.a3checkpointer = _build_checkpointer(settings)
        from app.agent3.runs import RunService

        def _factory(thread_id: str) -> Any:
            from app.agent3.langchain_engine import LangChainRuntime

            return LangChainRuntime(self, self.a3store)

        workers = agent_workers()
        self.a3runs = RunService(_factory, self.a3store, workers=workers)
        self.a3runs.reap_interrupted()
        self.hosts = HostRegistry()
        self.runner = TaskRunner(self.database)
        self.runner.recover()
        self.housekeeper = Housekeeper(self)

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
        housekeeper = getattr(self, "housekeeper", None)
        if housekeeper is not None:
            housekeeper.close()
        # A worker still inside a third-party call must not lose its checkpointer.
        # The process owns that final connection until the worker exits.
        connection = getattr(getattr(self, "a3checkpointer", None), "conn", None)
        if runs_stopped and connection is not None:
            connection.close()

    def _record_model_call(self, call: dict[str, Any]) -> None:
        self.database.save_model_call(None, call)


def _build_checkpointer(settings: Settings):
    from app.agent3.persistence.checkpoints import open_checkpointer

    return open_checkpointer(settings.database_path.parent)
