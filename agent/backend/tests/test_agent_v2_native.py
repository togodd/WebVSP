"""Native capability contracts and pre-dispatch snapshot recovery."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.agent3.design.operation_schemas import SetContainerParameter
from app.agent3.design.receipt_schemas import ReadOperation
from app.agent3.design.validation import _verify_readback
from app.agent3.engineering_tools import ScopeError
from app.agent3.langchain_engine import LangChainRuntime


def test_container_write_requires_one_scope_and_exact_native_readback():
    request = dict(kind='set_container_parameter', container_name='VSPAEROSettings',
                   parameter={'name': 'Xcg'}, value=1.25)
    op = SetContainerParameter.model_validate(request)
    for extra in ({'container_id': 'settings-id'}, {'container_name': None}):
        with pytest.raises(ValidationError):
            SetContainerParameter.model_validate(request | extra)
    receipt = dict(kind=op.kind, container_id='settings-id', container_name='VSPAEROSettings',
                   parameters=[dict(parameter_ref='xcg-id', name='Xcg', container='settings-id',
                                    previous=0, actual=1.25, requested=1.25)])
    _verify_readback([op], [ReadOperation.model_validate(receipt)])
    for field, value in (('container', 'other-container'), ('actual', 1.26), ('name', 'Ycg')):
        bad = receipt | {'parameters': [receipt['parameters'][0] | {field: value}]}
        with pytest.raises(ScopeError, match='valid native design receipt'):
            _verify_readback([op], [ReadOperation.model_validate(bad)])


@pytest.mark.parametrize('effect,attempts', [('no_change', 2), ('unknown', 1)])
def test_snapshot_retry_requires_explicit_no_change(monkeypatch, effect, attempts):
    import app.agent3.langchain_engine as module

    runtime = object.__new__(LangChainRuntime)
    runtime._browser_session = 'tab'
    runtime._browser_project = 'project'
    runtime._browser_run = 'run'
    handles = {'a' * 64}
    runtime.state = SimpleNamespace(hosts=SimpleNamespace(
        session=lambda _: object(),
        snapshot_handles=lambda _: set(handles),
        remember_snapshot=lambda _, digest: handles.add(digest),
        clear_snapshots=lambda _: handles.clear(),
    ))
    runtime.current_cancel = lambda: None
    sent = []

    def dispatch(*args):
        sent.append(args[5])
        return ({'code': 'SNAPSHOT_MISS', 'effect_state': effect} if len(sent) == 1
                else {'snapshot_cache_protocol': 1, 'snapshot_sha256': 'a' * 64})

    monkeypatch.setattr(module, 'call_browser', dispatch)
    monkeypatch.setattr(module, 'audited_browser_call', lambda call, *a, **kw: call())
    arguments = {'base': {'snapshot_sha256': 'a' * 64, 'snapshot_base64': 'original'}}
    result = runtime.browser_call('engineering_design_create', arguments)
    assert len(sent) == attempts
    assert 'snapshot_base64' not in sent[0]['base']
    assert arguments['base']['snapshot_base64'] == 'original'
    if attempts == 2:
        assert sent[1] == arguments
        assert 'snapshot_cache_protocol' not in result


def test_snapshot_handles_persist_across_runs_and_clear_on_reconnect():
    from app.compute.registry import HostRegistry

    hosts = HostRegistry()
    first, second = SimpleNamespace(), SimpleNamespace()
    hosts.connect(first, 'tab-a')
    hosts.connect(second, 'tab-b')
    hosts.remember_snapshot('tab-a', 'a' * 64)
    hosts.remember_snapshot('tab-b', 'b' * 64)
    assert hosts.snapshot_handles('tab-a') == {'a' * 64}
    assert hosts.snapshot_handles('tab-b') == {'b' * 64}
    # A reload reuses the tab id but must not trust hashes from the previous page.
    hosts.connect(SimpleNamespace(), 'tab-a')
    assert hosts.snapshot_handles('tab-a') == set()
    hosts.remember_snapshot('tab-a', 'c' * 64)
    hosts.disconnect(hosts.session('tab-a'))
    assert hosts.snapshot_handles('tab-a') == set()
    assert hosts.snapshot_handles('tab-b') == {'b' * 64}


def test_large_frozen_payload_uses_project_artifact_handle(tmp_path):
    from app.agent3.design.context import ContextTools
    from app.domain.schemas import Artifact

    context = ContextTools()
    # Large bytes are fetched only if the tab's LRU does not already contain them.
    context.state = SimpleNamespace(artifacts=SimpleNamespace(read_bytes=lambda _: pytest.fail('eager full read')))
    item = Artifact(id='candidate', project_id='project', type='design_candidate_vsp3',
                    content_hash='a' * 64, size_bytes=4 * 1024 * 1024, path=str(tmp_path))
    assert context.payload(item) == {'snapshot_sha256': 'a' * 64, 'snapshot_artifact': 'candidate'}
