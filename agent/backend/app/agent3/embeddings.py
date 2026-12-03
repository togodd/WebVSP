"""Embeddings: a local Ollama model when present, a lexical fallback otherwise.

The agent must work offline, so the provider is resolved once at import time: if
`/api/embed` answers on the configured Ollama URL, that model is used; otherwise a
deterministic character-trigram embedding keeps retrieval working. Both expose the
same `dim` and `embed()` so the vector table can be created for whichever is active.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import time

import httpx

from app.models.client import _proxy_for

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "bge-m3"
FALLBACK_DIM = 256


def _trigram(text: str, dim: int) -> list[float]:
    vector = [0.0] * dim
    cleaned = re.sub(r"\s+", " ", text.lower())
    for index in range(max(0, len(cleaned) - 2)):
        gram = cleaned[index:index + 3]
        digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=4).digest()
        vector[int.from_bytes(digest, "big") % dim] += 1.0
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


class Embedder:
    """Base contract: a name, a dimension and batched embedding."""

    name: str = "unknown"
    dim: int = FALLBACK_DIM

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class LexicalEmbedder(Embedder):
    def __init__(self) -> None:
        self.name = "lexical-trigram"
        self.dim = FALLBACK_DIM

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [_trigram(text, self.dim) for text in texts]


class OllamaEmbedder(Embedder):
    def __init__(self, base_url: str, model: str, dim: int):
        self.name = f"ollama:{model}"
        self.model = model
        self.dim = dim
        self.base_url = base_url.rstrip("/")

    def embed(self, texts: list[str]) -> list[list[float]]:
        # Batch large documents: one request per 32 chunks keeps the local server
        # responsive and avoids a single multi-megabyte payload timing out.
        vectors: list[list[float]] = []
        with httpx.Client(timeout=300, trust_env=False) as client:
            for start in range(0, len(texts), 32):
                batch = texts[start:start + 32]
                response = client.post(f"{self.base_url}/api/embed",
                                       json={"model": self.model, "input": batch})
                response.raise_for_status()
                batch_vectors = response.json().get("embeddings") or []
                if len(batch_vectors) != len(batch):
                    raise RuntimeError(
                        f"embedding count mismatch: {len(batch_vectors)} != {len(batch)}")
                vectors.extend([[float(value) for value in vector] for vector in batch_vectors])
        return vectors


class OpenAICompatEmbedder(Embedder):
    def __init__(self, base_url: str, api_key: str, model: str, dim: int):
        self.name = f"openai:{model}"
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        headers = {'Authorization': f'Bearer {self.api_key}'} if self.api_key else {}
        with httpx.Client(timeout=60, trust_env=False, proxy=_proxy_for(httpx.URL(self.base_url).host), headers=headers) as client:
            for start in range(0, len(texts), 32):
                batch = texts[start:start + 32]
                response = client.post(f'{self.base_url}/embeddings', json={'model': self.model, 'input': batch})
                response.raise_for_status()
                items = response.json().get('data') or []
                items.sort(key=lambda item: item.get('index', 0))
                if len(items) != len(batch):
                    raise RuntimeError('embedding count mismatch')
                for item in items:
                    vector = [float(value) for value in item["embedding"]]
                    if len(vector) != self.dim or not all(map(math.isfinite, vector)):
                        raise RuntimeError("invalid embedding vector")
                    vectors.append(vector)
        return vectors


def probe(base_url: str, model: str) -> OllamaEmbedder | None:
    """Ask the server for one embedding; that also reveals the dimension."""
    try:
        with httpx.Client(timeout=20, trust_env=False) as client:
            response = client.post(f"{base_url.rstrip('/')}/api/embed",
                                   json={"model": model, "input": ["dimension probe"]})
            if response.status_code != 200:
                return None
            vectors = response.json().get("embeddings") or []
            if not vectors:
                return None
            return OllamaEmbedder(base_url, model, len(vectors[0]))
    except Exception:  # noqa: BLE001 - no local server is a normal state
        return None


def probe_ollama(base_url: str, model: str) -> tuple[int, float]:
    started = time.monotonic()
    found = probe(base_url, model)
    if found is None:
        raise RuntimeError('ollama probe failed')
    return found.dim, (time.monotonic() - started) * 1000


def probe_openai_compat(base_url: str, api_key: str, model: str) -> tuple[int, float]:
    started = time.monotonic()
    headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
    with httpx.Client(timeout=60, trust_env=False, proxy=_proxy_for(httpx.URL(base_url).host), headers=headers) as client:
        response = client.post(f'{base_url.rstrip("/")}/embeddings', json={'model': model, 'input': ['dimension probe']})
        response.raise_for_status()
        data = response.json().get('data') or []
        if not data or not data[0].get('embedding'):
            raise RuntimeError('embedding probe returned no vector')
        return len(data[0]['embedding']), (time.monotonic() - started) * 1000


def load() -> Embedder:
    base_url = os.environ.get("WEBVSP_EMBED_BASE_URL", DEFAULT_BASE_URL)
    model = os.environ.get("WEBVSP_EMBED_MODEL", DEFAULT_MODEL)
    if os.environ.get("WEBVSP_EMBED_PROVIDER", "ollama").lower() != "lexical":
        found = probe(base_url, model)
        if found is not None:
            return found
    return LexicalEmbedder()


_current: Embedder | None = None


def current() -> Embedder:
    global _current
    if _current is None:
        _current = load()
    return _current


def set_embedder(embedder: Embedder) -> None:
    """Tests and re-indexing can swap the provider without restarting."""
    global _current
    _current = embedder


def from_settings(settings: dict) -> Embedder:
    mode = settings["mode"]
    if mode == "ollama":
        return OllamaEmbedder(settings["base_url"], settings["model"], settings["dim"])
    if mode == "openai_compat":
        return OpenAICompatEmbedder(settings["base_url"], settings["api_key"], settings["model"], settings["dim"])
    return LexicalEmbedder()
