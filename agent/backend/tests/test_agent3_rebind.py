"""Read rediscovery on reconnect must not silently redirect writes."""
from types import SimpleNamespace

import pytest

from app.agent3.langchain_engine import LangChainRuntime
from app.agent3.store import AgentStore
from app.agent3.tools import ToolError


class Host:
    def __init__(self, session_id):
        self.session_id = session_id
        self.calls = []

    def call(self, api, args, cancel=None, timeout_s=None):
        self.calls.append((api, args))
        return {"ok": True}


class Hosts:
    def __init__(self, live):
        self.live = live
        self.handles: set[str] = set()

    def session(self, session_id):
        return self.live if session_id and session_id == self.live.session_id else None

    def sessions(self):
        return {self.live.session_id: self.live}

    def snapshot_handles(self, session_id):
        return set(self.handles)

    def remember_snapshot(self, session_id, digest):
        self.handles.add(digest)

    def clear_snapshots(self, session_id):
        self.handles.clear()

    @property
    def host(self):
        return self.live


def _runtime(tmp_path, live):
    store = AgentStore(tmp_path / "agent.db")
    run = store.create_run(store.create_thread("p").id, "old-session")
    runtime = LangChainRuntime(SimpleNamespace(hosts=Hosts(live), a3retry="never"), store)
    runtime._browser_session = "old-session"
    runtime._browser_project = "p"
    runtime._browser_run = run.id
    return runtime, store, run


def test_read_can_rediscover_single_tab_without_redirecting_writes(tmp_path):
    live = Host("new-session")
    runtime, store, run = _runtime(tmp_path, live)
    assert runtime.browser_call("engineering_model_inspect", {})["ok"] is True
    assert live.calls[0][1]["__target"]["session_id"] == "new-session"
    assert runtime._browser_session == store.run_host(run.id) == "old-session"
    with pytest.raises(ToolError) as error:
        runtime.browser_call("engineering_design_candidate_analyze", {})
    assert error.value.data["code"] == "HOST_OFFLINE"
    assert len(live.calls) == 1


def test_fresh_session_is_used_without_rebinding(tmp_path):
    live = Host("old-session")
    runtime, store, run = _runtime(tmp_path, live)
    runtime.browser_call("engineering_model_inspect", {})
    assert store.run_host(run.id) == "old-session"


def test_two_live_sessions_are_never_guessed(tmp_path):
    """With two tabs open, a stale run id must fail instead of driving the wrong tab."""
    live = Host("new-session")
    other = Host("second-session")
    runtime, store, run = _runtime(tmp_path, live)

    class Two(Hosts):
        def sessions(self):
            return {live.session_id: live, other.session_id: other}

    runtime.state.hosts = Two(live)
    with pytest.raises(ToolError) as error:
        runtime.browser_call("engineering_model_inspect", {})
    assert error.value.data["code"] == "HOST_OFFLINE"
    assert store.run_host(run.id) == "old-session"
