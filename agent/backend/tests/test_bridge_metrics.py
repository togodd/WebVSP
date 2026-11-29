import asyncio
import json

from app.compute.bridge_metrics import bridge_measurement, merge_page_metrics
from app.compute.websocket_host import WebSocketHost


def test_only_bounded_numeric_page_measurements_are_retained():
    target = {}
    merge_page_metrics(target, {"browser_queue_ms": 0.12345, "browser_execute_ms": float("inf"),
                                "native_wait_ms": -1, "native_jobs": True, "args": "private"})
    assert target == {"browser_queue_ms": 0.12}


def test_measured_websocket_reply_does_not_change_tool_value():
    async def exercise():
        async def send(wire):
            request = json.loads(wire)
            reply = {"ok": True, "id": request["id"], "value": {"label": "机翼"}}
            if request.get("measure_bridge"):
                expected["transport_request_bytes"] = len(wire.encode("utf-8"))
                reply["bridge_metrics"] = {"browser_queue_ms": 0, "native_jobs": 1, "value": "private"}
                expected["transport_response_bytes"] = len(json.dumps(reply, ensure_ascii=False).encode("utf-8"))
            host.resolve(reply, wire_bytes=expected.get("transport_response_bytes"))

        expected = {}
        host = WebSocketHost(send, asyncio.get_running_loop())
        try:
            assert await asyncio.to_thread(host.call, "engineering_model_inspect", {}) == {"label": "机翼"}
            assert not expected
            measured = {}
            token = bridge_measurement.set(measured)
            try:
                assert await asyncio.to_thread(host.call, "engineering_model_inspect", {}) == {"label": "机翼"}
            finally:
                bridge_measurement.reset(token)
            assert measured == {**expected, "native_jobs": 1, "browser_queue_ms": 0}
        finally:
            host.close()

    asyncio.run(exercise())
