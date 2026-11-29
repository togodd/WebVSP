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
    runtime._browser_snapshot_handles = {'a' * 64}
    runtime.state = SimpleNamespace(hosts=SimpleNamespace(session=lambda _: object()))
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
