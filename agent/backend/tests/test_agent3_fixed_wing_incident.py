"""Deterministic replay of the fixed-wing incident, with disposable stores."""

import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from langchain_core.messages import AIMessage, HumanMessage

from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.model_tools import (
    model_specs, provider_tool_schema, resolve_call,
)
from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.agent3.task_tools import register_task_tools
from app.agent3.tools import Registry, ToolError
from tests.test_agent3_tool_contracts import registry


@pytest.fixture
def tools(tmp_path):
    return registry(tmp_path, True)


def provider_tool(reg, name):
    spec = next(spec for spec in model_specs(reg) if spec.name == name)
    return _tool_from_spec(spec, reg, 'thread')


def wire(reg, name):
    return Draft202012Validator(provider_tool_schema(provider_tool(reg, name))['function']['parameters'])


def resolve(reg, name, arguments):
    return resolve_call(reg, ToolCall(name=name, arguments=arguments))


def edit(tools, operations):
    return resolve(tools, 'vsp_design', {'action': 'edit', 'candidate_ref': 'frozen', 'operations': operations})


def test_mass_properties_survive_normalization(tools):
    op = {'kind': 'set_mass_props', 'target': {'geometry_id': 'wing'}, 'properties': {'PointMass': 120.0}}
    assert wire(tools, 'vsp_design').is_valid({'action': 'edit', 'candidate_ref': 'frozen', 'operations': [op]})
    assert edit(tools, [op]).arguments['operations'] == [op]


ADD_WING = {'kind': 'add_geometry', 'type': 'WING', 'ref': 'wing'}
RENAME_LOCAL = {'kind': 'set_parameter', 'target': {'ref': 'wing'},
                'parameter': {'name': 'Sweep', 'group': 'XSec'}, 'value': 5.0}


@pytest.mark.parametrize(('operations', 'path'), [
    ([RENAME_LOCAL], 'operations.0.target.ref'),
    ([RENAME_LOCAL, ADD_WING], 'operations.0.target.ref'),
    ([ADD_WING, ADD_WING], 'operations.1.ref'),
])
def test_edit_rejects_local_reference_errors_before_dispatch(tools, operations, path):
    with pytest.raises(ToolError, match=path.replace('.', r'\.')):
        edit(tools, operations)


def test_calculation_receipt_prefers_named_outputs(tools):
    expression = 'CL = .495; LD = 12.45; CL * LD'
    result = tools.execute(resolve(tools, 'engineering_math', {'action': 'calculate', 'expression': expression}), 'thread')
    assert result.ok and result.data['assigned'] == {'CL': .495, 'LD': 12.45}
    assert 'CL=0.495' in result.summary and 'LD=12.45' in result.summary
    rejected = tools.execute(resolve(tools, 'engineering_math', {'action': 'calculate',
                              'expression': ';'.join(['x = 1'] * 41)}), 'thread')
    assert not rejected.ok and '41' in rejected.error and '40' in rejected.error


@pytest.fixture
def malformed_message():
    raw = '{"code":"' + 'z' * 17_000
    return AIMessage(content='', invalid_tool_calls=[
        {'id': 'bad', 'name': 'vsp_python', 'args': raw, 'error': 'Malformed JSON'},
    ], additional_kwargs={'tool_calls': [
        {'id': 'bad', 'type': 'function', 'function': {'name': 'vsp_python', 'arguments': raw}},
    ]}, response_metadata={'finish_reason': 'length'})


@pytest.fixture
def empty_thin_set_replay():
    common = {'snapshot_ref': 'synthetic-fixed-wing', 'options': {'analysis': 'vspaero_sweep',
        'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 4, 'alpha_points': 3}}}
    return [
        {'call': {'name': 'vsp_analyze', 'arguments': {**common, 'options': {
            **common['options'], 'settings': {'ThinGeomSet': 3, **({'GeomSet': -1} if index == 0 else {})},
        }}}, 'receipt': {'ok': False, 'error': 'ErrnoError 44'},
         'solver_launches': None}
        for index in range(12)
    ]


def test_empty_thin_set_replay_preserves_omission_and_unknown_start_count(tools, empty_thin_set_replay):
    assert len(empty_thin_set_replay) == 12
    for index, attempt in enumerate(empty_thin_set_replay):
        resolved = resolve_call(tools, ToolCall(**attempt['call']))
        settings = resolved.arguments['options']['settings']
        assert settings == ({'ThinGeomSet': 3, 'GeomSet': -1} if index == 0 else {'ThinGeomSet': 3})
        assert attempt['receipt'] == {'ok': False, 'error': 'ErrnoError 44'}
        assert attempt['solver_launches'] is None


@pytest.mark.parametrize(('operation', 'required'), [
    ({'kind': 'set_mass_props', 'properties': {'PointMass': 120}}, 'properties'),
    ({'kind': 'set_geom_set', 'set_index': 3, 'enabled': True}, 'enabled'),
    ({'kind': 'set_airfoil', 'section': {'surface_index': 0, 'section_index': 0}, 'naca4': '2412'}, 'section'),
    ({'kind': 'batch_set_parameters', 'values': [{'parameter_ref': 'p', 'value': 2}]}, 'values'),
])
def test_common_operation_requirements_are_advertised(tools, operation, required):
    op = {**operation, 'target': {'geometry_id': 'existing'}}
    schema = wire(tools, 'vsp_design')
    assert schema.is_valid({'action': 'edit', 'candidate_ref': 'frozen', 'operations': [op]})
    assert edit(tools, [op]).arguments['operations'] == [op]
    del op[required]
    assert not schema.is_valid({'action': 'edit', 'candidate_ref': 'frozen', 'operations': [op]})
    with pytest.raises(ToolError):
        edit(tools, [op])


def test_local_ref_scope_is_shared_across_create_and_edit(tools):
    operations = [
        ADD_WING, RENAME_LOCAL,
        {**RENAME_LOCAL, 'target': {'name': 'Other existing part'}},
        {**RENAME_LOCAL, 'target': {'geometry_id': 'native-existing-id'}},
    ]
    for action, ref in [('create', {'base_ref': 'base_' + 'a' * 32}), ('edit', {'candidate_ref': 'frozen'})]:
        assert resolve(tools, 'vsp_design', {'action': action, **ref, 'operations': operations}).arguments['operations'] == operations
        with pytest.raises(ToolError, match=r'operations\.0\.target\.ref'):
            resolve(tools, 'vsp_design', {'action': action, **ref, 'operations': [RENAME_LOCAL]})


def test_task_update_implicit_target_preserves_scope_version_and_budget_gate(tmp_path):
    store = AgentStore(tmp_path / 'agent.db')
    thread = store.create_thread('p')
    runtime = SimpleNamespace(store=store, _thread_id=thread.id)
    tasks = EngineeringTaskStore(store)
    reg = Registry()
    register_task_tools(reg, runtime, 'p')
    call = resolve(reg, 'task_update', {'action': 'update', 'objective': 'Updated'})
    assert reg.execute(call, thread.id).data['code'] == 'TASK_CONTEXT_REQUIRED'
    task = tasks.ensure_task(thread.id, 'p', 'Original')
    assert reg.execute(call, thread.id).data['task']['id'] == task['id']
    stale = resolve(reg, 'task_update', {'action': 'update', 'objective': 'Stale', 'expected_version': task['version']})
    assert reg.execute(stale, thread.id).data['code'] == 'TASK_VERSION_CONFLICT'
    assert tasks.current(thread.id)['objective'] == 'Updated'
    foreign = Registry()
    register_task_tools(foreign, runtime, 'other')
    assert foreign.execute(call, thread.id).data['code'] == 'TASK_SCOPE_MISMATCH'
    budget_args = {'action': 'budget', 'analysis_limit': 13, 'reason': 'Fixture'}
    assert not wire(reg, 'task_update').is_valid(budget_args)
    with pytest.raises(ToolError, match='task_id'):
        resolve(reg, 'task_update', budget_args)
    budget = resolve(reg, 'task_update', {**budget_args, 'task_id': task['id']})
    assert reg.needs_approval(reg.get(budget.name), budget.arguments)
    tasks.update(task['id'], status='stopped')
    assert reg.execute(call, thread.id).data['code'] == 'TASK_FINISHED'


def test_calculation_wire_keeps_final_value_and_bounded_assignment_keys(tools):
    expression = ';'.join(f'变量{i}_{"翼" * 44}={i + 1}' for i in range(35))
    tool = provider_tool(tools, 'engineering_math')
    reply = tool.invoke({
        'name': tool.name, 'id': 'calc', 'type': 'tool_call',
        'args': {'action': 'calculate', 'expression': expression},
    })
    payload = json.loads(reply.content)
    data = payload['data']
    assert len(reply.content.encode()) <= 3500 and payload['truncated'] is True
    assert data['value'] == 35
    assert 0 < data['assigned_returned'] == len(data['assigned']) < data['assigned_total'] == 35
    assert 'expression' not in data and 'variables' not in data
    assert reply.artifact['data']['expression'] == expression
    assert len(reply.artifact['data']['assigned']) == 35


@pytest.fixture
def incident_app(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api.main import create_app
    from app.config import Settings

    monkeypatch.setenv('WEBVSP_DISABLE_AUTO_MEMORY', '1')
    monkeypatch.setenv('WEBVSP_DISABLE_HOUSEKEEPING', '1')
    monkeypatch.setenv('WEBVSP_AGENT_TRACE_AUDIT', '0')
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        project = client.post('/api/projects', json={'name': 'Fixed-wing replay'}).json()['id']
        state = client.app.state.agent
        thread = state.a3store.create_thread(project)
        yield client, state, thread


def provide_openai(monkeypatch, state, respond):
    import httpx

    from app.agent3.langchain_engine import _CompatStreamingModel

    captured = []

    def transport(request):
        assert request.url.host == 'mock.invalid'
        payload = json.loads(request.content)
        captured.append(payload)
        message, finish = respond(payload)
        common = {'id': f'completion-{len(captured)}', 'created': 1, 'model': 'fixture'}
        usage = {'prompt_tokens': 10, 'completion_tokens': 6, 'total_tokens': 16}
        if payload.get('stream'):
            deltas = message if isinstance(message, list) else [message]
            chunks = [{'index': 0, 'delta': delta, 'finish_reason': None} for delta in deltas]
            chunks.append({'index': 0, 'delta': {}, 'finish_reason': finish})
            frames = [dict(common, object='chat.completion.chunk', choices=[chunk]) for chunk in chunks]
            frames.append(dict(common, object='chat.completion.chunk', choices=[], usage=usage))
            body = ''.join(f'data: {json.dumps(frame)}\n\n' for frame in frames) + 'data: [DONE]\n\n'
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=body)
        return httpx.Response(200, json=dict(common, object='chat.completion', usage=usage,
            choices=[{'index': 0, 'message': message, 'finish_reason': finish}]))

    client = httpx.Client(transport=httpx.MockTransport(transport))
    adapter = _CompatStreamingModel(model='fixture', base_url='http://mock.invalid/v1',
                                    api_key='test-only', http_client=client, streaming=True, stream_usage=True,
                                    http_socket_options=())
    monkeypatch.setattr(state, 'a3llm_override', adapter, raising=False)
    return captured, client


def test_streamed_invalid_call_is_bounded_in_actual_next_request_and_checkpoint(incident_app, monkeypatch, malformed_message):
    from tests.test_agent3_task_resume import _terminal

    client, state, thread = incident_app
    raw = malformed_message.invalid_tool_calls[0]['args']

    def respond(payload):
        if any(message['role'] == 'tool' for message in payload['messages']):
            return {'role': 'assistant', 'content': 'The calculation was verified.'}, 'stop'
        return [
            {'role': 'assistant', 'tool_calls': [
                {'index': 0, 'id': 'bad', 'type': 'function',
                 'function': {'name': 'engineering_math', 'arguments': raw[:8000]}},
                {'index': 1, 'id': 'good', 'type': 'function',
                 'function': {'name': 'engineering_math',
                              'arguments': '{"action":"calculate","expression":"CL=.495; LD=12.45; CL*LD"}'}},
            ]},
            {'tool_calls': [{'index': 0, 'function': {'arguments': raw[8000:]}}]},
        ], 'length'

    requests, transport = provide_openai(monkeypatch, state, respond)
    endpoint = f'/api/agent3/threads/{thread.id}/turns'
    with transport:
        run = client.post(endpoint, json={'text': 'Calculate lift and L/D'}).json()['run']['id']
        assert _terminal(client, run)['status'] == 'done'
    assert len(requests) == 2
    second = requests[1]['messages']
    assert 'z' * 513 not in repr(second)
    assistant = next(message for message in second if message['role'] == 'assistant')
    assert {call['id'] for call in assistant['tool_calls']} == {'good', 'bad'}
    receipts = {message['tool_call_id']: json.loads(message['content'])
                for message in second if message['role'] == 'tool'}
    assert receipts['bad']['data']['code'] == 'MALFORMED_TOOL_CALL'
    assert receipts['good']['data']['assigned'] == {'CL': .495, 'LD': 12.45}
    assert 'expression' not in receipts['good']['data']

    saver = state.a3checkpointer
    with saver.lock:
        blobs = [row[0] for row in saver.conn.execute('SELECT checkpoint FROM checkpoints')]
        blobs += [row[0] for row in saver.conn.execute('SELECT value FROM writes')]
    assert blobs and all(b'z' * 513 not in blob for blob in blobs if isinstance(blob, bytes))
    snapshot = saver.get_tuple({'configurable': {'thread_id': thread.id}})
    messages = snapshot.checkpoint['channel_values']['messages']
    damaged = next(message for message in messages if isinstance(message, AIMessage) and message.invalid_tool_calls)
    assert len(damaged.invalid_tool_calls[0]['args']) <= 512
    assert [call['id'] for call in damaged.tool_calls] == ['good']
    assert damaged.response_metadata['finish_reason'] == 'length'
    results = [event.payload for event in state.a3store.list_events(thread.id) if event.type == 'tool_result']
    assert sum(result['ok'] for result in results) == 1
    assert sum((result.get('data') or {}).get('code') == 'MALFORMED_TOOL_CALL' for result in results) == 1


@pytest.mark.parametrize('output_field', ['max_completion_tokens', 'max_tokens', None])
def test_provider_output_limit_uses_configured_wire_field(monkeypatch, output_field):
    from app.agent3.langchain_engine import _to_langchain_model

    monkeypatch.delenv('WEBVSP_AGENT_MAX_OUTPUT_TOKENS', raising=False)
    monkeypatch.delenv('WEBVSP_AGENT_OUTPUT_TOKEN_FIELD', raising=False)
    if output_field:
        monkeypatch.setenv('WEBVSP_AGENT_MAX_OUTPUT_TOKENS', '12288')
        monkeypatch.setenv('WEBVSP_AGENT_OUTPUT_TOKEN_FIELD', output_field)
    monkeypatch.setattr('app.models.client._proxy_for', lambda _: None)
    settings = SimpleNamespace(base_url='http://mock.invalid/v1', api_key='test-only', model='fixture', session='fixture')
    state = SimpleNamespace(llm=SimpleNamespace(config=settings))
    model = _to_langchain_model(state, None, 'fixture')
    try:
        payload = model._get_request_payload([HumanMessage('Calculate lift')])
    finally:
        state.a3clients['fixture'].close()
    fields = {key: payload[key] for key in ('max_tokens', 'max_completion_tokens') if key in payload}
    assert fields == ({output_field: 12288} if output_field else {})
