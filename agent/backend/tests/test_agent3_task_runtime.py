"""Exercise LangChain-native planning and HITL response through the real API."""
from tests.agent3_helpers import platform_calls
import json
import time
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.api.main import create_app
from app.config import Settings


class PlanningQuestionModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "plan-question-response"

    def bind_tools(self, tools: Any, **kwargs):
        return self

    def _generate(self, messages, **kwargs):
        calls = [call for message in messages if isinstance(message, AIMessage) for call in message.tool_calls]
        context = next((m for m in reversed(messages) if isinstance(m, ToolMessage) and m.tool_call_id == 'context'), None)
        stages = [{"content":"Clarify the objective", "status":"in_progress"},
                  {"content":"Produce an editable candidate", "status":"pending"}]
        def update(call_id, completed=False):
            task=json.loads(context.content)['data']['task']
            return {"id":call_id,"name":'task_update',"args":{'action': 'update', 'task_id': task['id'], 'stages': [{**stage, 'status': 'completed'} for stage in stages] if completed else stages}}
        if not context:
            reply=AIMessage(content='',tool_calls=platform_calls([{"id":"context","name":'task_update',"args":{'action': 'get'}}]))
        elif not any(c['id']=='plan1' for c in calls):
            reply=AIMessage(content='',tool_calls=platform_calls([update('plan1')]))
        elif not any(c['id']=='ask1' for c in calls):
            reply=AIMessage(content='请选择主要目标。',tool_calls=platform_calls([
                {"id":"ask1","name":"ask_user","args":{"question":"优先哪个目标？","options":[
                    {"id":"range","label":"航程"},{"id":"payload","label":"载荷"}]}}, update('parallel-plan')]))
        elif any(isinstance(m,ToolMessage) and m.name=='ask_user' for m in messages) and not any(c['id']=='plan2' for c in calls):
            answer=next(m for m in messages if isinstance(m,ToolMessage) and m.name=='ask_user')
            assert json.loads(answer.content)['selected']==['range']
            reply=AIMessage(content='已记录航程优先。',tool_calls=platform_calls([update('plan2',True)]))
        else:
            reply=AIMessage(content='已完成测试计划，回答已保留。')
        return ChatResult(generations=[ChatGeneration(message=reply)])


def wait(client, tid, kind, after=0):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        events = client.get(f"/api/agent3/threads/{tid}").json()["events"]
        result = next((event for event in events if event["seq"] > after and event["type"] == kind), None)
        if result:
            return result
        time.sleep(.02)
    raise AssertionError(events)


def test_unclaimed_answer_retries_do_not_duplicate_events_or_rebind(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        state.a3llm_override = PlanningQuestionModel()
        pid = client.post('/api/projects', json={'name': 'answer retry'}).json()['id']
        tid = client.post('/api/agent3/threads', json={'project_id': pid}).json()['id']
        run = client.post(f'/api/agent3/threads/{tid}/turns', json={'text': '设计并优化一个构型'}).json()['run']
        question = wait(client, tid, 'question_requested')['payload']
        submitted = []
        # Stall the worker between the durable acceptance and its claim, so this
        # exercises the pending retry window rather than an already claimed answer.
        monkeypatch.setattr(state.a3runs.queue, 'submit', lambda *args: submitted.append(args))
        path = f"/api/agent3/questions/{question['question_id']}/answer"
        first_session = 'a' * 36
        # A failed publication must roll back both the answer and its browser binding.
        from app.agent3.task_state import EngineeringTaskStore

        tasks = EngineeringTaskStore(state.a3store)
        original_append = state.a3store._append_event

        def fail_event(connection, thread, kind, payload, run_id):
            if kind == 'question_answered':
                raise OSError('event store failed')
            return original_append(connection, thread, kind, payload, run_id)

        import pytest

        with monkeypatch.context() as patch:
            patch.setattr(state.a3store, '_append_event', fail_event)
            with pytest.raises(OSError, match='event store failed'):
                client.post(path, json={'selected': ['range'], 'browser_session_id': first_session})
        assert tasks.get_question(question['question_id'])['status'] == 'pending'
        assert state.a3store.run_host(run['id']) is None
        assert not submitted
        first = client.post(path, json={'selected': ['range'], 'browser_session_id': first_session})
        assert first.status_code == 202
        with ThreadPoolExecutor(max_workers=3) as workers:
            replies = list(workers.map(lambda n: client.post(path, json={
                'selected': ['range'], 'browser_session_id': str(n) * 36}), range(3)))
        assert all(reply.status_code == 202 and reply.json() == first.json() for reply in replies)
        assert client.post(path, json={'selected': ['payload'], 'browser_session_id': 'b' * 36}).status_code == 409
        events = client.get(f'/api/agent3/threads/{tid}').json()['events']
        answers = [event for event in events if event['type'] == 'question_answered']
        assert len(answers) == 1
        assert answers[0]['run_id'] == run['id']
        assert state.a3store.run_host(run['id']) == first_session
        assert submitted, 'Retries should leave a way to queue an unclaimed durable answer'
        assert len(tasks.claim_answers(run['id'])) == 1
        assert tasks.claim_answers(run['id']) == []


def test_native_todos_and_question_resume_are_durable(tmp_path):
    settings = Settings(tmp_path).ensure()
    with TestClient(create_app(settings)) as client:
        client.app.state.agent.a3llm_override = PlanningQuestionModel()
        pid = client.post('/api/projects',json={"name":"task"}).json()["id"]
        tid = client.post('/api/agent3/threads',json={"project_id":pid}).json()["id"]
        client.post(f'/api/agent3/threads/{tid}/turns',json={"text":"设计并优化一个构型"})
        event = wait(client, tid, "question_requested")
        qid = event["payload"]["question_id"]
        task = client.get(f'/api/agent3/threads/{tid}/engineering-task').json()["task"]
        assert task["status"] == "waiting_question"
        assert task["stages"][0]["content"] == "Clarify the objective"
        budget_url = f'/api/agent3/threads/{tid}/engineering-task/budget'
        budget = client.patch(budget_url, json={"analysis_limit": 13, "model_limit": 500, "expected_version": task["version"]})
        assert budget.status_code == 409 and "pending question" in budget.text
        unchanged = client.get(f'/api/agent3/threads/{tid}/engineering-task').json()["task"]
        assert unchanged["version"] == task["version"] and unchanged["budget"] == task["budget"]
    # Reopening the same DB also reopens LangChain's native SQLite checkpointer.
    with TestClient(create_app(settings)) as client:
        client.app.state.agent.a3llm_override = PlanningQuestionModel()
        response = client.post(f'/api/agent3/questions/{qid}/answer',json={"selected":["range"]})
        assert response.status_code == 202, response.text
        wait(client, tid, "run_state", after=event["seq"])
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            task = client.get(f'/api/agent3/threads/{tid}/engineering-task').json()["task"]
            if task["status"] == "completed":
                break
            time.sleep(.02)
        assert task["status"] == "completed", task
        events = client.get(f'/api/agent3/threads/{tid}').json()["events"]
        assert any(event["type"] == "question_answered" for event in events)
        assert not any(event["type"] == "error" for event in events), events
        # Identical answer retries are acknowledged without a second resume.
        repeat = client.post(f'/api/agent3/questions/{qid}/answer',json={"selected":["range"]})
        assert repeat.status_code == 202, repeat.text
