"""Hexagonal port contracts for the WebVSP engineering agent.

Four explicit runtime ports isolate the core agent loop and engineering ledger
from concrete transports and storage adapters:
1. ``EngineExecutor`` — dual Browser WASM / Linux Native OpenVSP Sidecar compute.
2. ``LedgerRepo`` — optimistic-concurrency project engineering ledger persistence.
3. ``ArtifactRepo`` — content-addressed immutable project artifact storage.
4. ``KnowledgePort`` — project/reference retrieval and engineering-prior search.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class EngineExecutor(Protocol):
    def inspect(self, operation: str, args: dict[str, Any]) -> Any: ...
    def apply_patch(self, operation: str, args: dict[str, Any]) -> Any: ...
    def run_python(self, args: dict[str, Any]) -> Any: ...
    def run_analysis(self, args: dict[str, Any]) -> Any: ...
    def render_views(self, args: dict[str, Any]) -> Any: ...


@runtime_checkable
class LedgerRepo(Protocol):
    def read(self, project_id: str) -> dict[str, Any]: ...
    def write(
        self,
        project_id: str,
        expected_version: int,
        mutator: Callable[[dict[str, Any]], None],
    ) -> dict[str, Any]: ...


@runtime_checkable
class ArtifactRepo(Protocol):
    """Content-addressed artifact store scoped by project."""

    def get_artifact(self, artifact_id: str) -> Any | None: ...
    def list_artifacts(self, project_id: str) -> list[Any]: ...
    def read_bytes(self, content_hash: str) -> bytes: ...
    def write_bytes(self, data: bytes) -> tuple[str, int]: ...


@runtime_checkable
class KnowledgePort(Protocol):
    """Project-scoped knowledge ingestion, removal, and hybrid retrieval."""

    def ingest(self, project_id: str, collection: str, path: Path) -> dict[str, Any]: ...
    def remove(self, source_id: str) -> None: ...
    def search(
        self,
        project_id: str,
        query: str,
        limit: int = 6,
        collection: str | None = None,
    ) -> list[Any]: ...


class StateArtifactRepo:
    """Adapter bridging AppState (Database + ArtifactStore) to ``ArtifactRepo``."""

    def __init__(self, state: Any) -> None:
        self._state = state

    def get_artifact(self, artifact_id: str) -> Any | None:
        return self._state.database.get_artifact(artifact_id)

    def list_artifacts(self, project_id: str) -> list[Any]:
        return list(self._state.database.list_artifacts(project_id))

    def read_bytes(self, content_hash: str) -> bytes:
        return self._state.artifacts.read_bytes(content_hash)

    def write_bytes(self, data: bytes) -> tuple[str, int]:
        return self._state.artifacts.write_bytes(data)


class SqliteKnowledgePort:
    """Adapter bridging ``AgentStore`` + ``knowledge`` module to ``KnowledgePort``."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def ingest(self, project_id: str, collection: str, path: Path) -> dict[str, Any]:
        from app.agent3 import knowledge

        return knowledge.ingest(self._store, project_id, collection, path)

    def remove(self, source_id: str) -> None:
        from app.agent3 import knowledge

        knowledge.remove(self._store, source_id)

    def search(
        self,
        project_id: str,
        query: str,
        limit: int = 6,
        collection: str | None = None,
    ) -> list[Any]:
        from app.agent3 import knowledge

        return knowledge.search(self._store, project_id, query, limit=limit, collection=collection)
