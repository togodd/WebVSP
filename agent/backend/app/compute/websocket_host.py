"""Send engine requests from Agent threads through the page's WebSocket."""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import json
import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.compute.bridge_metrics import bridge_measurement, merge_page_metrics
from app.compute.host import CallError, Cancelled, ComputeHost, HostError

CALL_TIMEOUT_S = 120.0
CANCEL_CHECK_S = 0.1
browser_progress = contextvars.ContextVar('browser_progress', default=None)


@dataclass
class _Request:
    measurement: dict[str, int | float] | None
    progress: Any = None
    last_progress: float = 0
    last_milestone: tuple[str, int | None] | None = None
    future: concurrent.futures.Future[Any] = field(default_factory=concurrent.futures.Future)
    possibly_dispatched: bool = False  # Access only under host lock.


class WebSocketHost(ComputeHost):
    def __init__(self, send: Any, loop: asyncio.AbstractEventLoop):
        self._send = send
        self._loop = loop
        self._pending: dict[str, _Request] = {}
        self._lock = threading.Lock()
        self._closed = False
        self.session_id: str | None = None

    def call(self, api: str, arguments: dict[str, Any], cancel: Any = None,
             timeout_s: float | None = None) -> Any:
        limit = float(CALL_TIMEOUT_S if timeout_s is None else timeout_s)
        if not math.isfinite(limit) or limit <= 0:
            raise ValueError("Browser call timeout must be finite and positive")
        deadline = time.monotonic() + limit
        if cancel is not None and cancel.is_set():
            raise Cancelled(f"{api} cancelled before dispatch")
        measurement = bridge_measurement.get()
        call_id = uuid.uuid4().hex[:12]
        wire: dict[str, Any] = {"id": call_id, "api": api, "args": arguments,
                                "timeout_ms": math.ceil(limit * 1000),
                                "expires_at_ms": math.ceil((time.time() + limit) * 1000)}
        if measurement is not None:
            wire["measure_bridge"] = True
        payload = json.dumps(wire)
        request = _Request(measurement, progress=browser_progress.get())
        with self._lock:
            if self._closed:
                raise HostError("host disconnected", code="HOST_OFFLINE", possibly_dispatched=False)
            self._pending[call_id] = request
            if measurement is not None:
                measurement["transport_request_bytes"] = len(payload.encode("utf-8"))
        send_job = self._send_request(call_id, request, payload, deadline, cancel, api)
        try:
            asyncio.run_coroutine_threadsafe(send_job, self._loop)
        except RuntimeError as error:
            send_job.close()
            self._forget(call_id)
            raise HostError("host cannot dispatch the call", code="HOST_OFFLINE", possibly_dispatched=False) from error
        try:
            while True:
                if request.future.done():
                    return request.future.result()
                if cancel is not None and cancel.is_set():
                    if self._forget(call_id, notify=True):
                        return request.future.result()
                    raise Cancelled(f"{api} cancelled; the browser may already be executing it")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if self._forget(call_id, notify=True):
                        return request.future.result()
                    raise HostError(f"{api} timed out after {limit:g}s", code="HOST_TIMEOUT",
                                    possibly_dispatched=request.possibly_dispatched)
                try:
                    return request.future.result(remaining if cancel is None else min(remaining, CANCEL_CHECK_S))
                except concurrent.futures.TimeoutError:
                    # Finer slices only for an interruptible wait. The total budget includes send.
                    continue
        finally:
            self._forget(call_id)

    async def _send_request(self, call_id: str, request: _Request, payload: str,
                            deadline: float, cancel: Any, api: str) -> None:
        error: Exception | None = None
        with self._lock:
            if self._pending.get(call_id) is not request or self._closed:
                return
            if cancel is not None and cancel.is_set():
                error = Cancelled(f"{api} cancelled before dispatch")
            elif time.monotonic() >= deadline:
                error = HostError(f"{api} expired before dispatch", code="HOST_TIMEOUT", possibly_dispatched=False)
            if error is not None:
                request.future.set_exception(error)
                return
            request.possibly_dispatched = True
        try:
            # A timed-out send may have already reached the peer. Do not claim no change.
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                await self._send(payload)
        except Exception as error:
            timed_out = isinstance(error, TimeoutError)
            with self._lock:
                waiting = self._pending.get(call_id) is request and not request.future.done()
                if waiting:
                    request.future.set_exception(HostError(f"{api}: browser send {'timed out' if timed_out else 'failed'}",
                                                           code="HOST_TIMEOUT" if timed_out else "HOST_OFFLINE"))
            if waiting:
                await self._cancel_page(call_id)

    def _forget(self, call_id: str, *, notify: bool = False) -> bool:
        with self._lock:
            request = self._pending.pop(call_id, None)
            if request is None:
                return False
            done = request.future.done()
            wake_page = notify and request.possibly_dispatched and not done and not self._closed
        if wake_page:
            job = self._cancel_page(call_id)
            try:
                asyncio.run_coroutine_threadsafe(job, self._loop)
            except RuntimeError:
                job.close()
        return done

    async def _cancel_page(self, call_id: str) -> None:
        try:
            async with asyncio.timeout(1.0):
                await self._send(json.dumps({"type": "cancel", "id": call_id}))
        except Exception:
            # A lost socket or an old page cannot confirm whether the action started.
            pass

    def is_measured_reply(self, call_id: Any) -> bool:
        with self._lock:
            request = self._pending.get(call_id) if isinstance(call_id, str) else None
            return request is not None and request.measurement is not None and not request.future.done()

    def resolve(self, message: dict[str, Any], *, wire_bytes: int | None = None) -> None:
        call_id = message.get("id")
        if message.get('type') == 'progress':
            self._progress(call_id, message.get('progress'))
            return
        if not isinstance(call_id, str) or type(message.get("ok")) is not bool:
            return
        with self._lock:
            request = self._pending.get(call_id)
            if request is None or request.future.done() or not request.possibly_dispatched:
                return
            if request.measurement is not None:
                if wire_bytes is not None:
                    request.measurement["transport_response_bytes"] = wire_bytes
                merge_page_metrics(request.measurement, message.get("bridge_metrics"))
            if message["ok"]:
                request.future.set_result(message.get("value"))
            else:
                request.future.set_exception(CallError(str(message.get("error") or "call failed")))

    def _progress(self, call_id, value):
        if not isinstance(call_id, str) or not isinstance(value, dict):
            return
        stage = value.get('stage')
        if stage not in {'loading', 'model', 'solver', 'solver_output', 'completed'}:
            return
        count = value.get('solver_launches')
        count = count if type(count) is int and 0 <= count <= 40 else None
        milestone = (stage, count) if stage != 'solver_output' else None
        now = time.monotonic()
        with self._lock:
            request = self._pending.get(call_id)
            if (request is None or request.future.done() or not request.possibly_dispatched
                    or request.progress is None):
                return
            if milestone is not None:
                if request.last_milestone == milestone:
                    return
                request.last_milestone = milestone
            elif now - request.last_progress < .5:
                return
            request.last_progress = now
            callback = request.progress
        payload = {'stage':stage}
        if isinstance(value.get('detail'), str):
            payload['detail'] = value['detail'][:240]
        if count is not None:
            payload['solver_launches'] = count
        try:
            callback(payload)
        except Exception:
            # Progress is observational; a disconnected UI cannot fail a native solve.
            pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for request in self._pending.values():
                if not request.future.done():
                    request.future.set_exception(HostError("host disconnected", code="HOST_OFFLINE",
                                                           possibly_dispatched=request.possibly_dispatched))
            self._pending.clear()
