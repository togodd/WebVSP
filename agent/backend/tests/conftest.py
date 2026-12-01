"""Tests stay offline: the embedding provider defaults to the lexical fallback."""
from __future__ import annotations

import threading
import time

import pytest

from app.agent3 import embeddings
from app.agent3.runs import RunService
from app.bootstrap import AppState


@pytest.fixture(autouse=True)
def lexical_embeddings(monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_WORKERS", "1")
    monkeypatch.setenv("WEBVSP_EMBED_PROVIDER", "lexical")
    embeddings.set_embedder(embeddings.LexicalEmbedder())
    yield
    embeddings.set_embedder(embeddings.LexicalEmbedder())


@pytest.fixture(autouse=True)
def close_agent_state_and_assert_clean_threads():
    yield
    for state in AppState.live_instances():
        state.close()
    for service in RunService.live_instances():
        service.stop()
    deadline = time.monotonic() + 2
    leaked = []
    while time.monotonic() < deadline:
        leaked = [thread.name for thread in threading.enumerate()
                  if thread.name.startswith("agent3-runner-") or thread.name == "agent3-watchdog"]
        if not leaked:
            break
        time.sleep(0.02)
    assert leaked == [], f"Agent threads leaked after test: {leaked}"
