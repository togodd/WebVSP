"""A ComputeHost backed by the page's WebSocket connection.

The page owns the engine and the Python bridge; the backend sends one API call and
waits for its result. Calls arrive from worker threads, so the socket is owned by
the event loop and results are handed back through futures.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import threading
import uuid
from typing import Any

from app.compute.bridge_metrics import bridge_measurement, merge_page_metrics
from app.compute.host import CallError, Cancelled, ComputeHost, HostError

CALL_TIMEOUT_S = 120.0  # default when the caller does not specify one


class WebSocketHost(ComputeHost):
    def __init__(self, send: Any, loop: asyncio.AbstractEventLoop):
        """`send` is an async callable taking one JSON string."""
        self._send = send
        self._loop = loop
        self._pending: dict[str, concurrent.futures.Future[Any]] = {}
        self._measurements: dict[str, dict[str, int | float]] = {}
        self._lock = threading.Lock()
        self._closed = False
        self.session_id: str | None = None

    def call(self, api: str, arguments: dict[str, Any], cancel: Any = None,
             timeout_s: float | None = None) -> Any:
        limit = float(timeout_s or CALL_TIMEOUT_S)
        if self._closed:
            raise HostError("host disconnected")
        call_id = uuid.uuid4().hex[:12]
        future: concurrent.futures.Future[Any] = concurrent.futures.Future()
        measurement = bridge_measurement.get()
        request = {"id": call_id, "api": api, "args": arguments}
        if measurement is not None:
            request["measure_bridge"] = True
        payload = json.dumps(request)
        with self._lock:
            self._pending[call_id] = future
            if measurement is not None:
                measurement["transport_request_bytes"] = len(payload.encode("utf-8"))
                self._measurements[call_id] = measurement
        try:
            asyncio.run_coroutine_threadsafe(self._send(payload), self._loop).result(30)
            if cancel is None:
                return future.result(limit)
            # Poll in short slices so a stop request abandons the wait immediately;
            # the page may still answer, and that late answer is discarded.
            waited = 0.0
            while waited < limit:
                if cancel.is_set():
                    raise Cancelled(f"{api} cancelled")
                try:
                    return future.result(0.1)
                except concurrent.futures.TimeoutError:
                    waited += 0.1
            raise HostError(f"{api} timed out after {CALL_TIMEOUT_S:.0f}s")
        except concurrent.futures.TimeoutError as error:
            raise HostError(f"{api} timed out after {limit:.0f}s") from error
        except CallError:
            raise
        except Exception as error:  # noqa: BLE001 - transport failure
            raise HostError(f"{api}: {error}") from error
        finally:
            with self._lock:
                self._pending.pop(call_id, None)
                self._measurements.pop(call_id, None)

    def is_measured_reply(self, call_id: Any) -> bool:
        with self._lock:
            return isinstance(call_id, str) and call_id in self._measurements

    def resolve(self, message: dict[str, Any], *, wire_bytes: int | None = None) -> None:
        call_id = message.get("id")
        if not isinstance(call_id, str):
            return
        with self._lock:
            future = self._pending.get(call_id)
            if future is None or future.done():
                return
            measurement = self._measurements.get(call_id)
            if measurement is not None:
                if wire_bytes is not None:
                    measurement["transport_response_bytes"] = wire_bytes
                merge_page_metrics(measurement, message.get("bridge_metrics"))
            if message.get("ok"):
                future.set_result(message.get("value"))
            else:
                # The page answered: this is an engine/tool error, not a lost host.
                future.set_exception(CallError(str(message.get("error") or "call failed")))

    def close(self) -> None:
        self._closed = True
        with self._lock:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(HostError("host disconnected"))
            self._pending.clear()
            self._measurements.clear()
