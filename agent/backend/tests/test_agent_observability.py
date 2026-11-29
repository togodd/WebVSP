from types import SimpleNamespace

import pytest

from app.agent3 import observability as obs


def test_explicit_false_disables_alias(monkeypatch):
    monkeypatch.setenv('LANGSMITH_TRACING', 'false')
    monkeypatch.setenv('LANGCHAIN_TRACING_V2', 'true')
    assert not obs.enabled()


def test_client_payload_bounds_binary_credentials_and_nested_samples():
    value = obs.bounded({'api_key': 'private', 'image_url': {'url': 'private'},
                         'rows': list(range(500)), 'text': 'x' * 10000, 'data': b'raw'})
    assert 'private' not in str(value)
    assert len(value['rows']) == 41 and value['data'] == {'byte_count': 3}
    assert len(value['text']) < 6100


def test_trace_setup_failure_does_not_repeat_or_mask_effect(monkeypatch):
    monkeypatch.setenv('LANGSMITH_TRACING', 'true')
    monkeypatch.setattr(obs, 'client', lambda: (_ for _ in ()).throw(RuntimeError('telemetry down')))
    calls = []
    with pytest.raises(ValueError, match='native failure'):
        with obs.span('native'):
            calls.append(1)
            raise ValueError('native failure')
    assert calls == [1]


def test_turn_metadata_joins_sessions_and_preserves_checkpoint_thread(monkeypatch):
    monkeypatch.setenv('WEBVSP_AGENT_VARIANT', 'v0')
    monkeypatch.setenv('WEBVSP_EVAL_CASE_ID', 'C1')
    meta = obs.metadata(SimpleNamespace(state=SimpleNamespace()), SimpleNamespace(id='thread', project_id='p'), SimpleNamespace(id='run'))
    assert meta['thread_id'] == meta['session_id'] == 'thread'
    assert meta['webvsp_run_id'] == 'run' and meta['case_id'] == 'C1'
