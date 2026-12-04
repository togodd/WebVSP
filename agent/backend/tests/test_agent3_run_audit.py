from tests.agent3_helpers import platform_calls
"""Exercise model-visible inputs, tool receipt projection and real native HITL."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent3.agent_context import AGENT_PROMPT, task_brief
from app.agent3.langchain_engine import LangChainRuntime
from app.agent3.models import ToolCall
from app.agent3.run_audit import AuditMiddleware
from app.agent3.tools_impl import build_registry
from app.api.main import create_app
from app.config import Settings
from tests.test_langchain_engine import ToolThenAnswer, _thread


def test_model_context_budget_excludes_case_specific_details_and_checkpoint():
    assert len(AGENT_PROMPT.encode()) < 4000
    assert 'B777' not in AGENT_PROMPT and 'C12' not in AGENT_PROMPT
    report = task_brief({'goal': 'X' * 5000, 'status': 'active', 'checkpoint': {'internal': 'NO_CHECKPOINT'},
                         'stages': [{'content': 'Y' * 5000, 'status': 'pending'}]})
    assert len(report) < 900 and 'NO_CHECKPOINT' not in report and 'active' in report


def test_long_skill_exposes_directory_then_provider_can_read_complete_section(tmp_path):
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project, thread = _thread(client)
        runtime = LangChainRuntime(state, state.a3store)
        registry = build_registry(runtime, project)
        def load(**arguments):
            return registry.execute(ToolCall(name='skill.load', arguments={'name': 'openvsp-native-modeling', **arguments}), thread)
        catalogue = load()
        assert catalogue.ok and catalogue.data['digest']
        # A large body is omitted only to keep the section directory within the
        # model-visible ToolMessage budget; the directory and next action remain.
        assert catalogue.data['body'] or catalogue.data.get('next_action')
        section = next(item['index'] for item in catalogue.data['sections']
                       if item['heading'] in {'Native OpenVSP modeling', 'Native modeling'} or item['heading'] == 'Native readback and solver guardrails' or
                       item['heading'] == 'Native readback and solver guardrails')
        selected = load(section=section)
        assert selected.ok and selected.data['section'] == section and selected.data['digest'] == catalogue.data['digest']
        assert 'Readback must match' in selected.data['body'] and len(selected.data['body']) < 3_000
        invalid = load(section=0)
        assert not invalid.ok and invalid.data['code'] == 'SKILL_SECTION_INVALID'


@pytest.mark.parametrize('approve', [False, True])
def test_audit_pairs_execution_but_never_treats_rejection_as_dispatch(tmp_path, monkeypatch, approve):
    monkeypatch.setenv('WEBVSP_AGENT_TRACE_AUDIT', '1')
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        state.a3llm_override = ToolThenAnswer()
        project, thread = _thread(client)
        run = state.a3store.create_run(thread)
        LangChainRuntime(state, state.a3store).run_turn(state.a3store.get_thread(thread), run, 'private-user-fixture-953')
        events = state.a3store.list_events(thread)
        requested = next(e for e in events if e.type == 'approval_requested')
        assert requested.payload['call_id'] == 'call_test_1'
        base = f'/api/agent3/runs/{run.id}/audit'
        paused = client.get(base).json()
        assert paused['recorded'] and [item['kind'] for item in paused['items']] == ['runtime_ready', 'model_started', 'model_finished']
        decision = client.post(f"/api/agent3/approvals/{requested.payload['approval_id']}", json={'approved': approve})
        assert decision.status_code == 200
        events = state.a3store.list_events(thread)
        decided = next(e for e in events if e.type == 'approval_decided')
        assert decided.payload['call_id'] == requested.payload['call_id']
        page = client.get(base, params={'limit': 2}).json()
        assert page['next_after'] == page['items'][-1]['seq']
        remainder = client.get(base, params={'after': page['next_after']}).json()
        items = page['items'] + remainder['items']
        permits = [item for item in items if item['kind'] == 'registry_entered']
        assert len(permits) == int(approve)
        if permits:
            assert permits[0]['metadata']['call_id'] == 'call_test_1'
        assert all('private-user-fixture' not in str(item) and '优先电动' not in str(item) for item in items)
        assert any('call_test_1' in (item['metadata'].get('observation_ids') or []) for item in items)
        assert client.get(base, params={'limit': 0}).status_code == 422
        other = state.a3store.create_run(thread)
        assert client.get(f'/api/agent3/runs/{other.id}/audit').json()['recorded'] is False


def test_never_copies_exception_message_to_audit():
    events = []
    audit = SimpleNamespace(emit=lambda kind, **payload: events.append((kind, payload)))
    request = SimpleNamespace(model=SimpleNamespace(model_name='real-model'), system_prompt='SECRET-PROMPT', tools=[], messages=[])
    with pytest.raises(RuntimeError, match='SECRET'):
        AuditMiddleware(audit).wrap_model_call(request, lambda _: (_ for _ in ()).throw(RuntimeError('SECRET')))
    assert [kind for kind, _ in events] == ['model_started', 'model_finished']
    assert events[-1][1]['error_type'] == 'RuntimeError' and 'SECRET' not in str(events)


def test_context_edit_history_and_restart_do_not_republish_native_calls(tmp_path):
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        project, thread_id = _thread(client)
        thread = state.a3store.get_thread(thread_id)
        run = state.a3store.create_run(thread_id)
        messages = [AIMessage(content='Inspecting the frozen evidence.', tool_calls=[
            {'id':'once','name':'engineering_math','args':{'action':'calculate','expression':'1+1'}}]),
            ToolMessage(content='{"summary":"computed","data":{"value":2}}',tool_call_id='once',name='engineering_math')]
        def runtime():
            value = LangChainRuntime(state, state.a3store)
            value.registry = build_registry(value, project)
            return value
        first = runtime()
        first._record_chunk(thread,run,{'model':{'messages':[messages[0]]}})
        first._record_chunk(thread,run,{'tools':{'messages':[messages[1]]}})
        first._record_chunk(thread,run,{'ContextEditingMiddleware.before_model':{'messages':messages}})
        runtime()._record_chunk(thread,run,{'ContextEditingMiddleware.before_model':{'messages':messages}})
        events = state.a3store.list_events(thread_id)
        assert len([e for e in events if e.type=='tool_call']) == 1
        assert len([e for e in events if e.type=='tool_result']) == 1
        assert len([e for e in events if e.type=='assistant_message']) == 1
        older = AIMessage(id='earlier-draft',content='Earlier answer.')
        latest = AIMessage(id='current-draft',content='Current answer.')
        first._record_chunk(thread,run,{'model':{'messages':[older,latest]}})
        first._record_chunk(thread,run,{'ContextEditingMiddleware.before_model':{'messages':[older]}})
        assert first._pending_answer['content']=='Current answer.'


class SkillExchange(ToolThenAnswer):
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        import json
        tools = [message for message in messages if isinstance(message, ToolMessage)]
        if len(tools) == 0:
            args, key = {'name': 'openvsp-native-modeling'}, 'fixture-catalogue'
        elif len(tools) == 1:
            data = json.loads(tools[-1].content)['data']
            target = next(item['index'] for item in data['sections']
                          if item['heading'] in {'Native OpenVSP modeling', 'Native modeling'} or item['heading'] == 'Native readback and solver guardrails')
            args, key = {'name': 'openvsp-native-modeling', 'section': target}, 'fixture-section'
        else:
            data = json.loads(tools[-1].content)['data']
            assert 'Readback must match' in data['body']
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content='Demonstrated bounded skill evidence'))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='', tool_calls=platform_calls([
            {'id': key, 'name': 'skill_load', 'args': args}])))])


def test_skill_disclosure_reaches_actual_model_input_with_audited_outcomes(tmp_path, monkeypatch):
    monkeypatch.setenv('WEBVSP_AGENT_TRACE_AUDIT', '1')
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        state.a3llm_override = SkillExchange()
        _, thread = _thread(client)
        run = state.a3store.create_run(thread)
        LangChainRuntime(state, state.a3store).run_turn(state.a3store.get_thread(thread), run, 'Find skill guidance')
        audit = client.get(f'/api/agent3/runs/{run.id}/audit').json()['items']
        assert state.a3store.get_run(run.id).status == 'done'
        observed = [row['metadata'] for row in audit if row['kind'] == 'tool_returned']
        assert [item['call_id'] for item in observed] == ['fixture-catalogue', 'fixture-section']
        assert all(item['message_bytes'] < 12_000 and not item['truncated'] for item in observed)
        assert any(row['kind'] == 'model_started' and 'fixture-section' in row['metadata']['observation_ids'] for row in audit)
