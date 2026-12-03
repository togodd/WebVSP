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


def test_provider_probe_preserves_status_not_upstream_body(tmp_path, monkeypatch):
    from app.models.client import ChatClient, LLMError
    from app.models.provider_failure import http_failure

    def fail(*args, **kwargs):
        raise LLMError('private upstream body', failure=http_failure(402))

    monkeypatch.setenv('WEBVSP_AGENT_LLM_API_KEY', 'test-key')
    monkeypatch.setattr(ChatClient, 'chat', fail)
    with TestClient(create_app(_settings(tmp_path))) as client:
        response = client.post('/api/agent3/provider/test', json={})
        assert response.status_code == 502
        assert response.json()['detail'] == http_failure(402).public()
        assert 'private upstream body' not in response.text


def test_fixed_provider_ignores_persisted_settings_and_never_tests_a_draft(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    monkeypatch.setenv('WEBVSP_AGENT_FIXED_PROVIDER', '0')
    with TestClient(create_app(settings)) as client:
        response = client.put('/api/agent3/provider', json={
            'base_url': 'https://saved.example.test/v1', 'model': 'old', 'api_key': 'old-0000', 'retry': 'always'})
        assert response.status_code == 200

    values = {'WEBVSP_AGENT_FIXED_PROVIDER': '1',
              'WEBVSP_AGENT_LLM_BASE_URL': 'https://opencode.ai/inference/openai/v1',
              'WEBVSP_AGENT_LLM_MODEL': 'deepseek-v4.1-flash', 'WEBVSP_AGENT_LLM_API_KEY': 'fixed-key-for-test'}
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    from app.models.client import ChatClient

    seen = []

    def chat(self, messages, **kwargs):
        seen.append((self.config.model, self.config.base_url, self.config.api_key, kwargs['reasoning_effort']))
        return {'content': 'private upstream content', 'model': 'private upstream model'}

    monkeypatch.setenv('HTTPS_PROXY', 'http://user:proxy-test-secret@localhost:1234')
    monkeypatch.delenv('no_proxy', raising=False)
    monkeypatch.delenv('NO_PROXY', raising=False)
    monkeypatch.setattr(ChatClient, 'chat', chat)
    with TestClient(create_app(settings)) as client:
        path = '/api/agent3/provider'
        body = client.get(path).json()
        assert body['fixed'] and not body['persisted'] and body['retry'] == 'default'
        assert body['model'] == values['WEBVSP_AGENT_LLM_MODEL']
        assert body['base_url'] == values['WEBVSP_AGENT_LLM_BASE_URL']
        assert 'fixed-key-for-test' not in str(body)
        draft = {'base_url': 'https://draft.example.test/v1', 'model': 'draft', 'api_key': 'draft-key'}
        for response in (client.put(path, json=draft), client.post(path + '/switch', json=draft),
                         client.post(path + '/test', json=draft)):
            assert response.status_code == 409 and response.json()['detail']['code'] == 'FIXED_PROVIDER'
        assert not seen
        probe = client.post(path + '/test', json={'api_key': 'ignored-draft-key', 'reasoning_effort': 'low'}).json()
        assert probe['ok'] and probe['reasoning_effort'] == 'low' and probe['via_proxy']
        assert type(probe['latency_ms']) is int and probe['latency_ms'] >= 0
        assert probe['model'] == values['WEBVSP_AGENT_LLM_MODEL']
        assert 'private upstream' not in str(probe) and 'proxy-test-secret' not in str(probe)
        assert seen == [('deepseek-v4.1-flash', 'https://opencode.ai/inference/openai/v1', 'fixed-key-for-test', 'low')]


def test_switch_provider_persists_a_compatible_model_catalog(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        client.put("/api/agent3/provider", json={
            "base_url": "https://example.test/v1", "model": "m-1",
            "api_key": "sk-switch-12345678",
            "models": [{"id": "m-1", "label": "First"}, {"id": "m-2", "label": "Second"}]})
        switched = client.post("/api/agent3/provider/switch", json={"model": "m-2"})
        assert switched.status_code == 200, switched.text
        assert switched.json()["model"] == "m-2"
        body = client.get("/api/agent3/provider").json()
        assert [item["id"] for item in body["models"]] == ["m-2", "m-1"]
        assert [item["label"] for item in body["models"]] == ["Second", "First"]
        assert body["models"][0]["default"] is True
        assert client.app.state.agent.llm.config.model == "m-2"
