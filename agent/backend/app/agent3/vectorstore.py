"""LangChain VectorStore facade over the local AgentStore.

Storage and citations remain WebVSP-owned, but the agent-facing retrieval contract is
LangChain's `VectorStore`/`Document`. This lets the runtime use standard retrievers,
MMR/rerank wrappers and tool response formats without moving the local data or project
filters into a hosted service.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from langchain_core.documents import Document
from langchain_core.vectorstores import VectorStore

from app.agent3 import knowledge
from app.agent3.store import AgentStore


class WebVSPVectorStore(VectorStore):
    """A LangChain-compatible adapter with project-scoped generation filters."""

    def __init__(self, store: AgentStore, project_id: str, collection: str | None = None,
                 **kwargs: Any):
        self.store = store
        self.project_id = project_id
        self.collection = collection
        super().__init__(**kwargs)

    @property
    def embeddings(self):
        # The actual embeddings live in the knowledge module/provider; exposing the
        # adapter is useful to LangChain retrievers but avoids duplicating the index.
        return None

    def similarity_search(self, query: str, k: int = 4, **kwargs: Any) -> list[Document]:
        chunks = knowledge.search(self.store, self.project_id, query, k, collection=self.collection)
        return [Document(
            id=chunk.id,
            page_content=chunk.text,
            metadata={
                "project_id": chunk.project_id,
                "source_id": chunk.source_id,
                "source_path": chunk.source_path,
                "page": chunk.page,
                "heading": chunk.heading,
                "generation": chunk.generation,
                "status": chunk.status,
                "score": chunk.score,
                **chunk.metadata,
            },
        ) for chunk in chunks]

    @classmethod
    def from_texts(cls, texts: list[str], embedding: Any, metadatas: list[dict] | None = None,
                   **kwargs: Any) -> WebVSPVectorStore:
        raise NotImplementedError(
            "WebVSPVectorStore indexes through /api/agent3/knowledge/ingest; use Documents"
        )

    def add_texts(self, texts: Iterable[str], metadatas: list[dict] | None = None, **kwargs: Any):
        raise NotImplementedError(
            "Use the generation-aware knowledge ingestion API instead of bypassing citations"
        )

    def as_retriever(self, **kwargs: Any):
        return super().as_retriever(search_kwargs={"project_id": self.project_id, **kwargs.get("search_kwargs", {})},
                                    **{key: value for key, value in kwargs.items() if key != "search_kwargs"})
