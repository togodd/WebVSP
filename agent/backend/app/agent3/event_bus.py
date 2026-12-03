"""In-process wakeups and best-effort drafts for thread SSE subscribers."""

import asyncio
from contextlib import asynccontextmanager
from threading import Lock
from typing import Any, Literal

Signal = tuple[Literal["persisted"], None] | tuple[Literal["ephemeral"], tuple[str, dict[str, Any]]]
PERSISTED: Signal = ("persisted", None)


class _Subscriber:
    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.queue: asyncio.Queue[Signal] = asyncio.Queue(maxsize=256)
        self.last: Signal | None = None
        self.active = True

    def offer(self, signal: Signal) -> None:
        if not self.active or (signal == PERSISTED and self.last == PERSISTED and not self.queue.empty()):
            return
        if self.queue.full():
            # Drop the oldest delta first. Keep persisted wakeups and resets in
            # order, so falling behind cannot strand the cursor or an old draft.
            pending = [self.queue.get_nowait() for _ in range(self.queue.qsize())]
            oldest_delta = next(
                (index for index, item in enumerate(pending)
                 if item[1] is not None and item[1][0] != "stream_reset"),
                None,
            )
            if oldest_delta is not None:
                pending.pop(oldest_delta)
            elif signal == PERSISTED and PERSISTED in pending:
                signal = None
            elif signal[1] is not None and signal[1][0] == "stream_reset":
                # Only resets and persisted wakeups are queued. Retain the
                # newest reset and at least one durable wakeup.
                pending.pop(next(index for index, item in enumerate(pending) if item[1] is not None))
            else:
                signal = None
            for item in pending:
                self.queue.put_nowait(item)
        if signal is not None:
            self.queue.put_nowait(signal)
            self.last = signal


class ThreadEventBus:
    def __init__(self) -> None:
        self._lock = Lock()
        self._subscribers: dict[str, set[_Subscriber]] = {}

    @asynccontextmanager
    async def subscribe(self, thread_id: str):
        subscriber = _Subscriber()
        with self._lock:
            self._subscribers.setdefault(thread_id, set()).add(subscriber)
        try:
            yield subscriber.queue
        finally:
            subscriber.active = False
            with self._lock:
                subscribers = self._subscribers[thread_id]
                subscribers.remove(subscriber)
                if not subscribers:
                    del self._subscribers[thread_id]

    def notify_persisted(self, thread_id: str) -> None:
        self._publish(thread_id, PERSISTED)

    def publish_ephemeral(self, thread_id: str, event_type: str, payload: dict[str, Any]) -> None:
        self._publish(thread_id, ("ephemeral", (event_type, payload.copy())))

    def _publish(self, thread_id: str, signal: Signal) -> None:
        with self._lock:
            subscribers = tuple(self._subscribers.get(thread_id, ()))
        for subscriber in subscribers:
            try:
                subscriber.loop.call_soon_threadsafe(subscriber.offer, signal)
            except RuntimeError:  # The subscriber's loop closed during shutdown.
                continue
