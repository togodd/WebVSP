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
