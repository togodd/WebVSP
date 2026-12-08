"""Proxy resolution honoring no_proxy (wildcard, suffix domains, IPv6 brackets) for httpx."""
from __future__ import annotations

import os
import re


def _raw_no_proxy_entries() -> list[str]:
    raw = os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""
    out: list[str] = []
    for entry in re.split(r"[,\s]+", raw):
        entry = entry.strip().lower()
        if entry:
            out.append(entry)
    return out


def no_proxy_hosts() -> set[str]:
    """httpx chokes on bracketed IPv6 entries such as `[::1]`; strip them."""
    return {entry.strip("[]") for entry in _raw_no_proxy_entries() if entry != "*"}


def _matches_no_proxy(host: str) -> bool:
    h = host.strip().lower().strip("[]")
    if not h:
        return False
    for entry in _raw_no_proxy_entries():
        if entry == "*":
            return True
        clean = entry.strip("[]")
        # Strip optional :port on non-IPv6 hostname patterns
        if clean.count(":") == 1 and not clean[0].isdigit():
            clean = clean.rsplit(":", 1)[0]
        if h == clean:
            return True
        suffix = clean if clean.startswith(".") else f".{clean}"
        if h.endswith(suffix):
            return True
    return False


def proxy_for(host: str) -> str | None:
    if _matches_no_proxy(host):
        return None
    return (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
        or os.environ.get("ALL_PROXY")
        or os.environ.get("all_proxy")
    )
