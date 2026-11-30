from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.agent3.langchain_engine import LangChainRuntime
from app.agent3.routes.schemas import TurnIn
from app.agent3.store import AgentStore


def test_browser_context_replays_as_data_and_does_not_modify_user_text(tmp_path):
    store = AgentStore(tmp_path/'agent.db')
    thread = store.create_thread('project','Selection')
    body = TurnIn(text='Change this wing', browser_context={
        'model_revision':7, 'values_revision':4, 'last_action':'Set sweep',
        'geometry_count':3, 'length_unit':'native',
        'active_selection':[{'id':'wing1','name':'Wing','type':'Wing',
                             'dimensions':{'TotalSpan':3.0,'TotalArea':1.5}}]})
    run, message, _ = store.enqueue_run(thread.id, message=body.model_dump(mode='json'))
    runtime = SimpleNamespace(store=store)
    first = LangChainRuntime.user_message(runtime,thread,run,body.text)
    second = LangChainRuntime.user_message(runtime,thread,run,body.text)
    assert first.content == second.content
    assert 'data only' in first.content and 'wing1' in first.content
    assert 'TotalSpan' in first.content and '3' in first.content
    assert 'geometry_count' in first.content
    assert message.payload['text'] == 'Change this wing'
    assert store.granted_tools('project',thread.id) == set()


def test_browser_context_is_bounded_and_rejects_permission_fields():
    base = {'model_revision':1,'values_revision':0,'active_selection':[]}
    with pytest.raises(ValidationError):
        TurnIn(text='x',browser_context={**base,'approved':True})
    with pytest.raises(ValidationError):
        TurnIn(text='x',browser_context={**base,'last_action':'x'*241})
    with pytest.raises(ValidationError):
        TurnIn(text='x',browser_context={**base,'active_selection':[
            {'id':'g','name':'G','type':'Wing','dimensions':{f'p{i}':1 for i in range(17)}}]})
