"""Tests stay offline: the embedding provider defaults to the lexical fallback."""
from __future__ import annotations

import pytest

from app.agent3 import embeddings


@pytest.fixture(autouse=True)
def lexical_embeddings(monkeypatch):
    monkeypatch.setenv("WEBVSP_EMBED_PROVIDER", "lexical")
    embeddings.set_embedder(embeddings.LexicalEmbedder())
    yield
    embeddings.set_embedder(embeddings.LexicalEmbedder())
