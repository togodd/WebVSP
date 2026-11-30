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


def test_evaluation_context_warns_before_the_model_call_budget_is_exhausted(monkeypatch):
    from app.agent3.agent_context import evaluation_delivery_mode, task_brief

    monkeypatch.setenv('WEBVSP_EVAL_MAX_MODEL_CALLS', '18')
    monkeypatch.setenv('WEBVSP_EVAL_OUTPUT_PATHS', '["/work/deliverable.vsp3"]')
    monkeypatch.setenv('WEBVSP_EVAL_REQUIRED_TOOLS', '["vsp_analyze","vsp_mission"]')
    monkeypatch.setenv('WEBVSP_EVAL_REQUIRED_ANALYSES', '["wave_drag"]')
    task = {'status': 'active', 'objective': 'Build', 'stages': [], 'constraints': [], 'evidence_refs': [],
            'budget': {'analysis_used': 0, 'analysis_limit': 12, 'model_used': 15, 'model_limit': 96}}
    brief = json.loads(task_brief(task))
    assert brief['delivery_window'].startswith('Evaluation limit leaves 3 model calls')
    assert brief['required_outputs'] == ['/work/deliverable.vsp3']
    assert 'workspace_save_candidate' in brief['delivery_action']
    assert brief['required_tools'] == ['vsp_analyze', 'vsp_mission']
    assert brief['required_analyses'] == ['wave_drag']
    task['budget']['model_used'] = 14
    assert evaluation_delivery_mode(task) == 'requirements'
    deliver_brief = json.loads(task_brief(task))
    assert 'missing required_tools' in deliver_brief['delivery_action']
    task['budget']['model_used'] = 12
    assert evaluation_delivery_mode(task) is None
    task['budget']['model_used'] = 15
    assert evaluation_delivery_mode(task) == 'deliver'
    task['budget']['model_used'] = 16
    assert evaluation_delivery_mode(task) == 'save'
    task['budget']['model_used'] = 17
    assert evaluation_delivery_mode(task) == 'save'
    task['budget']['model_used'] = 18
    assert evaluation_delivery_mode(task) == 'final'
    task['budget']['model_used'] = 10
    assert 'delivery_window' not in json.loads(task_brief(task))


def test_evaluation_output_paths_are_restricted_to_workspace(monkeypatch):
    from app.agent3.agent_context import evaluation_output_paths

    monkeypatch.setenv("WEBVSP_EVAL_OUTPUT_PATHS", json.dumps([
        "/work/required.vsp3", "../escape.vsp3", 7, "/tmp/not-workspace.vsp3",
    ]))
    assert evaluation_output_paths() == ["/work/required.vsp3"]


def test_evaluation_requirements_track_success_and_required_analyses(monkeypatch):
    from app.agent3.agent_context import evaluation_missing_requirements

    monkeypatch.setenv("WEBVSP_EVAL_REQUIRED_TOOLS", '["vsp_analyze","vsp_mission","vsp_render_views"]')
    monkeypatch.setenv("WEBVSP_EVAL_REQUIRED_ANALYSES", '["blade_element","wave_drag"]')
    messages = [
        ToolMessage(
            name="vsp_analyze", tool_call_id="ok", content="{}",
            artifact={"ok": True, "tool": "vsp_analyze", "data": {"batch": [
                {"analysis": "blade_element"},
            ]}},
        ),
        ToolMessage(
            name="vsp_mission", tool_call_id="failed", content="{}", status="error",
            artifact={"ok": False, "tool": "vsp_mission"},
        ),
    ]
    assert evaluation_missing_requirements(messages) == {
        "tools": ["vsp_mission", "vsp_render_views"],
        "analyses": ["wave_drag"],
    }


def test_requirements_window_hides_optional_tools_until_the_workflow_is_complete(monkeypatch):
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
    messages = [
        ToolMessage(name="vsp_render_views", tool_call_id="render", content="{}",
                    artifact={"ok": True, "tool": "vsp_render_views", "data": {}}),
        ToolMessage(name="vsp_analyze", tool_call_id="analysis", content="{}",
                    artifact={"ok": True, "tool": "vsp_analyze", "data": {"analysis": "blade_element"}}),
    ]
    request = Request(
        messages=messages,
        tools=[SimpleNamespace(name=name) for name in ("vsp_mission", "calculate", "workspace_save_candidate")],
        system_message=None,
    )
    captured = {}
    AgentContextMiddleware(owner, SimpleNamespace(id="thread", project_id="project")).wrap_model_call(
        request, lambda value: captured.setdefault("request", value)
    )
    assert [tool.name for tool in captured["request"].tools] == ["vsp_mission"]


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
