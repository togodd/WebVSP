"""Exercise the real SSE route, durable cursor and LangGraph token stream."""

import asyncio
from threading import Event
from time import perf_counter

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.agent3.event_bus import ThreadEventBus
from app.agent3.langchain_engine import _CompatStreamingModel
from app.agent3.routes.threads import build_router
from app.api.main import create_app
from app.config import Settings


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_DISABLE_AUTO_MEMORY", "1")
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        project = client.post("/api/projects", json={"name": "Streaming"}).json()["id"]
        thread_id = client.post("/api/agent3/threads", json={"project_id": project}).json()["id"]
        yield client, client.app.state.agent.a3store, thread_id


async def _frames(client, thread_id, *, after=0, last_event_id=None):
    route = next(route for route in build_router().routes if route.path == "/threads/{thread_id}/events")
    headers = [] if last_event_id is None else [(b"last-event-id", str(last_event_id).encode())]
    response = await route.endpoint(thread_id, Request({"type": "http", "app": client.app, "headers": headers}), after)
    return response.body_iterator


async def _read_until(frames, marker):
    async with asyncio.timeout(5):
        async for frame in frames:
            if marker in frame:
                return frame
    raise AssertionError(f"SSE ended before {marker!r}")


def test_persisted_append_wakes_sse_and_disconnect_unregisters(bench):
    client, store, thread_id = bench
    initial = store.append_event(thread_id, "run_state", {"status": "running"})

    async def scenario():
        frames = await _frames(client, thread_id, last_event_id=initial.seq)
        read = asyncio.create_task(anext(frames))
        await asyncio.sleep(0)  # Subscribe before the worker commits.
        assert len(store.event_bus._subscribers[thread_id]) == 1

        def append():
            started = perf_counter()
            store.append_event(thread_id, "assistant_message", {"content": "Persisted wakeup"})
            return started

        started = await asyncio.to_thread(append)
        frame = await asyncio.wait_for(read, timeout=0.1)
        elapsed = (perf_counter() - started) * 1000
        print(f"Persisted SSE wakeup: {elapsed:.2f} ms")
        assert elapsed < 100
        assert frame.startswith(f"id: {initial.seq + 1}\nevent: assistant_message\n".encode())
        waiting = asyncio.create_task(anext(frames))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert not store.event_bus._subscribers

    asyncio.run(scenario())


def test_native_stream_emits_deltas_and_resets_rejected_draft(bench):
    client, store, thread_id = bench
    release_draft, release_repair = Event(), Event()

    class Model(BaseChatModel):
        @property
        def _llm_type(self):
            return "stream-test"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, *args, **kwargs):
            raise AssertionError("Expected LangGraph to invoke streaming")

        def _stream(self, messages, **kwargs):
            if any("Deterministic delivery review" in str(message.content) for message in messages):
                yield ChatGenerationChunk(message=AIMessageChunk(content="速度 20 m/s = 72 km/h。"))
                assert release_repair.wait(5)
            else:
                yield ChatGenerationChunk(message=AIMessageChunk(
                    content="", additional_kwargs={"reasoning_content": "Check dimensional consistency."},
                ))
                yield ChatGenerationChunk(message=AIMessageChunk(content="原始答案不正确。速度 20 m/s = 20 kt。请检查单位换算。"))
                assert release_draft.wait(5)

    client.app.state.agent.a3llm_override = Model()

    async def scenario():
        frames = await _frames(client, thread_id)
        read = asyncio.create_task(_read_until(frames, b"event: reasoning_delta\n"))
        await asyncio.sleep(0)
        try:
            response = await asyncio.to_thread(client.post, f"/api/agent3/threads/{thread_id}/turns",
                                               json={"text": "Convert 20 m/s to km/h"})
            assert response.status_code == 202
            reasoning = await read
            draft = await _read_until(frames, b"event: assistant_delta\n")
            assert b"Check dimensional consistency." in reasoning
            assert "原始答案".encode() in draft
            release_draft.set()

            reset = await _read_until(frames, b"event: stream_reset\n")
            repaired = await _read_until(frames, b"event: assistant_delta\n")
            assert b"final_repair" in reset
            assert b"72 km/h" in repaired and "原始答案".encode() not in repaired
            for frame in (reasoning, draft, reset, repaired):
                assert b"\nid:" not in frame and frame.startswith(b"event:")
            release_repair.set()

            final = await _read_until(frames, b"event: assistant_message\n")
            assert final.startswith(b"id: ") and b"72 km/h" in final
            events = store.list_events(thread_id)
            assert [event.seq for event in events] == list(range(1, len(events) + 1))
            assert not {"assistant_delta", "reasoning_delta", "stream_reset"}.intersection(event.type for event in events)
            assert [event.payload["content"] for event in events if event.type == "assistant_message"] == [
                "速度 20 m/s = 72 km/h。"
            ]
        finally:
            release_draft.set()
            release_repair.set()
            if not read.done():
                read.cancel()
                await asyncio.gather(read, return_exceptions=True)
            await frames.aclose()
        assert not store.event_bus._subscribers

    asyncio.run(scenario())


def test_overflow_keeps_persisted_wakeup_and_reset():
    async def scenario():
        bus = ThreadEventBus()
        async with bus.subscribe("thread") as queue:
            bus.notify_persisted("thread")
            bus.notify_persisted("thread")
            for index in range(300):
                bus.publish_ephemeral("thread", "assistant_delta", {"text": str(index)})
            bus.publish_ephemeral("thread", "stream_reset", {})
            await asyncio.sleep(0)
            signals = [queue.get_nowait() for _ in range(queue.qsize())]
            assert len(signals) == 256
            assert signals.count(("persisted", None)) == 1
            assert signals[-1] == ("ephemeral", ("stream_reset", {}))
            assert ("ephemeral", ("assistant_delta", {"text": "0"})) not in signals

    asyncio.run(scenario())


def test_openai_compat_retains_provider_reasoning_delta():
    model = _CompatStreamingModel(api_key="fixture")
    generation = model._convert_chunk_to_generation_chunk({
        "choices": [{"delta": {"reasoning_content": "Relevant units"}}],
    }, AIMessageChunk, None)
    assert generation.message.additional_kwargs["reasoning_content"] == "Relevant units"
