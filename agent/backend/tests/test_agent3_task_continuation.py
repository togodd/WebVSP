from tests.agent3_helpers import platform_calls
"""Native plans continue without writing mission-specific controller graphs."""
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.api.main import create_app
from app.config import Settings


class BatchModel(BaseChatModel):
    @property
    def _llm_type(self): return 'continue-regression'
    def bind_tools(self, tools, **kwargs): return self
    def _generate(self, messages, **kwargs):
        calls=[c for m in messages if isinstance(m,AIMessage) for c in m.tool_calls]
        current=next((m for m in reversed(messages) if isinstance(m,ToolMessage) and m.name=='task_update'),None)
        if not current:
            reply=AIMessage(content='',tool_calls=platform_calls([{'id':'context','name':'task_update','args':{'action': 'get'}}]))
        elif not any(c['id']=='todo1' for c in calls):
            import json
            task=json.loads(current.content)['data']['task']
            reply=AIMessage(content='',tool_calls=platform_calls([{'id':'todo1','name':'task_update','args':{'action': 'update', 'task_id': task['id'], 'stages': [{'content': 'Generic stage', 'status': 'in_progress'}]}}]))
        elif any(isinstance(m,SystemMessage) and 'The durable plan has unfinished stages' in str(m.content) for m in messages) and not any(c['id']=='todo2' for c in calls):
            import json
            task=json.loads(current.content)['data']['task']
            reply=AIMessage(content='',tool_calls=platform_calls([{'id':'todo2','name':'task_update','args':{'action': 'update', 'task_id': task['id'], 'stages': [{'content': 'Generic stage', 'status': 'completed'}]}}]))
        else:
            reply=AIMessage(content='Batch result available.')
        return ChatResult(generations=[ChatGeneration(message=reply)])


class EndlessPlanModel(BatchModel):
    def _generate(self, messages, **kwargs):
        if not any(isinstance(m, ToolMessage) and m.tool_call_id == 'todo1' for m in messages):
            return super()._generate(messages, **kwargs)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="Still incomplete."))])


def test_exhausted_batches_suspend_run_and_allow_one_new_owner(tmp_path):
    import time
    from app.agent3.task_state import EngineeringTaskStore

    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        state.a3llm_override = EndlessPlanModel()
        pid = client.post('/api/projects', json={'name': 'pause'}).json()['id']
        tid = client.post('/api/agent3/threads', json={'project_id': pid}).json()['id']
        tasks=EngineeringTaskStore(state.a3store)
        task=tasks.ensure_task(tid,pid,'Work')
        tasks.update(task['id'],budget={'model_limit':8})
        run = client.post(f'/api/agent3/threads/{tid}/turns', json={'text': 'Work'}).json()['run']['id']
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and state.a3store.get_run(run).status != 'cancelled':
            time.sleep(.02)
        task = EngineeringTaskStore(state.a3store).current(tid)
        assert task['status'] == state.a3store.get_thread(tid).status == 'paused'
        assert task['checkpoint']['config']['configurable']['checkpoint_id']
        assert state.a3store.get_run(run).finished_at
        events = state.a3store.list_events(tid)
        assert sum(e.type == 'checkpoint_saved' for e in events) >= 1
        assert sum(e.type == 'run_state' and e.payload.get('status') == 'paused' for e in events) == 1
        submitted = []
        state.a3runs.submit = lambda *args: submitted.append(args)
        assert client.post(f'/api/agent3/threads/{tid}/resume').status_code == 202
        assert client.post(f'/api/agent3/threads/{tid}/resume').status_code == 409
        assert len(submitted) == 1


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
        assert len([e for e in events if e.type=='tool_call' and e.payload['tool']=='task_update'])==2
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
