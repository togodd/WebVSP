"""Deterministic replay of the fixed-wing incident, with disposable stores."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai import ChatOpenAI

from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.model_tools import (
    ProviderSchemaMiddleware, model_specs, provider_tool_schema, resolve_call,
)
from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.agent3.task_tools import register_task_tools
from app.agent3.task_middleware import BudgetedSummarization
from app.agent3.text_tool_calls import TextToolCallMiddleware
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


def test_prior_catalogue_rejects_mission_only_fields(tools):
    args = {'action': 'priors', 'aircraft_class': 'ga'}
    with pytest.raises(ToolError) as error:
        resolve(tools, 'flight_mechanics', args)
    assert error.value.data['code'] == 'INVALID_ARGUMENT'
    assert not wire(tools, 'flight_mechanics').is_valid(args)
    assert 'mission' in error.value.data['next_action']


def test_mission_missing_fields_agree_across_contracts(tools):
    args = {'action': 'mission', 'aircraft_class': 'ga', 'initial_mtow_kg': 600}
    with pytest.raises(ToolError) as error:
        resolve(tools, 'flight_mechanics', args)
    assert error.value.data['code'] == 'INVALID_ARGUMENT'
    assert not wire(tools, 'flight_mechanics').is_valid(args)
    assert 'maximum_mtow_kg' in error.value.data['required']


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


def test_invalid_tool_call_is_bounded_before_summary_and_openai_payload(tmp_path, monkeypatch, malformed_message):
    monkeypatch.setenv('WEBVSP_AGENT_TRACE_AUDIT', '0')
    store = AgentStore(tmp_path / 'agent.db')
    thread = store.create_thread('incident')
    owner = SimpleNamespace(store=store, _thread_id=thread.id, _project_id=thread.project_id, _request_text='Replay')
    captured = []
    def invoke(prompt, **_):
        captured.extend(prompt)
        return AIMessage(content='summary')
    assert BudgetedSummarization(owner, SimpleNamespace(invoke=invoke))([malformed_message]) == 'summary'
    message = next(message for message in captured if isinstance(message, AIMessage))
    assert len(message.invalid_tool_calls[0]['args']) <= 512
    adapter = ChatOpenAI(api_key='test-only')
    payload = adapter._get_request_payload(captured)
    assert 'z' * 513 not in repr(payload)


DSML = ('<｜DSML｜calls><｜DSML｜invoke name="flight_mechanics">'
        '<｜DSML｜parameter name="action" string="true">priors</｜DSML｜parameter>'
        '</｜DSML｜invoke></｜DSML｜calls>')


def test_dsml_recovery_with_provider_schema_middleware_first(tools):
    request = ModelRequest(model=None, messages=[HumanMessage('Read priors')], tools=[provider_tool(tools, 'flight_mechanics')])
    response = ProviderSchemaMiddleware().wrap_model_call(request, lambda request:
        TextToolCallMiddleware().wrap_model_call(request, lambda _: ModelResponse(result=[AIMessage(content=DSML)])))
    recovered, = response.result[0].tool_calls
    assert resolve(tools, recovered['name'], recovered['args']).name == 'engineering_prior_catalog'


def test_dsml_recovery_accepts_base_tool_surface(tools):
    request = ModelRequest(model=None, messages=[HumanMessage('Read priors')], tools=[provider_tool(tools, 'flight_mechanics')])
    response = TextToolCallMiddleware().wrap_model_call(
        request, lambda _: ModelResponse(result=[AIMessage(content=DSML)]))
    recovered, = response.result[0].tool_calls
    assert recovered['name'] == 'flight_mechanics' and recovered['args'] == {'action': 'priors'}
    assert resolve(tools, recovered['name'], recovered['args']).name == 'engineering_prior_catalog'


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


def test_concept_skill_recipes_match_wire_and_execute(tools):
    recipe = Path(__file__).resolve().parents[2] / 'skills/aircraft-concept-design/references/recipes.md'
    source = recipe.read_text(encoding='utf-8')
    examples = re.findall(r'Recipe: (\w+)\([^\n]+\)\n```json\n(.*?)\n```', source, re.DOTALL)
    assert {json.loads(raw)['action'] for _, raw in examples} == {'constraints', 'mission', 'blank'}
    for name, raw in examples:
        args = json.loads(raw)
        assert wire(tools, name).is_valid(args)
        call = resolve(tools, name, args)
        if name == 'flight_mechanics':
            result = tools.execute(call, 'thread')
            assert result.ok, result
            invalid = json.loads(raw)
            if args['action'] == 'mission':
                del invalid['segments'][0]['propulsion_ref']
            else:
                del invalid['operating_points'][0]['altitude_m']
            assert not wire(tools, name).is_valid(invalid)
            with pytest.raises(ToolError):
                resolve(tools, name, invalid)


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
    assert receipts['bad']['code'] == 'MALFORMED_TOOL_CALL'
    assert receipts['bad']['_truncated_chars'] == len(raw)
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


def test_legacy_checkpoint_is_read_bounded_without_rewriting_bytes(incident_app, malformed_message):
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    _, state, thread = incident_app
    saver = state.a3checkpointer
    checkpoint = empty_checkpoint()
    checkpoint['channel_values'] = {'messages': [malformed_message]}
    kind, raw = JsonPlusSerializer().dumps_typed(checkpoint)
    assert b'z' * 17_000 in raw
    with saver.lock, saver.conn:
        saver.setup()
        saver.conn.execute('INSERT INTO checkpoints (thread_id,checkpoint_id,type,checkpoint) VALUES (?,?,?,?)',
                           (thread.id, checkpoint['id'], kind, raw))
    loaded = saver.get_tuple({'configurable': {'thread_id': thread.id}})
    message = loaded.checkpoint['channel_values']['messages'][0]
    assert len(message.invalid_tool_calls[0]['args']) <= 512
    raw_copy = message.additional_kwargs['tool_calls'][0]['function']['arguments']
    assert len(raw_copy) <= 512 and json.loads(raw_copy)['_truncated_chars'] > 17_000
    with saver.lock:
        assert saver.conn.execute('SELECT checkpoint FROM checkpoints WHERE thread_id=?',
                                  (thread.id,)).fetchone()[0] == raw


def test_malformed_only_stream_stops_with_bounded_retries(incident_app, monkeypatch, malformed_message):
    from tests.test_agent3_task_resume import _terminal

    client, state, thread = incident_app
    raw = malformed_message.invalid_tool_calls[0]['args']

    def respond(_):
        return {'role': 'assistant', 'tool_calls': [{
            'index': 0, 'id': 'reused', 'type': 'function',
            'function': {'name': 'engineering_math', 'arguments': raw},
        }]}, 'length'

    requests, transport = provide_openai(monkeypatch, state, respond)
    with transport:
        run = client.post(f'/api/agent3/threads/{thread.id}/turns', json={'text': 'Calculate lift'}).json()['run']['id']
        assert _terminal(client, run)['status'] == 'cancelled'
    assert len(requests) == 4
    assert all('z' * 513 not in repr(payload) for payload in requests)
    task = EngineeringTaskStore(state.a3store).current(thread.id)
    assert task['status'] == 'blocked' and task['budget']['model_used'] == 4
    assert task['budget']['tool_used'] == 0
    events = state.a3store.list_events(thread.id)
    assert not any(event.type == 'tool_call' for event in events)
    rejected = [event.payload['call_id'] for event in events if event.type == 'tool_result'
                and (event.payload.get('data') or {}).get('code') == 'MALFORMED_TOOL_CALL']
    assert len(set(rejected)) == len(rejected) == 4


def dsml(name, args):
    parameters = ''.join(f'<｜DSML｜parameter name="{key}" string="{str(isinstance(value, str)).lower()}">'
                         f'{value if isinstance(value, str) else json.dumps(value)}</｜DSML｜parameter>'
                         for key, value in args.items())
    return (f'<｜DSML｜function_calls><｜DSML｜invoke name="{name}">{parameters}'
            '</｜DSML｜invoke></｜DSML｜function_calls>')


def test_dsml_in_actual_agent_validates_permissions_approval_and_usage(incident_app, monkeypatch):
    from langgraph.types import Command

    from app.agent3.langchain_engine import LangChainRuntime

    _, state, thread = incident_app
    store = state.a3store
    store.save_permission_policy(thread.project_id, {'workspace_write': 'deny'})
    tasks = EngineeringTaskStore(store)
    task = tasks.ensure_task(thread.id, thread.project_id, 'Validate DSML')
    runtime = LangChainRuntime(state, store)
    runtime._run_id = None
    runtime._browser_binding = True
    runtime.browser_call = lambda *_: pytest.fail('Denied DSML must not reach the browser')
    replies = iter([
        dsml('flight_mechanics', {'action': 'priors', 'aircraft_class': 'ga'}),
        dsml('workspace', {'action': 'mkdir', 'path': '/work/denied'}),
        dsml('task_update', {'action': 'budget', 'task_id': task['id'], 'analysis_limit': 13, 'reason': 'Fixture'}),
        'The budget review completed.',
    ])
    requests, transport = provide_openai(monkeypatch, state, lambda _: ({'role': 'assistant', 'content': next(replies)}, 'stop'))
    agent, _ = runtime._agent(thread, thread.project_id)
    config = {'configurable': {'thread_id': thread.id}}

    with transport:
        paused = agent.invoke({'messages': [HumanMessage('Validate DSML policy and budget')]}, config)
        interruption, = paused['__interrupt__']
        assert interruption.value['name'] == 'task_update'
        assert tasks.current(thread.id)['budget']['analysis_limit'] != 13
        agent.invoke(Command(resume={interruption.id: {'type': 'approve'}}), config)
    budget = tasks.current(thread.id)['budget']
    assert (budget['analysis_limit'], budget['model_used'], budget['tool_used']) == (13, 4, 2)
    assert all(request['tools'] and request['tools'][0]['type'] == 'function' for request in requests)
    codes = [json.loads(message['content']).get('data', {}).get('code')
             for message in requests[-1]['messages'] if message['role'] == 'tool']
    assert 'INVALID_ARGUMENT' in codes and 'PERMISSION_DENIED' in codes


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


def test_invalid_duplicates_never_replace_a_valid_long_call_or_raw_copy(malformed_message):
    from app.agent3.malformed_calls import bounded_tool_history

    raw_invalid = malformed_message.invalid_tool_calls[0]['args']
    legal = {'coordinates': [[index, .1, 0] for index in range(2000)]}
    raw_legal = json.dumps(legal)
    valid_call = {'name': 'vsp_design', 'id': 'bad', 'args': legal}
    msg = malformed_message.model_copy(update={
        'tool_calls': [valid_call],
        'additional_kwargs': {'tool_calls': [
            {'id': 'bad', 'function': {'name': 'vsp_design', 'arguments': raw_legal}},
            {'id': 'bad', 'function': {'name': 'vsp_python', 'arguments': raw_invalid}},
            {'id': 'bad', 'function': {'name': 'vsp_python', 'arguments': raw_invalid}},
        ]},
    })
    bounded = bounded_tool_history([msg])
    message, failure = bounded
    assert message.tool_calls == [valid_call] and len(raw_legal) > 17_000
    first, *duplicates = message.additional_kwargs['tool_calls']
    assert first['function']['arguments'] == raw_legal
    assert all(len(item['function']['arguments']) <= 512 for item in duplicates)
    assert failure.tool_call_id == message.invalid_tool_calls[0]['id'] != 'bad'
    assert bounded_tool_history(bounded) == bounded


def test_twelve_equivalent_empty_set_replays_dispatch_twice_and_release_budgets(tmp_path):
    from types import SimpleNamespace

    from langchain_core.messages import ToolMessage

    from app.agent3.models import ToolResult, ToolSpec
    from app.agent3.store import AgentStore
    from app.agent3.task_middleware import EngineeringContextMiddleware
    from app.agent3.task_state import EngineeringTaskStore

    store = AgentStore(tmp_path / 'replay.db')
    thread = store.create_thread('Replay')
    tasks = EngineeringTaskStore(store)
    task = tasks.ensure_task(thread.id, thread.project_id, 'Replay empty Set 3')
    dispatches = []

    def analyze(request):
        dispatches.append(request.tool_call['args'])
        data = {
            'code': 'EMPTY_GEOM_SET', 'stage': 'preflight', 'retryable': False,
            'effect_state': 'no_change', 'solver_launches': 0, 'solver_usage_verified': True,
            'analysis_launches': 0, 'analysis_usage_verified': True,
            'diagnostic': {'GeomSet': -1, 'ThinGeomSet': 3, 'set_count': 1},
            'next_action': 'Add the wing and tails to named thin set 3 or choose a nonempty set.',
        }
        return ToolMessage(content=json.dumps({'ok': False, **data}), tool_call_id=request.tool_call['id'],
                           name='vsp_analyze', status='error',
                           artifact={'ok': False, 'tool': 'vsp_analyze', 'data': data})

    registry = __import__('app.agent3.tools', fromlist=['Registry']).Registry()
    registry.register(ToolSpec(
        name='vsp_analyze', description='native analysis', family='test', effect='artifact',
        parameters={'type': 'object', 'properties': {
            'snapshot_ref': {'type': 'string'}, 'options': {'type': 'object'},
            'analyses': {'type': 'array', 'items': {'type': 'string'}}},
            'required': ['snapshot_ref', 'options']},
    ), lambda args: (_ for _ in ()).throw(AssertionError('Direct handler must not run')))
    registry.register(ToolSpec(
        name='task_budget', description='budget', family='test', effect='write',
        parameters={'type': 'object', 'properties': {'task_id': {'type': 'string'},
            'analysis_limit': {'type': 'integer'}, 'reason': {'type': 'string'}},
            'required': ['task_id', 'analysis_limit', 'reason']},
    ), lambda args: ToolResult(call_id='', ok=True, summary='changed'))
    owner = SimpleNamespace(store=store, _thread_id=thread.id, _project_id=thread.project_id,
                            _run_id='run-0', _request_text='Replay', registry=registry, tasks=tasks,
                            _browser_session='session', _browser_run='browser-run',
                            publish_task=lambda: None)
    middleware = EngineeringContextMiddleware(owner)
    common = {'snapshot_ref': 'synthetic-fixed-wing', 'options': {
        'analysis': 'vspaero_sweep',
        'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 4, 'alpha_points': 3},
        'settings': {'ThinGeomSet': 3},
    }}
    for index in range(12):
        owner._run_id = f'run-{index}'
        args = json.loads(json.dumps(common))
        if index == 0:
            args['options']['settings']['GeomSet'] = -1
        request = SimpleNamespace(tool_call={'id': f'call-{index}', 'name': 'vsp_analyze', 'args': args})
        reply = middleware.wrap_tool_call(request, analyze if index < 2 else lambda _: (_ for _ in ()).throw(
            AssertionError('Dispatcher must be pre-empted after two documented failures')))
        payload = json.loads(reply.content)
        assert payload['ok'] is False
        if index < 2:
            assert payload['code'] == 'EMPTY_GEOM_SET'
        else:
            assert payload['code'] == 'DUPLICATE_FAILURE'
            assert payload['cached_failure'] is True
    assert len(dispatches) == 2
    budget = tasks.get(task['id'])['budget']
    assert budget['tool_used'] == 2
    assert budget['analysis_used'] == 0
    assert budget['solver_used'] == 0
    # A larger budget approval is refused before reservation while the deterministic repair is pending.
    budget_request = SimpleNamespace(tool_call={'id': 'budget-1', 'name': 'task_update', 'args': {
        'action': 'budget', 'task_id': task['id'], 'analysis_limit': 20,
        'reason': 'Retry the same request'}})
    refused = middleware.wrap_tool_call(budget_request, lambda _: (_ for _ in ()).throw(
        AssertionError('Budget change must not dispatch')))
    assert json.loads(refused.content)['code'] == 'BUDGET_REPAIR_REQUIRED'
    assert tasks.get(task['id'])['budget']['analysis_limit'] == 12
    print(json.dumps({'requests': 12, 'dispatches': len(dispatches),
                      'tool_used': budget['tool_used'], 'analysis_used': budget['analysis_used'],
                      'solver_used': budget['solver_used'], 'python_used': budget['python_used'],
                      'budget_approvals': 0}, sort_keys=True))
