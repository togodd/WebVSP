import json
from types import SimpleNamespace

from langchain_core.messages import HumanMessage, ToolMessage

from app.agent3.tool_disclosure import ToolDisclosureMiddleware
from app.agent3.tool_output import project_output


class Request(SimpleNamespace):
    def override(self, **kwargs):
        return Request(**{**vars(self), **kwargs})


def test_simple_numeric_task_hides_cad_but_explicit_discovery_recovers_it():
    names = ['calculate','skill_load','capability_find','tool_group_activate','design_candidate_create','python_run','atmosphere']
    request = Request(messages=[HumanMessage(content='估算失速翼载')], tools=[SimpleNamespace(name=n) for n in names])
    handler = lambda r:[t.name for t in r.tools]
    middleware = ToolDisclosureMiddleware()
    assert middleware.wrap_model_call(request,handler) == names[:4]+['atmosphere']
    discovered = ToolMessage(content=json.dumps({'ok':True,'data':{'tools':[{'name':'design_candidate_create'}]}}),name='capability_find',tool_call_id='find')
    request.messages.append(discovered)
    assert 'design_candidate_create' in middleware.wrap_model_call(request,handler)
    assert 'python_run' not in middleware.wrap_model_call(request,handler)


def test_prohibited_operations_do_not_activate_groups_but_requested_save_does():
    names=['calculate','constraint_analysis','design_new_base','workspace_save_candidate','python_run']
    request=Request(messages=[HumanMessage(content='估算失速翼载，不建模，不调用Python。')], tools=[SimpleNamespace(name=n) for n in names])
    apply=lambda r:[t.name for t in r.tools]
    assert ToolDisclosureMiddleware().wrap_model_call(request,apply)==names[:2]
    request.messages=[HumanMessage(content='创建飞翼，不运行Python；保存为wing.vsp3。')]
    assert 'design_new_base' in ToolDisclosureMiddleware().wrap_model_call(request,apply)
    assert 'workspace_save_candidate' in ToolDisclosureMiddleware().wrap_model_call(request,apply)


def test_isolated_creation_and_save_do_not_offer_live_apply_or_python():
    names=['design_new_base','workspace_save_candidate','design_candidate_apply','python_run']
    request=Request(messages=[HumanMessage(content='创建飞翼，保存文件，不替换实时模型，不运行Python。')],tools=[SimpleNamespace(name=n) for n in names])
    offered=lambda r:[t.name for t in r.tools]
    middleware=ToolDisclosureMiddleware()
    assert middleware.wrap_model_call(request,offered)==names[:2]
    request.messages=[HumanMessage(content='应用候选并运行Python检查。')]
    assert set(names[2:])<=set(middleware.wrap_model_call(request,offered))
    request.messages=[HumanMessage(content='创建飞翼'),ToolMessage(name='tool_group_activate',tool_call_id='discovery',content=json.dumps({'ok':True,'data':{'group':'workspace_ops'}}))]
    assert 'python_run' in middleware.wrap_model_call(request,offered)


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
