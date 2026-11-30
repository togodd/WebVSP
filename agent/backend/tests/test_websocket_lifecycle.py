import asyncio
import json
import threading

import pytest

from app.compute.host import Cancelled, HostError
from app.compute.websocket_host import WebSocketHost, browser_progress


def test_progress_is_bound_to_pending_request_and_cannot_complete_it():
    async def exercise():
        sent, observed = asyncio.Queue(), []
        async def send(payload):
            await sent.put(json.loads(payload))
        host = WebSocketHost(send, asyncio.get_running_loop())
        token = browser_progress.set(observed.append)
        try:
            task = asyncio.create_task(asyncio.to_thread(host.call, 'engineering_design_native_analysis', {}, None, 5))
            request = await asyncio.wait_for(sent.get(), 2)
            host.resolve({'id':'unknown', 'type':'progress', 'progress':{'stage':'solver'}})
            host.resolve({'id':request['id'], 'type':'progress', 'progress':{'stage':'invented'}})
            assert observed == []
            host.resolve({'id':request['id'], 'type':'progress', 'progress':{'stage':'solver', 'solver_launches':1, 'detail':'x'*500, 'thread_id':'other'}})
            assert observed == [{'stage':'solver', 'solver_launches':1, 'detail':'x'*240}]
            assert not task.done()
            host.resolve({'id':request['id'], 'ok':True, 'value':'finished'})
            assert await asyncio.wait_for(task, 2) == 'finished'
            host.resolve({'id':request['id'], 'type':'progress', 'progress':{'stage':'completed'}})
            assert len(observed) == 1
        finally:
            browser_progress.reset(token)
            host.close()
    asyncio.run(exercise())


def test_pre_cancel_never_sends_and_preserves_cancellation_type():
    async def exercise():
        cancel = threading.Event()
        cancel.set()
        sent = []

        async def send(payload):
            sent.append(payload)

        host = WebSocketHost(send, asyncio.get_running_loop())
        try:
            with pytest.raises(Cancelled):
                await asyncio.to_thread(host.call, "engineering_model_open", {}, cancel, 1)
            assert sent == []
        finally:
            host.close()

    asyncio.run(exercise())


def test_a_sender_that_has_not_reached_the_loop_cannot_dispatch_after_timeout():
    loop = asyncio.new_event_loop()
    sent = []

    async def send(payload):
        sent.append(payload)

    host = WebSocketHost(send, loop)
    try:
        with pytest.raises(HostError) as caught:
            host.call("engineering_model_open", {}, timeout_s=0.01)
        assert caught.value.code == "HOST_TIMEOUT"
        assert not caught.value.possibly_dispatched
        loop.run_until_complete(asyncio.sleep(0))
        assert sent == []
    finally:
        host.close()
        loop.close()


@pytest.mark.parametrize("stop", ["cancel", "timeout", "disconnect"])
def test_wait_ends_safely_after_dispatch_and_late_reply_is_ignored(stop):
    async def exercise():
        sent = asyncio.Queue()
        cancel = threading.Event()

        async def send(payload):
            await sent.put(json.loads(payload))

        host = WebSocketHost(send, asyncio.get_running_loop())
        try:
            call = asyncio.create_task(asyncio.to_thread(host.call, "engineering_model_open", {}, cancel,
                                                        0.3 if stop == "timeout" else 5))
            request = await asyncio.wait_for(sent.get(), 2)
            assert isinstance(request["expires_at_ms"], int)
            if stop == "disconnect":
                host.close()
            if stop == "cancel":
                cancel.set()
            with pytest.raises(Cancelled if stop == "cancel" else HostError) as caught:
                await asyncio.wait_for(call, 2)
            if stop != "cancel":
                assert caught.value.possibly_dispatched
                assert caught.value.code == ("HOST_TIMEOUT" if stop == "timeout" else "HOST_OFFLINE")
            host.resolve({"id": request["id"], "ok": True, "value": "late"})
            if stop != "disconnect":
                assert await asyncio.wait_for(sent.get(), 2) == {"type": "cancel", "id": request["id"]}
            else:
                assert sent.empty()
        finally:
            host.close()

    asyncio.run(exercise())


def test_send_wait_uses_the_same_timeout_budget_as_the_reply():
    async def exercise():
        started = asyncio.Event()
        cancel_notice = asyncio.Event()

        async def send(payload):
            if json.loads(payload).get("type") == "cancel":
                cancel_notice.set()
                return
            started.set()
            await asyncio.Future()  # blocked socket send

        host = WebSocketHost(send, asyncio.get_running_loop())
        try:
            with pytest.raises(HostError) as caught:
                await asyncio.wait_for(asyncio.to_thread(host.call, "engineering_model_open", {}, None, 0.3), 2)
            assert started.is_set()
            assert caught.value.code == "HOST_TIMEOUT" and caught.value.possibly_dispatched
            await asyncio.wait_for(cancel_notice.wait(), 2)
        finally:
            host.close()

    asyncio.run(exercise())
