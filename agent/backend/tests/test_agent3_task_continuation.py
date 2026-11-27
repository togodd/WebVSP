"""Native plans continue without writing mission-specific controller graphs."""
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.api.main import create_app
from app.config import Settings
from tests.test_agent3_task_runtime import wait


class BatchModel(BaseChatModel):
    @property
    def _llm_type(self): return 'continue-regression'
    def bind_tools(self, tools, **kwargs): return self
    def _generate(self, messages, **kwargs):
        calls=[c for m in messages if isinstance(m,AIMessage) for c in m.tool_calls]
        if not calls:
            reply=AIMessage(content='',tool_calls=[{'id':'todo1','name':'write_todos','args':{'todos':[{'content':'Generic stage','status':'in_progress'}]}}])
        elif any(isinstance(m,SystemMessage) and '当前持久化计划仍有未完成阶段' in str(m.content) for m in messages) and not any(c['id']=='todo2' for c in calls):
            reply=AIMessage(content='',tool_calls=[{'id':'todo2','name':'write_todos','args':{'todos':[{'content':'Generic stage','status':'completed'}]}}])
        else:
            reply=AIMessage(content='Batch result available.')
        return ChatResult(generations=[ChatGeneration(message=reply)])


def test_incomplete_plan_automatically_gets_another_native_agent_batch(tmp_path, monkeypatch):
    monkeypatch.setenv('WEBVSP_AGENT_BATCH_MODEL_CALLS', '2')
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        client.app.state.agent.a3llm_override=BatchModel()
        pid=client.post('/api/projects',json={'name':'automatic'}).json()['id']
        tid=client.post('/api/agent3/threads',json={'project_id':pid}).json()['id']
        response=client.post(f'/api/agent3/threads/{tid}/turns',json={'text':'A multi-step task'})
        assert response.status_code==202
        from app.agent3.task_state import EngineeringTaskStore
        import time
        tasks=EngineeringTaskStore(client.app.state.agent.a3store)
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            task=tasks.current(tid)
            if task and task['status']=='completed': break
            time.sleep(.02)
        assert task['status']=='completed',task
        events=client.app.state.agent.a3store.list_events(tid)
        assert len([e for e in events if e.type=='tool_call' and e.payload['tool']=='write_todos'])==2
        assert task['checkpoint']['config']['configurable']['checkpoint_id']
        answers = [e.payload['content'] for e in events if e.type == 'assistant_message']
        assert answers[-1] == 'Batch result available.', answers
        response = client.patch(f'/api/agent3/threads/{tid}/engineering-task/budget', json={
            'expected_version':task['version'], 'analysis_limit':15, 'model_limit':150})
        assert response.status_code == 200, response.text
        assert response.json()['task']['budget']['model_limit'] == 150
        # Stale form submits cannot overwrite a newer budget.
        stale = client.patch(f'/api/agent3/threads/{tid}/engineering-task/budget', json={
            'expected_version':task['version'], 'analysis_limit':16, 'model_limit':150})
        assert stale.status_code == 409
