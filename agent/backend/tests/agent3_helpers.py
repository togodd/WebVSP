"""Helpers for tests that run queued turns to completion."""
from __future__ import annotations

import time


def wait_for_events(client, thread_id: str, kind: str | None = None,
                    timeout: float = 10.0, settle: float = 0.4) -> list[dict]:
    """Poll the thread until it leaves 'running' (or the stream has an approval)."""
    deadline = time.time() + timeout
    last: list[dict] = []
    while time.time() < deadline:
        payload = client.get(f"/api/agent3/threads/{thread_id}").json()
        last = payload["events"]
        thread = payload["thread"]
        if kind and any(event["type"] == kind for event in last):
            return last
        if thread["status"] in ("idle", "failed", "waiting_approval", "paused"):
            time.sleep(settle)
            return client.get(f"/api/agent3/threads/{thread_id}").json()["events"]
        time.sleep(0.05)
    return last


def run_turn(client, thread_id: str, text: str, timeout: float = 10.0) -> list[dict]:
    response = client.post(f"/api/agent3/threads/{thread_id}/turns", json={"text": text})
    assert response.status_code == 202, response.text
    return wait_for_events(client, thread_id, timeout=timeout)
