import json
from types import SimpleNamespace

import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool
from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.model_tools import ACTIONS, model_specs, resolve_call, needs_approval
from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.tools import ToolError
from app.agent3.tools_impl import build_registry
from app.store.sqlite_store import Database


@pytest.fixture
def registry(tmp_path):
    database=Database(tmp_path/'data.db');database.init()
    def unavailable(*args,**kwargs):raise AssertionError('This check must not mutate the browser')
    owner=SimpleNamespace(state=SimpleNamespace(database=database),store=AgentStore(tmp_path/'agent.db'),
                          _browser_binding=True,_browser_session='fixture',browser_call=unavailable)
    return build_registry(owner,'project')


def test_stable_tool_surface_covers_every_native_engineering_action(registry):
    specs=model_specs(registry)
    assert len(specs)==22
    names={spec.name for spec in specs}
    assert {'vsp_analyze','vsp_trim_solve','vsp_design_study','aircraft_sizing','vsp_python'}<=names
    for tool,choices in ACTIONS.items():
        for action,target in choices.items():
            if target=='__schema__':continue
            assert registry.get(target) is not None,(tool,action,target)
            call=resolve_call(registry,ToolCall(name=tool,arguments={'action':action,'arguments':{}}))
            assert call.name==target
    definitions=[convert_to_openai_tool(_tool_from_spec(s,registry,'thread')) for s in specs]
    assert len(json.dumps(definitions,ensure_ascii=False).encode())<=24_000
    analyze = next(spec for spec in specs if spec.name == 'vsp_analyze')
    assert 'geometry_check' not in analyze.parameters['$defs']['NativeOptions']['properties']['analysis']['enum']


def test_flattened_action_fields_resolve_without_a_nested_arguments_object(registry):
    flat = [
        ('knowledge_skill', {'action': 'load', 'name': 'vsp-parameters', 'section': 'conventional'}, 'skill.load'),
        ('vsp_job_control', {'action': 'get', 'run_id': 'run-1'}, 'analysis_get_run'),
        ('workspace_io', {'action': 'read', 'path': '/work/a.txt'}, 'workspace_read'),
    ]
    for tool, arguments, target in flat:
        resolved = resolve_call(registry, ToolCall(name=tool, arguments=arguments))
        assert resolved.name == target
        assert resolved.arguments == {key: value for key, value in arguments.items() if key != 'action'}
    legacy = resolve_call(registry, ToolCall(name='knowledge_skill', arguments={
        'action': 'load', 'arguments': {'name': 'vsp-parameters'}}))
    assert legacy.name == 'skill.load' and legacy.arguments == {'name': 'vsp-parameters'}
    overwrite = ToolCall(name='workspace_io', arguments={
        'action': 'save', 'candidate_ref': 'candidate', 'path': '/work/model.vsp3', 'overwrite': True})
    assert needs_approval(registry, overwrite) is True
    assert needs_approval(registry, ToolCall(name='workspace_io', arguments={
        'action': 'save', 'candidate_ref': 'candidate', 'path': '/work/model.vsp3', 'overwrite': False})) is False
    stringified = resolve_call(registry, ToolCall(name='vsp_base', arguments={
        'action': 'blank', 'arguments': '{"name":"stringified"}'}))
    assert stringified.name == 'design_new_base'
    assert stringified.arguments == {'name': 'stringified'}


def test_schema_action_accepts_top_level_tool_and_empty_arguments(registry):
    call = resolve_call(registry, ToolCall(
        name='knowledge_skill',
        arguments={
            'action': 'schema',
            'tool': 'vsp_design_study',
            'arguments': {},
        },
    ))
    assert call.name == '__schema__'
    assert call.arguments == {'tool': 'vsp_design_study'}


def test_skill_layout_sections_route_to_standalone_methods():
    from app.agent3.skills import route_section
    assert route_section('openvsp-modeling', 'conventional') == (
        'aircraft-configurations', 'Conventional layout', 'conventional')
    assert route_section('openvsp-modeling', 'BWB') == (
        'aircraft-configurations', 'Flying wing and BWB', 'BWB')
    assert route_section('openvsp-modeling', 'Review')[1] == 'Review'
    assert route_section('openvsp-modeling', 'compound wing / eVTOL') == (
        'aircraft-configurations', 'eVTOL and rotorcraft', 'compound wing / eVTOL')
    assert route_section('aircraft-configurations', 'conventional') == (
        'aircraft-configurations', 'Conventional layout', 'conventional')
    assert route_section('openvsp-modeling', 'bwb', {'openvsp-modeling'}) == (
        'openvsp-modeling', 'bwb', None)



@pytest.mark.parametrize('tool,action,args,gated',[
    ('workspace_io','save',{'overwrite':False},False),
    ('workspace_io','save',{'overwrite':True},True),
    ('workspace_io','write_text',{'mode':'overwrite'},True),
    ('workspace_manage','restore',{'receipt_id':'r'},True),
    ('workspace_manage','live_python',{'code':'pass'},True),
    ('vsp_apply_live','candidate',{'candidate_ref':'c'},True),
    ('knowledge_skill','run',{'skill':'s','script':'x.py'},True),
    ('task_workbench','budget',{'task_id':'t','model_limit':200},True),
    ('vsp_analyze','dynamic_modes',{},False),
])
def test_action_specific_approval_cannot_be_bypassed_by_read_facade(registry,tool,action,args,gated):
    call=ToolCall(name=tool,arguments={'action':action,'arguments':args})
    assert needs_approval(registry,call)==gated
    actual=resolve_call(registry,call)
    assert needs_approval(registry,call,{actual.name}) is False


def test_flattened_inspect_and_native_analyze_skip_schema_round_trips(registry):
    inspect = resolve_call(registry, ToolCall(name='vsp_inspect', arguments={
        'action': 'geometry', 'model_ref': 'm1', 'geometry_id': 'wing',
        'include': ['dimensions', 'sections'],
    }))
    assert inspect.name == 'geometry_inspect'
    assert inspect.arguments == {'model_ref': 'm1', 'geometry_id': 'wing', 'include': ['dimensions', 'sections']}
    native = resolve_call(registry, ToolCall(name='vsp_analyze', arguments={
        'snapshot_ref': 'base', 'options': {'analysis': 'comp_mass'},
    }))
    assert native.name == 'vsp_analyze'
    assert native.arguments['options']['analysis'] == 'comp_mass'
    with pytest.raises(ToolError, match='Frozen snapshots') as frozen:
        resolve_call(registry, ToolCall(name='vsp_inspect', arguments={
            'action': 'geometry', 'model_ref': 'base_frozen', 'geometry_id': 'wing',
            'include': ['parameters'],
        }))
    assert frozen.value.data['code'] == 'FROZEN_SNAPSHOT'
    sizing = next(s for s in model_specs(registry) if s.name == 'aircraft_sizing')
    assert 'segments' in sizing.parameters['properties']
    assert 'operating_points' in sizing.parameters['properties']
    call = resolve_call(registry,ToolCall(name='aircraft_sizing',arguments={'action':'constraints','altitude_m':0}))
    assert call.name == 'constraint_analysis' and call.arguments == {'altitude_m':0}


def test_schema_discovery_and_unknown_actions_dispatch_no_native_effect(registry):
    tool=next(s for s in model_specs(registry) if s.name=='knowledge_skill')
    message=_tool_from_spec(tool,registry,'thread').invoke({'action':'schema','arguments':{'tool':'aircraft_sizing','action':'mission'}})
    payload=json.loads(message)
    assert payload['ok'] and 'segments' in payload['data']['schema']['properties']
    bad=_tool_from_spec(tool,registry,'thread').invoke({'action':'unknown','arguments':{}})
    assert json.loads(bad)['ok'] is False
    native_schema = _tool_from_spec(tool,registry,'thread').invoke({
        'action': 'schema',
        'arguments': {'tool': 'vsp_analyze', 'action': 'wave_drag'},
    })
    native = json.loads(native_schema)
    assert native['ok'] and native['data']['action'] == 'wave_drag'
    assert 'NativeOptions' in native['data']['schema']['$defs']
    direct_schema = _tool_from_spec(tool, registry, 'thread').invoke({
        'action': 'schema',
        'arguments': {'tool': 'constraint_analysis'},
    })
    direct = json.loads(direct_schema)
    assert direct['ok'] and direct['data']['action'] == 'direct'
    assert 'rotor' in direct['data']['schema']['properties']
