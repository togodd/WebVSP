import json
from types import SimpleNamespace

from langchain_core.messages import ToolMessage
from app.agent3.tool_output import project_output


def test_projection_remains_parseable_and_keeps_identity_and_quality():
    payload={'ok':True,'summary':'inspection','data':{'candidate_ref':'candidate-a','snapshot_sha256':'a'*64,
             'quality':{'grade':'unusable'},'parameters':[{'name':f'parm{i}','value':i,'detail':'x'*200} for i in range(1000)]}}
    projected,truncated=project_output(payload)
    data=json.loads(projected)
    assert truncated and len(projected)<16000
    assert data['data']['candidate_ref']=='candidate-a' and data['data']['quality']['grade']=='unusable'
    assert data['data']['parameters'][-1]['omitted_items']==994
    assert len(payload['data']['parameters'])==1000


def test_projection_bounds_pathological_protected_lists():
    payload={'ok':True,'summary':'ok','data':{'candidate_ref':'candidate','warnings':['w'*10000]*1000,'planform':[{'many':'x'*10000}]*1000}}
    content,truncated=project_output(payload)
    assert truncated and len(content)<16000
    assert json.loads(content)['data']['candidate_ref']=='candidate'


def test_large_model_summary_keeps_compact_ids_and_dimensions():
    summary = {
        'geometries': [
            {'id': f'g{i}', 'name': f'Geometry {i} ' + 'x' * 200, 'type': 'Wing',
             'parent': None, 'children': [], 'origin': [0, 0, 0], 'instances': 2,
             'bbox': {'min': [-1e9] * 3, 'max': [1e9] * 3}}
            for i in range(40)
        ],
        'wing': {'id': 'g0', 'name': 'Wing', 'span': 4, 'area': 2, 'ar': 8, 'mac': .5,
                 'airfoils': [{'station': 0, 'shape': 7, 'shape_name': 'four_series',
                               'parameters': {'ThickChord': .12, 'Camber': .02}}]},
        'wings': [{'id': f'g{i}', 'name': 'Wing', 'span': 4, 'area': 2, 'ar': 8, 'mac': .5,
                   'airfoils': [{'station': 0, 'shape': 7, 'shape_name': 'four_series',
                                 'parameters': {'ThickChord': .12, 'Camber': .02}}]}
                  for i in range(20)],
        'control_surfaces': [{'geom_id': f'g{i}', 'subsurface_id': f's{i}', 'type': 3, 'name': 'Elevator'} for i in range(40)],
        'control_groups': [{'id': f'c{i}', 'name': 'Pitch', 'parameters': {'ActiveFlag': 1, 'Surf_s_0_Gain': 1}} for i in range(20)],
        'vspaero': {'Sref': 2}, 'actuator_disks': [], 'warnings': [],
    }
    payload = {'ok': True, 'summary': 'candidate', 'data': {
        'candidate_ref': 'candidate', 'snapshot_sha256': 'a' * 64,
        'model_summary': summary, 'geometries': summary['geometries'] * 20,
    }}
    content, truncated = project_output(payload)
    compact = json.loads(content)['data']['model_summary']
    assert truncated
    assert compact['geometry_count'] and compact['geometries'][0]['id'] == 'g0'
    assert compact['wing']['area'] == 2
    assert len(json.dumps(compact, ensure_ascii=False).encode()) <= 4000


def test_task_brief_uses_internal_budget_and_ignores_evaluation_controls(monkeypatch):
    from app.agent3.agent_context import task_brief

    monkeypatch.setenv('WEBVSP_EVAL_MAX_MODEL_CALLS', '1')
    monkeypatch.setenv('WEBVSP_EVAL_OUTPUT_PATHS', '["/work/required.vsp3"]')
    monkeypatch.setenv('WEBVSP_EVAL_REQUIRED_TOOLS', '["vsp_mission"]')
    task = {'status': 'active', 'objective': 'Build', 'stages': [], 'constraints': [], 'evidence_refs': [],
            'budget': {'analysis_used': 0, 'analysis_limit': 12, 'model_used': 15, 'model_limit': 20}}
    brief = json.loads(task_brief(task))
    assert brief['delivery_window'].startswith('Task budget leaves 5 model calls')
    assert {'required_outputs', 'required_tools', 'required_analyses'}.isdisjoint(brief)


def test_agent_context_does_not_filter_tools_or_inject_evaluation_requirements(monkeypatch):
    from copy import copy
    from app.agent3.agent_context import AgentContextMiddleware

    monkeypatch.setenv("WEBVSP_EVAL_MAX_MODEL_CALLS", "16")
    monkeypatch.setenv("WEBVSP_EVAL_OUTPUT_PATHS", '["/work/evtol.vsp3"]')
    monkeypatch.setenv("WEBVSP_EVAL_REQUIRED_TOOLS", '["vsp_mission","vsp_render_views"]')
    monkeypatch.setenv("WEBVSP_EVAL_REQUIRED_ANALYSES", '["blade_element"]')
    task = {"status": "active", "objective": "eVTOL", "stages": [], "constraints": [], "evidence_refs": [],
            "budget": {"model_used": 11, "model_limit": 96}}
    owner = SimpleNamespace(
        tasks=SimpleNamespace(current=lambda thread: task),
        _skills_block=lambda thread: "",
        _memory_block=lambda project: "",
        state=SimpleNamespace(hosts=None),
    )
    class Request:
        def __init__(self, **values):
            self.__dict__.update(values)
        def override(self, **values):
            result = copy(self)
            result.__dict__.update(values)
            return result
    tools = [SimpleNamespace(name=name) for name in ("vsp_mission", "calculate", "workspace_save_candidate")]
    request = Request(
        messages=[],
        tools=tools,
        system_message=None,
    )
    captured = {}
    AgentContextMiddleware(owner, SimpleNamespace(id="thread", project_id="project")).wrap_model_call(
        request, lambda value: captured.setdefault("request", value)
    )
    assert captured["request"].tools == tools
    system_text = " ".join(
        block["text"] for block in captured["request"].system_message.content_blocks
    )
    assert "required_tools" not in system_text
    assert "评测必做项" not in system_text


def test_failed_skill_load_cannot_satisfy_method_precondition():
    from app.agent3.task_middleware import EngineeringContextMiddleware
    result=ToolMessage(name='skill_load',tool_call_id='failed',content=json.dumps({'ok':False,'data':{'name':'vsp-parameters'}}),artifact={'ok':False,'data':{'name':'vsp-parameters'}})
    assert not EngineeringContextMiddleware._loaded_skill_names({'messages':[result]})


def test_successful_method_load_survives_summary_and_runtime_resume():
    from app.agent3.task_middleware import EngineeringContextMiddleware
    owner=SimpleNamespace(store=SimpleNamespace(successful_skill_names=lambda thread:{'vspaero-result-audit'}),_thread_id='thread')
    guard=EngineeringContextMiddleware(owner)
    # Empty compacted messages still retain the successful durable method load.
    assert guard._successful_skills({'messages':[]})=={'vspaero-result-audit'}
    success=ToolMessage(name='skill_load',tool_call_id='new',content='{}',artifact={'ok':True,'data':{'name':'vsp-parameters'}})
    assert 'vsp-parameters' in guard._successful_skills({'messages':[success]})
    assert 'vsp-parameters' in guard._successful_skills({'messages':[]})
