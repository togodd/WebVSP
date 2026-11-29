"""Agent-level repetition of invalid geometry follows the existing stop policy."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from app.agent3.progress_guard import ProgressGuard, stalled_observations


def exchange(code, *, name='geometry_inspect'):
    call_id = 'fixture-call'
    return [AIMessage(content='', tool_calls=[{'name': name, 'args': {}, 'id': call_id}]),
            ToolMessage(name=name, tool_call_id=call_id,
                        content=json.dumps({'ok': code is None, 'summary': code or 'Read requested panel',
                                            'data': {'error': {'code': code}} if code else {}}))]


def test_geometry_scope_failures_can_be_fixed_and_success_breaks_the_streak():
    user = HumanMessage(content='read an outer wing panel')
    bad = exchange('CROSS_SECTION_NOT_FOUND')
    assert len(stalled_observations([user, *bad, *bad])) == 2
    assert stalled_observations([user, *bad, *exchange(None)]) == []
    assert len(stalled_observations([user, *bad, *exchange(None), *bad])) == 1
    assert stalled_observations([user, *bad, *exchange('HOST_OFFLINE')]) == []
    assert stalled_observations([user, *exchange('CROSS_SECTION_NOT_FOUND', name='other_tool')]) == []


def test_four_consecutive_invalid_geometry_batches_stop_without_another_model_call():
    owner = SimpleNamespace(tasks=SimpleNamespace(current=Mock(return_value=None)), _thread_id='test',
                            _request_text='只查询外翼段')
    user = HumanMessage(content=owner._request_text)
    messages = [user] + exchange('GEOMETRY_NOT_FOUND') * 4
    handler = Mock()
    response = ProgressGuard(owner).wrap_model_call(SimpleNamespace(messages=messages, system_message=SystemMessage(content='')), handler)
    assert owner._stopped_without_progress
    assert '没有取得新证据' in response.content and 'GEOMETRY_NOT_FOUND' in response.content
    handler.assert_not_called()


def test_advisory_preserves_system_content_blocks_and_metadata():
    class Request(SimpleNamespace):
        def override(self, **kwargs):
            return Request(**{**vars(self), **kwargs})
    current = SystemMessage(content=[{'type':'text','text':'stable prefix'}, {'type':'text','text':'todo rules'}], name='system-name')
    request = Request(system_message=current, messages=[HumanMessage(content='read'), *exchange('GEOMETRY_NOT_FOUND') * 2])
    seen = []
    ProgressGuard(SimpleNamespace()).wrap_model_call(request, lambda r: seen.append(r.system_message))
    assert seen[0].content[:2] == current.content and seen[0].name == 'system-name'
    assert seen[0].content[-1]['type'] == 'text'
    assert not seen[0].content[-1]['text'].startswith("[{'type'")
