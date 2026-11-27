"""Design calls get a longer browser budget than workspace edits."""
import pytest

from app.agent3 import browser_target
from app.agent3.tools import ToolError
from app.compute.host import HostError


class Connection:
    def __init__(self, error=None):
        self.error = error
        self.timeout = None

    def call(self, api, args, cancel=None, timeout_s=45):
        self.timeout = timeout_s
        if self.error:
            raise self.error
        return {"ok": True}


def state_with(connection):
    return type("S", (), {"hosts": type("H", (), {"session": lambda self, sid: connection})()})()


def test_design_builds_get_a_longer_budget_than_workspace_writes():
    assert browser_target.timeout_for("engineering_design_candidate_create") >= 240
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
