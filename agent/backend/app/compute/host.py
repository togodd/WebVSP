"""Where the OpenVSP API actually runs.

The agent never links OpenVSP: every geometry, analysis and result operation is a
call into the Python API bridge that WebVSP already exposes. This module defines
that seam so the host can be the browser page today and a headless WebVSP worker
later without touching a single tool.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


class ComputeHost(Protocol):
    """A running WebVSP engine plus its Python bridge."""

    def call(self, api: str, arguments: dict[str, Any], cancel: Any = None,
             timeout_s: float | None = None) -> Any:
        """Call one bridged OpenVSP API function and return its result."""


class Cancelled(RuntimeError):
    """The caller aborted an in-flight host call; the result is discarded."""


class HostError(RuntimeError):
    """A transport failure. Assume dispatch was possible unless proved otherwise."""

    def __init__(self, message: str, *, code: str | None = None, possibly_dispatched: bool = True):
        super().__init__(message)
        self.code = code
        self.possibly_dispatched = possibly_dispatched


class CallError(RuntimeError):
    """The host ran the call and the call failed (a tool/engine error, not a lost host)."""


@dataclass
class RecordingHost:
    """A host that records calls and replays canned results (tests, dry runs)."""

    results: dict[str, Any] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def call(self, api: str, arguments: dict[str, Any], cancel: Any = None,
             timeout_s: float | None = None) -> Any:
        self.calls.append((api, dict(arguments)))
        return self.results.get(api)


class BridgeHost:
    """A host that forwards calls to the page over an injected transport.

    `send` receives one JSON line and returns the host's JSON reply:
        {"id": "...", "api": "AddGeom", "args": {"type": "WING"}}
        {"id": "...", "ok": true, "value": "geom-id"}
    """

    def __init__(self, send: Callable[[str], str]):
        self._send = send
        self._seq = 0

    def call(self, api: str, arguments: dict[str, Any], cancel: Any = None,
             timeout_s: float | None = None) -> Any:
        self._seq += 1
        request = {"id": f"call-{self._seq}", "api": api, "args": arguments}
        try:
            reply = json.loads(self._send(json.dumps(request)))
        except Exception as error:  # noqa: BLE001 - transport failures are host failures
            raise HostError(f"bridge transport failed: {error}") from error
        if not reply.get("ok"):
            raise HostError(str(reply.get("error") or "bridge call failed"))
        return reply.get("value")
