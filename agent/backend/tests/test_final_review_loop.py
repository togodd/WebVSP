from tests.agent3_helpers import platform_calls
"""Final draft repair runs through create_agent/checkpoint/API, without a provider."""
import time
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.api.main import create_app
from app.config import Settings
from tests.test_agent3_save_guard import ScriptedModel


def execute(tmp_path, replies):
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state=client.app.state.agent
        model=state.a3llm_override=ScriptedModel(replies=replies)
        pid=client.post('/api/projects',json={'name':'final review'}).json()['id']
        tid=client.post('/api/agent3/threads',json={'project_id':pid}).json()['id']
        rid=client.post(f'/api/agent3/threads/{tid}/turns',json={'text':'核对并给出翼载。'}).json()['run']['id']
        deadline=time.monotonic()+8
        while time.monotonic()<deadline and state.a3store.get_run(rid).status in {'queued','running'}:
            time.sleep(.02)
        events=state.a3store.list_events(tid)
        run=state.a3store.get_run(rid)
        assert run.status=='done',run.error
        from app.agent3.task_state import EngineeringTaskStore
        task=EngineeringTaskStore(state.a3store).current(tid)
        return events,model,task


def test_bad_draft_is_private_and_one_clean_repair_is_published(tmp_path):
    bad='翼载91.64 N/m² = 934 Pa。'
    good='翼载91.64 N/m² = 91.64 Pa。'
    events,model,task=execute(tmp_path,[AIMessage(content=bad),AIMessage(content=good)])
    answers=[e.payload['content'] for e in events if e.type=='assistant_message']
    assert answers==[good]
    assert len(model.requests)==task['budget']['model_used']==2
    assert sum(e.type=='verification_warning' and e.payload.get('reason')=='final_repair_requested' for e in events)==1
    assert bad in str(model.requests[1])


def test_repeated_error_is_published_with_explicit_warning_without_third_call(tmp_path):
    bad='翼载91.64 N/m² = 934 Pa。'
    events,model,_=execute(tmp_path,[AIMessage(content=bad),AIMessage(content=bad)])
    answers=[e.payload['content'] for e in events if e.type=='assistant_message']
    assert len(answers)==1 and 'Verification:' in answers[0]
    assert len(model.requests)==2


def test_repair_cannot_dispatch_tools_or_write_memory(tmp_path):
    bad='已保存到 a.vsp3。'
    events,model,task=execute(tmp_path,[AIMessage(content=bad),AIMessage(content='',tool_calls=platform_calls([{
        'id':'forbidden','name':'knowledge','args':{'action': 'memory_propose', 'text': 'bogus'}}]))])
    assert len(model.requests)==2
    assert not any(e.type in {'tool_call','approval_requested','tool_result'} for e in events)
    assert task['budget']['tool_used']==0
    answers=[e.payload['content'] for e in events if e.type=='assistant_message']
    assert len(answers)==1 and 'Verification:' in answers[0]


def test_evaluation_environment_cannot_rewrite_the_internal_repair_budget(tmp_path, monkeypatch):
    monkeypatch.setenv('WEBVSP_EVAL_MAX_MODEL_CALLS', '1')
    bad='翼载91.64 N/m² = 934 Pa。'
    good='翼载91.64 N/m² = 91.64 Pa。'
    events,model,task=execute(tmp_path,[AIMessage(content=bad),AIMessage(content=good)])
    answers=[e.payload['content'] for e in events if e.type=='assistant_message']
    assert len(model.requests)==task['budget']['model_used']==2
    assert answers==[good]
    assert not any(e.type=='verification_warning' and e.payload.get('reason')=='final_repair_skipped' for e in events)


def test_coefficient_ratio_review_keeps_distinct_design_points_separate():
    from app.agent3.final_verify import review_final_answer
    results=[{'tool':'calculate','ok':True,'data':{'assigned':{'CL_min_area':.32256,'CD_min_area':.034139817,'CL_d':.211,'CD_d':.03173}}}]
    bad='最小面积处巡航升力系数 CL_cruise = W/(qS) = **0.323**；升阻比 L/D = **6.65**'
    assert [r.code for r in review_final_answer(bad,results)]==['COEFFICIENT_RATIO']
    for separator in ('，','；',';'):
        assert [r.code for r in review_final_answer(f'CL=0.323{separator}L/D=6.65',results)]==['COEFFICIENT_RATIO']
    assert review_final_answer('CL_cruise = 0.323；L/D = 9.45',results)==[]
    assert review_final_answer('另一个设计点 CL=0.211，L/D=6.65',results)==[]
    assert review_final_answer('错误示例 CL=0.323，L/D=6.65',results)==[]
    # Same CL at multiple drag conditions is not an unambiguous contradiction.
    results[0]['data']['assigned'].update(CL_other=.323,CD_other=.0486)
    assert review_final_answer(bad,results)==[]
