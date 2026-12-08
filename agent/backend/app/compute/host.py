"""Where the OpenVSP API actually runs.

The agent never links OpenVSP: every geometry, analysis and result operation is a
call into the Python API bridge that WebVSP already exposes. This module defines
that seam so the host can be the browser page today and a headless WebVSP worker
later without touching a single tool.
"""
from __future__ import annotations

from typing import Any, Protocol


class ComputeHost(Protocol):
    """A running WebVSP engine plus its Python bridge."""

    def call(
        self,
        api: str,
        arguments: dict[str, Any],
        cancel: Any = None,
        timeout_s: float | None = None,
    ) -> Any:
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
