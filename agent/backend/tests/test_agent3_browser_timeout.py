"""Design calls get a longer browser budget than workspace edits."""
import pytest

from app.agent3 import browser_target
from app.agent3.tools import ToolError
from app.compute.host import CallError, HostError


class Connection:
    def __init__(self, error=None):
        self.error = error
        self.timeout = None
        self.calls = 0

    def call(self, api, args, cancel=None, timeout_s=45):
        self.calls += 1
        self.timeout = timeout_s
        if self.error:
            raise self.error
        return {"ok": True}


def state_with(connection):
    return type("S", (), {"hosts": type("H", (), {"session": lambda self, sid: connection})()})()


def test_design_builds_get_a_longer_budget_than_workspace_writes():
    assert browser_target.timeout_for("engineering_design_candidate_create") >= 240
    assert browser_target.timeout_for("engineering_model_inspect") >= 90
    assert browser_target.timeout_for("engineering_model_open") >= 90
    assert browser_target.timeout_for("agent_workspace_mkdir") == browser_target.DEFAULT_TIMEOUT
    connection = Connection()
    browser_target.call_browser(state_with(connection), "s", "p", "r", "engineering_design_candidate_create", {})
    assert connection.timeout >= 240


def test_a_timeout_is_reported_as_a_timeout_not_a_disconnect():
    with pytest.raises(ToolError) as caught:
        browser_target.call_browser(state_with(Connection(HostError("request timed out"))), "s", "p", "r",
                                    "engineering_design_candidate_inspect", {})
    assert caught.value.data["code"] == "HOST_TIMEOUT"
    assert caught.value.data["next_action"] == "retry_browser_call"


def test_a_real_disconnect_still_reports_host_offline():
    with pytest.raises(ToolError) as caught:
        browser_target.call_browser(state_with(Connection(HostError("socket closed"))), "s", "p", "r",
                                    "engineering_design_candidate_inspect", {})
    assert caught.value.data["code"] == "HOST_OFFLINE"


@pytest.mark.parametrize("error,code", [
    (HostError("request timed out"), "HOST_TIMEOUT"),
    (HostError("socket closed"), "OUTCOME_UNKNOWN"),
    (CallError("browser threw"), "BROWSER_TOOL_FAILED"),
])
def test_unconfirmed_byte_write_never_claims_no_change_or_retries(error, code):
    connection = Connection(error)
    args = {"path": "candidate.vsp3", "sha256": "b" * 64}
    with pytest.raises(ToolError) as caught:
        browser_target.call_browser(state_with(connection), "s", "p", "r", "agent_workspace_write_bytes", args)
    assert connection.calls == 1
    assert connection.timeout == 180
    assert caught.value.data == {
        "code": code, "effect_state": "unknown", "durability_status": "unknown", "path": args["path"],
        "expected_sha256": args["sha256"], "durable_sha256": None, "next_action": "reload_workspace",
    }
    assert "may already have been written" in str(caught.value)


def test_byte_write_offline_before_dispatch_cannot_have_changed_workspace():
    with pytest.raises(ToolError) as caught:
        browser_target.call_browser(state_with(None), "s", "p", "r", "agent_workspace_write_bytes", {})
    assert caught.value.data == {
        "code": "HOST_OFFLINE", "effect_state": "no_change", "next_action": "reconnect_browser",
    }
