"""The LangChain engine runs the agent, carries approvals and writes its events."""
from __future__ import annotations
from tests.agent3_helpers import platform_calls

import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent3.langchain_engine import LangChainRuntime
from app.api.main import create_app
from app.config import Settings


class ToolThenAnswer(BaseChatModel):
    """Calls memory.propose once, then answers from the tool result."""

    tool_name: str = "memory_propose"

    @property
    def _llm_type(self) -> str:
        return "tool-then-answer"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        saw_tool = any(isinstance(message, ToolMessage) for message in messages)
        if saw_tool:
            reply = AIMessage(content="记住了：优先电动。")
        else:
            reply = AIMessage(content="", tool_calls=platform_calls([{
                "name": self.tool_name,
                "args": {"text": "优先电动", "kind": "preference"},
                "id": "call_test_1",
            }]))
        return ChatResult(generations=[ChatGeneration(message=reply)])


def _client(model: BaseChatModel) -> TestClient:
    client = TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))
    state = client.app.state.agent
    state.a3llm_override = model
    return client


def _thread(client: TestClient) -> tuple[str, str]:
    pid = client.post("/api/projects", json={"name": "lc"}).json()["id"]
    thread = client.post("/api/agent3/threads", json={"project_id": pid}).json()
    return pid, thread["id"]


def test_payment_failure_is_terminal_without_retries_or_upstream_text(monkeypatch):
    import httpx
    from openai import APIStatusError

    attempts = []
    secret = 'private upstream message and billing URL'

    class PaymentRequired(ToolThenAnswer):
        def _generate(self, messages, **kwargs):
            attempts.append(1)
            response = httpx.Response(402, request=httpx.Request('POST', 'https://provider.test/v1'))
            raise APIStatusError(secret, response=response, body={'error': secret})

    monkeypatch.setenv('WEBVSP_AGENT_TRACE_AUDIT', '1')
    with _client(PaymentRequired()) as client:
        state = client.app.state.agent
        _, tid = _thread(client)
        run = state.a3store.create_run(tid)
        LangChainRuntime(state, state.a3store).run_turn(state.a3store.get_thread(tid), run, '只读检查模型。')
        persisted = client.get(f'/api/agent3/runs/{run.id}').json()
        trace = client.get(f'/api/agent3/threads/{tid}').json()['events']
        audit = client.get(f'/api/agent3/runs/{run.id}/audit').json()['items']
        failure, = [event['payload'] for event in trace if event['type'] == 'error']
        assert persisted['status'] == 'failed' and len(attempts) == 1
        assert failure['code'] == 'PROVIDER_PAYMENT_REQUIRED' and failure['provider_http_status'] == 402
        assert failure['message'] == persisted['error']
        assert not any(event['type'] in {'tool_call', 'assistant_message'} for event in trace)
        assert [item['metadata']['http_status'] for item in audit if item['kind'] == 'model_finished'] == [402]
        assert secret not in repr((persisted, trace, audit))


def test_langchain_engine_records_tool_call_and_approval(monkeypatch):
    with _client(ToolThenAnswer()) as client:
        state = client.app.state.agent
        monkeypatch.setattr(LangChainRuntime, "_to_langchain_model", lambda self, state=None: self.state.a3llm_override, raising=False)
        pid, tid = _thread(client)
        run = state.a3store.create_run(tid)
        runtime = LangChainRuntime(state, state.a3store)
        runtime.run_turn(state.a3store.get_thread(tid), run, "记住我偏好电动")
        events = state.a3store.list_events(tid)
        kinds = [event.type for event in events]
        assert "tool_call" in kinds
        assert "approval_requested" in kinds
        assert state.a3store.get_thread(tid).status == "waiting_approval"


def test_langchain_engine_approval_writes_through(monkeypatch):
    with _client(ToolThenAnswer()) as client:
        state = client.app.state.agent
        monkeypatch.setattr(LangChainRuntime, "_to_langchain_model", lambda self, state=None: self.state.a3llm_override, raising=False)
        pid, tid = _thread(client)
        run = state.a3store.create_run(tid)
        runtime = LangChainRuntime(state, state.a3store)
        thread = state.a3store.get_thread(tid)
        runtime.run_turn(thread, run, "记住我偏好电动")
        approval = next(event for event in state.a3store.list_events(tid)
                        if event.type == "approval_requested")
        assert runtime.resume(state.a3store.get_approval(approval.payload["approval_id"]), True)
        time.sleep(0.2)
        memory = client.get("/api/agent3/memory", params={"project_id": pid}).json()
        assert memory and memory[0]["status"] == "proposed"
        assert state.a3store.get_thread(tid).status == "idle"
        events = state.a3store.list_events(tid)
        call = next(event for event in events if event.type == "tool_call")
        result = next(event for event in events if event.type == "tool_result")
        assert result.payload["call_id"] == call.payload["call_id"] == "call_test_1"
        assert result.payload["ok"] is True


def test_reused_tool_call_ids_are_made_unique_before_dispatch():
    class DuplicateIds(ToolThenAnswer):
        def _generate(self, messages, **kwargs):
            if any(isinstance(message, ToolMessage) for message in messages):
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="done"))])
            calls = [{"name": "calculate", "args": {"expression": "1+1"}, "id": "call_same"},
                     {"name": "calculate", "args": {"expression": "2+2"}, "id": "call_same"}]
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=platform_calls(calls)))])

    with _client(DuplicateIds()) as client:
        state = client.app.state.agent
        _, tid = _thread(client)
        run = state.a3store.create_run(tid)
        LangChainRuntime(state, state.a3store).run_turn(state.a3store.get_thread(tid), run, "Calculate twice.")
        events = state.a3store.list_events(tid)
        calls = [event.payload["call_id"] for event in events if event.type == "tool_call"]
        results = [event.payload for event in events if event.type == "tool_result"]
        assert len(calls) == 2 and len(set(calls)) == 2
        assert sorted(item["call_id"] for item in results) == sorted(calls)
        assert all(item["ok"] is True for item in results)


def test_approval_returns_before_a_slow_turn_finishes():
    class SlowAfterTool(ToolThenAnswer):
        def _generate(self, messages, **kwargs):
            if any(isinstance(message, ToolMessage) for message in messages):
                time.sleep(3)
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="done"))])
            return super()._generate(messages, **kwargs)

    with _client(SlowAfterTool()) as client:
        state = client.app.state.agent
        pid, tid = _thread(client)
        run = state.a3store.create_run(tid)
        LangChainRuntime(state, state.a3store).run_turn(state.a3store.get_thread(tid), run, "记住我偏好电动")
        approval = next(event for event in state.a3store.list_events(tid) if event.type == "approval_requested")
        started = time.monotonic()
        decided = client.post(f"/api/agent3/approvals/{approval.payload['approval_id']}", json={"approved": True})
        assert decided.status_code == 200
        assert decided.json()["status"] == "accepted"
        assert time.monotonic() - started < 2.8
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not client.get("/api/agent3/memory", params={"project_id": pid}).json():
            time.sleep(.2)
        assert client.get("/api/agent3/memory", params={"project_id": pid}).json()


def test_stop_expires_pending_approval_before_it_can_write_or_grant():
    with _client(ToolThenAnswer()) as client:
        state = client.app.state.agent
        pid, tid = _thread(client)
        run = state.a3store.create_run(tid)
        runtime = LangChainRuntime(state, state.a3store)
        runtime.run_turn(state.a3store.get_thread(tid), run, "记住我偏好电动")
        requested = next(event for event in state.a3store.list_events(tid) if event.type == "approval_requested")
        approval_id = requested.payload["approval_id"]
        assert client.post(f"/api/agent3/threads/{tid}/stop").json()["cancelled"] == [run.id]
        assert state.a3store.get_run(run.id).status == "cancelled"
        assert state.a3store.get_approval(approval_id).status == "expired"
        decide = client.post(f"/api/agent3/approvals/{approval_id}", json={"approved": True, "scope": "project"})
        assert decide.status_code == 409
        assert client.get("/api/agent3/memory", params={"project_id": pid}).json() == []
        assert state.a3store.list_grants(pid) == []
        assert state.a3store.get_thread(tid).status == "paused"


def test_parallel_approval_replay_does_not_duplicate_pending_cards():
    class TwoApprovals(ToolThenAnswer):
        def _generate(self, messages, **kwargs):
            if any(isinstance(message, ToolMessage) for message in messages):
                return super()._generate(messages, **kwargs)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content='', tool_calls=platform_calls([
                {'name': 'memory_propose', 'id': f'proposal_{n}', 'args': {'text': f'Preference {n}', 'kind': 'preference'}} for n in range(2)
            ])))])

    with _client(TwoApprovals()) as client:
        state = client.app.state.agent
        pid, tid = _thread(client)
        run = state.a3store.create_run(tid)
        LangChainRuntime(state, state.a3store).run_turn(state.a3store.get_thread(tid), run, 'Remember two facts')
        approvals = [event.payload['approval_id'] for event in state.a3store.list_events(tid) if event.type == 'approval_requested']
        assert len(approvals) == 2
        for approval in approvals:
            assert client.post(f'/api/agent3/approvals/{approval}', json={'approved': True}).status_code == 200
        assert len([event for event in state.a3store.list_events(tid) if event.type == 'approval_requested']) == 2
        assert len(client.get('/api/agent3/memory', params={'project_id': pid}).json()) == 2


def test_native_agent_stops_after_repeated_no_progress_without_using_the_batch_cap(monkeypatch):
    from app.agent3.models import ToolResult, ToolSpec
    from app.agent3.tools import Registry

    class StuckModel(ToolThenAnswer):
        def _generate(self, messages, **kwargs):
            if not any(isinstance(message, ToolMessage) and message.name == "knowledge" for message in messages):
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content='', tool_calls=platform_calls([{
                    'name': 'skill_load', 'id': 'load-method', 'args': {'name': 'openvsp-native-modeling'},
                }])))])
            attempts = sum(isinstance(message, ToolMessage) and message.name == "vsp_design"
                           for message in messages)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content='', tool_calls=platform_calls([{
                'name': 'design_candidate_create', 'id': f'failed_{attempts}', 'args': {'base_ref': 'same'},
            }])))])

    dispatched = []
    def registry_factory(runtime, project_id):
        registry = Registry()
        def fail(args):
            dispatched.append(args)
            return ToolResult(call_id='', ok=False, error='cannot fit panel', data={'code': 'BUILD_FAILED'})
        registry.register(ToolSpec(name='design_candidate_create', family='design', effect='artifact', description='Build'), fail)
        registry.register(ToolSpec(name='skill.load', family='skill', effect='read', description='Load method'),
                          lambda args: ToolResult(call_id='', ok=True, summary='loaded',
                                                  data={'name': 'openvsp-native-modeling'}))
        return registry

    monkeypatch.setattr('app.agent3.tools_impl.build_registry', registry_factory)
    with _client(StuckModel()) as client:
        pid, tid = _thread(client)
        state = client.app.state.agent
        run = state.a3store.create_run(tid)
        runtime = LangChainRuntime(state, state.a3store)
        runtime.run_turn(state.a3store.get_thread(tid), run, 'Try a candidate')
        events = state.a3store.list_events(tid)
        assert len(dispatched) == 2
        assert runtime._tool_progress['design_candidate_create'] == {'attempted': 4, 'dispatched': 2, 'succeeded': 0, 'no_progress': 4}
        assert any(event.type == 'assistant_message' and 'no new evidence' in event.payload['content'] for event in events)
        assert state.a3store.get_run(run.id).status == 'cancelled'
        assert state.a3store.get_thread(tid).status == 'paused'


def test_closing_one_run_closes_its_underlying_transport_only():
    from types import SimpleNamespace
    import httpx
    from app.agent3.langchain_engine import _CancelTransport, _register_client, cancel_run

    class TrackTransport(httpx.BaseTransport):
        closed = False
        def close(self):
            self.closed = True

    state = SimpleNamespace()
    first, second = TrackTransport(), TrackTransport()
    _register_client(state, httpx.Client(transport=_CancelTransport(first, None)), 'first')
    _register_client(state, httpx.Client(transport=_CancelTransport(second, None)), 'second')
    assert cancel_run(state, 'first') and first.closed and not second.closed
    assert not cancel_run(state, 'first')
    assert cancel_run(state, 'second') and second.closed


def test_the_engine_is_always_langchain(monkeypatch):
    with _client(ToolThenAnswer()) as client:
        state = client.app.state.agent
        monkeypatch.setattr(LangChainRuntime, "_to_langchain_model", lambda self, state=None: self.state.a3llm_override, raising=False)
        pid, tid = _thread(client)
        runtime = state.a3runs.runtime_factory(tid)
        assert isinstance(runtime, LangChainRuntime)
