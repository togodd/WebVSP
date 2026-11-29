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
        self._sessions: dict[str, ComputeHost] = {}
        self._snapshot_handles: dict[str, set[str]] = {}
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

    def sessions(self) -> dict[str, ComputeHost]:
        """A copy of the live session map, for code that must not guess between tabs."""
        with self._lock:
            return dict(self._sessions)

    def session(self, session_id: str | None) -> ComputeHost | None:
        with self._lock:
            return self._sessions.get(session_id) if session_id else None

    def connect(self, host: ComputeHost, session_id: str | None = None) -> None:
        with self._lock:
            self._host = host
            if session_id:
                self._sessions[session_id] = host
                # A reload reuses the tab id; old snapshot handles cannot be assumed
                # to describe the model in the fresh page.
                self._snapshot_handles[session_id] = set()
        for callback in list(self._on_connect):
            callback(host)

    def disconnect(self, host: ComputeHost | None = None) -> None:
        with self._lock:
            was_connected = self._host is not None
            if host is None:
                removed = set(self._sessions)
                self._sessions.clear()
                self._host = None
            else:
                removed = {key for key, value in self._sessions.items() if value is host}
                self._sessions = {key: value for key, value in self._sessions.items() if value is not host}
                if self._host is host:
                    self._host = next(reversed(self._sessions.values()), None)
            for session_id in removed:
                self._snapshot_handles.pop(session_id, None)
            disconnected = self._host is None and was_connected
        if disconnected:
            for callback in list(self._on_disconnect):
                callback()

    def snapshot_handles(self, session_id: str | None) -> set[str]:
        """Snapshot hashes this live tab has already received from the page."""
        with self._lock:
            return set(self._snapshot_handles.get(session_id, ())) if session_id else set()

    def remember_snapshot(self, session_id: str | None, digest: str) -> None:
        if not session_id or not digest:
            return
        with self._lock:
            self._snapshot_handles.setdefault(session_id, set()).add(digest)

    def clear_snapshots(self, session_id: str | None) -> None:
        if not session_id:
            return
        with self._lock:
            self._snapshot_handles.pop(session_id, None)

    def on_connect(self, callback: Callable[[ComputeHost], None]) -> None:
        self._on_connect.append(callback)

    def close(self) -> None:
        with self._lock:
            hosts = list(self._sessions.values())
            if self._host is not None:
                hosts.append(self._host)
        for host in {id(host): host for host in hosts}.values():
            close = getattr(host, "close", None)
            if close is not None:
                close()
        self.disconnect()

    def on_disconnect(self, callback: Callable[[], None]) -> None:
        self._on_disconnect.append(callback)
