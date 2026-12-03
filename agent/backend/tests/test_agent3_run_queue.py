"""A run must be durable before publishing and claimed by exactly one worker."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.agent3.runs import RunQueue, RunService
from app.agent3.store import AgentStore
from app.api.main import create_app
from app.config import Settings


def test_watchdog_handles_real_datetimes_and_ignores_human_waits(tmp_path):
    from datetime import timedelta
    from app.agent3.models import utcnow
    from app.agent3.runtime import Runtime

    store = AgentStore(tmp_path / 'watch.db')
    state = SimpleNamespace()
    service = RunService(lambda thread_id: Runtime(state, store), store)
    try:
        now = utcnow()
        rows = {}
        for name, age, phase in [('recent', 30, 'running'), ('stale', 800, 'running'), ('waiting', 9000, 'waiting_approval')]:
            thread = store.create_thread('project', name)
            run, _, _ = store.enqueue_run(thread.id, message={'text': name})
            assert store.claim_queued_run(thread.id, run.id)
            store.mark_execution_phase(thread.id, run.id, phase)
            with store._connect(load_vec=False) as connection:
                connection.execute('UPDATE a3_runs SET started_at=? WHERE id=?', ((now-timedelta(seconds=age)).isoformat(), run.id))
                connection.execute('UPDATE a3_events SET created_at=? WHERE run_id=?', ((now-timedelta(seconds=age)).isoformat(), run.id))
            rows[name] = (thread.id, run.id)
        stale_t, stale_r = rows['stale']
        active_token = Runtime(state, store)._cancel_token(stale_r)
        service._reap_stale(now)
        assert store.get_run(stale_r).status == 'failed'
        assert store.get_thread(stale_t).status == 'paused'
        assert active_token.is_set() and stale_r not in state.a3cancel
        assert not store.mark_execution_phase(stale_t, stale_r, 'running')
        for name in ('recent', 'waiting'):
            tid, rid = rows[name]
            assert store.get_run(rid).status == 'running'
            assert rid not in state.a3cancel
    finally:
        service.queue.stop()


def test_several_runs_progress_even_when_one_blocks():
    seen: list[str] = []
    release = threading.Event()

    def worker(thread_id: str, run_id: str) -> None:
        if run_id == "slow":
            release.wait(10)          # stands in for a stuck browser call
        seen.append(run_id)

    queue = RunQueue(worker)
    queue.start()
    try:
        queue.submit("t1", "slow")
        time.sleep(0.2)
        for index in range(3):
            queue.submit(f"t{index + 2}", f"fast{index}")
        deadline = time.time() + 5
        while time.time() < deadline and len(seen) < 3:
            time.sleep(0.05)
        # The three later runs finished while the slow one was still blocked.
        assert sorted(seen) == ["fast0", "fast1", "fast2"]
    finally:
        release.set()
        queue.stop()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        pid = client.post("/api/projects", json={"name": "queue"}).json()["id"]
        tid = client.post("/api/agent3/threads", json={"project_id": pid}).json()["id"]
        published = []

        def submit(thread_id, run_id):
            # Separate connections must already see the whole transaction on publish.
            assert state.a3store.get_run(run_id).status == "queued"
            assert state.a3store.get_thread(thread_id).status == "queued"
            assert any(e.run_id == run_id for e in state.a3store.list_events(thread_id))
            published.append((thread_id, run_id))

        monkeypatch.setattr(state.a3runs, "submit", submit)
        try:
            yield client, state, tid, published
        finally:
            state.a3runs.queue.stop()


def _concurrently(*calls):
    gate = threading.Barrier(len(calls))

    def start(call):
        gate.wait(timeout=5)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as executor:
        return [future.result(timeout=10) for future in [executor.submit(start, call) for call in calls]]


@pytest.mark.parametrize("paths", [("resume", "resume"), ("turns", "resume"), ("turns", "turns")])
def test_one_thread_has_only_one_new_queued_run(bench, paths):
    client, state, tid, published = bench
    state.a3store.set_thread_status(tid, "paused")
    first, second = _concurrently(*[
        lambda path=path: client.post(f"/api/agent3/threads/{tid}/{path}", json={"text": "hello"})
        for path in paths
    ])
    assert sorted([first.status_code, second.status_code]) == [202, 409]
    assert len(published) == 1
    assert len(state.a3store.list_runs_by_status("queued")) == 1
    events = state.a3store.list_events(tid)
    assert {event.run_id for event in events} == {published[0][1]}
    assert [event.seq for event in events] == list(range(1, len(events) + 1))


def test_client_id_replays_exact_original_message_before_busy_check(bench):
    client, state, tid, published = bench
    url = f"/api/agent3/threads/{tid}/turns"
    request = {"text": "hello", "client_message_id": str(uuid4()), "browser_session_id": str(uuid4())}
    first, second = _concurrently(*[lambda: client.post(url, json=request)] * 2)
    assert first.status_code == second.status_code == 202
    receipt = first.json()
    assert receipt == second.json()
    assert published == [(tid, receipt["run"]["id"])]
    assert [event.type for event in state.a3store.list_events(tid)] == ["run_state", "user_message"]

    for different in ({"text": "different"}, {"attachment_ids": ["unrelated-attachment"]}):
        conflict = client.post(url, json={**request, **different})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "CLIENT_MESSAGE_ID_CONFLICT"

    run_id = receipt["run"]["id"]
    store = state.a3store
    assert store.claim_queued_run(tid, run_id)
    store.finish_run(run_id, "done")
    store.set_thread_status(tid, "idle")
    other = client.post(url, json={"text": "other"})
    assert other.status_code == 202
    again = client.post(url, json={**request, "browser_session_id": str(uuid4())})
    assert again.status_code == 202
    assert again.json()["run"]["id"] == run_id
    assert again.json()["status"] == "done"
    assert again.json()["message"] == receipt["message"]
    assert store.run_host(run_id) == request["browser_session_id"]
    assert len(published) == 2
    assert len([e for e in store.list_events(tid) if e.type == "user_message"]) == 2


def test_fixed_provider_preserves_turn_effort_across_retries(bench):
    client, state, tid, published = bench
    state.a3provider_fixed = True
    url = f"/api/agent3/threads/{tid}/turns"
    request = {"text": "hello", "client_message_id": str(uuid4()), "reasoning_effort": "medium"}
    assert client.post(url, json={**request, "reasoning_effort": "high"}).status_code == 422
    first = client.post(url, json=request)
    retry = client.post(url, json={**request, "reasoning_effort": "none"})
    assert first.status_code == retry.status_code == 202
    assert first.json() == retry.json()
    run_id = first.json()["run"]["id"]
    assert published == [(tid, run_id)]
    assert state.a3store.run_user_payload(tid, run_id)["reasoning_effort"] == "medium"


@pytest.mark.parametrize("exception_name,status,code", [
    ("WaitingForBrowser", "waiting_browser", "HOST_OFFLINE"),
    ("TaskBudgetExceeded", "paused", "TASK_BUDGET"),
])
def test_suspension_publishes_structured_recovery_in_same_run(bench, exception_name, status, code):
    from app.agent3 import task_middleware
    from app.agent3.langchain_engine import LangChainRuntime

    _, state, thread_id, _ = bench
    store = state.a3store
    run, _, _ = store.enqueue_run(thread_id, message={"text": "Validate the frozen model"})
    assert store.claim_queued_run(thread_id, run.id)
    runtime = LangChainRuntime(state, store)
    runtime._suspend_or_fail(store.get_thread(thread_id), run, getattr(task_middleware, exception_name)("suspend"))
    events = store.list_events(thread_id)
    event = next(item for item in events if item.type == "task_suspended")
    assert event.run_id == run.id and event.payload == {"code": code, "status": status, "message": "suspend"}
    assert events[-1].payload["status"] == status


def test_enqueue_failure_rolls_back_reservation_run_and_events(bench, monkeypatch):
    client, state, tid, published = bench
    store = state.a3store
    original = store._append_event

    def append(connection, thread_id, kind, payload, run_id):
        if kind == "user_message":
            raise RuntimeError("simulate event insert failure")
        return original(connection, thread_id, kind, payload, run_id)

    monkeypatch.setattr(store, "_append_event", append)
    with pytest.raises(RuntimeError, match="simulate event insert failure"):
        client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "hello"})
    assert published == []
    assert store.get_thread(tid).status == "idle"
    assert store.get_thread(tid).last_seq == 0
    assert not store.list_runs_by_status("queued")
    assert not store.list_events(tid)


def test_worker_claim_is_compare_and_swap_and_thread_scoped(bench):
    client, state, tid, published = bench
    response = client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "hello"})
    rid = response.json()["run"]["id"]
    service = state.a3runs
    executed = []
    service.runtime_factory = lambda thread_id: SimpleNamespace(resume_run=lambda t, r: executed.append((t, r)))
    service._execute("wrong-thread", rid)
    _concurrently(*[lambda: service._execute(tid, rid)] * 4)
    assert executed == [(tid, rid)]
    assert state.a3store.get_run(rid).status == "running"
    assert state.a3store.get_thread(tid).status == "running"


def test_stop_before_claim_does_not_run_or_hold_thread(bench):
    client, state, tid, published = bench
    response = client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "hello"})
    rid = response.json()["run"]["id"]
    assert client.post(f"/api/agent3/threads/{tid}/stop").json()["cancelled"] == [rid]
    service = state.a3runs
    service.runtime_factory = lambda tid: pytest.fail("cancelled run must not reach the runtime")
    service._execute(tid, rid)
    assert state.a3store.get_run(rid).status == "cancelled"
    assert state.a3store.get_thread(tid).status == "paused"
    assert client.post(f"/api/agent3/threads/{tid}/resume").status_code == 202


def test_startup_retires_unclaimed_run_but_preserves_turn_receipt(tmp_path):
    path = tmp_path / "agent.db"
    store = AgentStore(path)
    tid = store.create_thread("p").id
    payload = {"text": "hello", "client_message_id": str(uuid4())}
    run, message, _ = store.enqueue_run(tid, message=payload)
    reopened = AgentStore(path)
    service = RunService(lambda tid: pytest.fail("interrupted run must not replay"), reopened)
    try:
        service.reap_interrupted()
        assert reopened.get_thread(tid).status == "paused"
        assert reopened.get_run(run.id).status == "failed"
        prior, receipt, created = reopened.enqueue_run(tid, message=payload)
        assert not created and prior.id == run.id and receipt == message
        assert reopened.enqueue_run(tid)[2]
    finally:
        service.queue.stop()


def test_cancel_tokens_released_on_completion_and_discard_only_terminal_overflow(tmp_path):
    from app.agent3.langchain_engine import LangChainRuntime

    store = AgentStore(tmp_path / "cancel.db")
    state = SimpleNamespace()
    runtime = LangChainRuntime(state, store)
    thread = store.create_thread("project")
    waiting = store.create_run(thread.id)
    active = runtime._cancel_token(waiting.id)
    for i in range(12):
        run = store.create_run(thread.id)
        with runtime._run_lifetime(run.id):
            runtime._cancel_token(run.id)
            store.finish_run(run.id, "cancelled" if i % 2 else "done")
        assert run.id not in state.a3cancel
    for i in range(runtime.MAX_CANCEL_TOKENS + 10):
        runtime._cancel_token(f"unknown-{i}")
    assert len(state.a3cancel) == runtime.MAX_CANCEL_TOKENS
    assert state.a3cancel[waiting.id] is active
