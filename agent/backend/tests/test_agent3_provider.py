"""One persisted model connection: save, reload, keep the key, retry policy."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path).ensure()


def test_get_provider_reports_effective_config_without_the_key(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        state = client.app.state.agent
        state.llm.config = type(state.llm.config)(
            base_url="https://example.test/v1", api_key="sk-secret-12345678",
            model="m-1", session=state.llm.config.session)
        body = client.get("/api/agent3/provider").json()
        assert body["base_url"] == "https://example.test/v1"
        assert body["model"] == "m-1"
        assert body["key_present"] is True
        assert body["key_hint"] == "…5678"
        assert body["persisted"] is False
        assert body["retry"] == "default"
        assert "sk-secret" not in str(body)
        assert body["models"] == [{"id": "m-1", "label": "m-1", "default": True}]


def test_save_provider_persists_models_and_survives_restart(tmp_path):
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        saved = client.put("/api/agent3/provider", json={
            "base_url": "https://example.test/v1/", "model": "m-2", "api_key": "sk-first-00001111",
            "retry": "always",
            "models": [{"id": "m-1", "label": "Fast"}, {"id": "m-2", "label": "Accurate"}],
        })
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["base_url"] == "https://example.test/v1"
        assert body["retry"] == "always"
        assert [item["id"] for item in body["models"]] == ["m-1", "m-2"]
        assert [item["default"] for item in body["models"]] == [False, True]
        assert client.app.state.agent.llm.config.model == "m-2"

    # A new process (same data directory) starts from the saved connection.
    with TestClient(create_app(settings)) as client:
        state = client.app.state.agent
        assert state.llm.config.base_url == "https://example.test/v1"
        assert state.llm.config.model == "m-2"
        assert state.a3retry == "always"
        body = client.get("/api/agent3/provider").json()
        assert body["persisted"] is True
        assert body["key_hint"] == "…1111"


def test_saving_without_a_key_keeps_the_stored_one(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        client.put("/api/agent3/provider", json={
            "base_url": "https://example.test/v1", "model": "m-1", "api_key": "sk-keep-99998888"})
        again = client.put("/api/agent3/provider", json={
            "base_url": "https://example.test/v2", "model": "m-3", "api_key": "",
            "models": [{"id": "m-3", "label": "New"}]})
        assert again.status_code == 200
        state = client.app.state.agent
        assert state.llm.config.api_key == "sk-keep-99998888"
        assert state.llm.config.base_url == "https://example.test/v2"
        assert again.json()["models"][-1] == {"id": "m-3", "label": "New", "default": True}


def test_first_save_requires_a_key_and_retry_must_be_known(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        client.app.state.agent.llm.config = type(client.app.state.agent.llm.config)(
            base_url="https://example.test/v1", api_key="", model="m", session="s")
        missing = client.put("/api/agent3/provider", json={
            "base_url": "https://example.test/v1", "model": "m"})
        assert missing.status_code == 409
        assert missing.json()["detail"]["code"] == "NO_KEY"
        bad = client.put("/api/agent3/provider", json={
            "base_url": "https://example.test/v1", "model": "m", "api_key": "sk-0123456789",
            "retry": "sometimes"})
        assert bad.status_code == 422


def test_the_selected_model_is_always_in_the_catalog(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        body = client.put("/api/agent3/provider", json={
            "base_url": "https://example.test/v1", "model": "chosen", "api_key": "sk-0123456789",
            "models": [{"id": "other", "label": "Other"}]}).json()
        assert body["models"][0] == {"id": "chosen", "label": "chosen", "default": True}
        assert {item["id"] for item in body["models"]} == {"chosen", "other"}
