"""Exercise LangChain-native planning and HITL response through the real API."""
import json
import time
from pathlib import Path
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
        last = messages[-1]
        if not calls:
            reply = AIMessage(content="", tool_calls=[{"id":"plan1","name":"write_todos","args":{"todos":[
                {"content":"Clarify the objective", "status":"in_progress"},
                {"content":"Produce an editable candidate", "status":"pending"}]}}])
        elif isinstance(last, ToolMessage) and last.name == "write_todos" and len(calls) == 1:
            reply = AIMessage(content="请选择主要目标。",tool_calls=[{"id":"ask1","name":"ask_user","args":{
                "question":"优先哪个目标？", "options":[{"id":"range","label":"航程"},{"id":"payload","label":"载荷"}]}},
                {"id":"parallel-plan","name":"write_todos","args":{"todos":[
                    {"content":"Clarify the objective", "status":"in_progress"},
                    {"content":"Produce an editable candidate", "status":"pending"}]}}])
        elif any(isinstance(message, ToolMessage) and message.name == "ask_user" for message in messages) and not any(call["id"] == "plan2" for call in calls):
            answer = next(message for message in messages if isinstance(message, ToolMessage) and message.name == "ask_user")
            assert json.loads(answer.content)["selected"] == ["range"]
            reply = AIMessage(content="已记录航程优先。",tool_calls=[{"id":"plan2","name":"write_todos","args":{"todos":[
                {"content":"Clarify the objective", "status":"completed"},
                {"content":"Produce an editable candidate", "status":"completed"}]}}])
        else:
            reply = AIMessage(content="已完成测试计划，回答已保留。")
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
