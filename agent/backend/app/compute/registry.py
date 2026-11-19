"""Whether a WebVSP host (the page) is available to run API calls.

The agent does not own an OpenVSP runtime: the page hosts the engine and its
Python bridge. While the page is closed there is nowhere to execute, so work that
needs the host waits instead of failing. This registry is that presence flag, and
the task runner listens to it.
"""
from __future__ import annotations

import threading
from typing import Callable

from app.compute.host import ComputeHost


class HostRegistry:
    def __init__(self) -> None:
        self._host: ComputeHost | None = None
        self._lock = threading.Lock()
        self._on_connect: list[Callable[[ComputeHost], None]] = []
        self._on_disconnect: list[Callable[[], None]] = []

    @property
    def available(self) -> bool:
        with self._lock:
            return self._host is not None

    @property
    def host(self) -> ComputeHost | None:
        with self._lock:
            return self._host

    def connect(self, host: ComputeHost) -> None:
        with self._lock:
            self._host = host
        for callback in list(self._on_connect):
            callback(host)

    def disconnect(self) -> None:
        with self._lock:
            was_connected = self._host is not None
            self._host = None
        if was_connected:
            for callback in list(self._on_disconnect):
                callback()

    def on_connect(self, callback: Callable[[ComputeHost], None]) -> None:
        self._on_connect.append(callback)

    def on_disconnect(self, callback: Callable[[], None]) -> None:
        self._on_disconnect.append(callback)
