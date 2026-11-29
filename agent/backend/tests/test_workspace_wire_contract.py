import base64
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import mock_open, patch

from app.agent3.models import ToolCall
from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.compute.host import RecordingHost
from app.compute.registry import HostRegistry
from app.store.sqlite_store import Database


def test_workspace_writer_matches_actual_browser_python_decoder(tmp_path, monkeypatch):
    database = Database(tmp_path / "agent.db")
    database.init()
    hosts = HostRegistry()
    host = RecordingHost()
    hosts.connect(host)
    runtime = SimpleNamespace(state=SimpleNamespace(database=database, hosts=hosts),
                              store=AgentStore(tmp_path / "agent.db"), _browser_binding=False,
                              current_cancel=lambda: None, current_tool_timeout=lambda: 10)
    registry = build_registry(runtime, "project")
    result = registry.execute(ToolCall(name="workspace.write", arguments={"path": "/work/test.txt", "text": "飞机"}), "thread")
    assert result.ok
    api, arguments = host.calls[0]
    assert api == "write_work_file"
    assert base64.b64decode(arguments["base64"]) == "飞机".encode()
    assert result.data["bytes"] == 6

    # Execute the same Python decoder imported by the browser host bridge.
    monkeypatch.setitem(sys.modules, "openvsp", ModuleType("openvsp"))
    monkeypatch.setitem(sys.modules, "openvsp_live", SimpleNamespace(_resolve_path=lambda path: path))
    source = Path(__file__).resolve().parents[3] / "web/frontend/src/agent/legacyBridge.py"
    namespace = {}
    exec(compile(source.read_text(), str(source), "exec"), namespace)
    with patch("builtins.open", mock_open()) as opened:
        namespace["__bridge_call"](api, arguments)
        opened().write.assert_called_once_with("飞机".encode())
    for path in ("/work/../outside", "/work//bad", "/outside"):
        rejected = registry.execute(ToolCall(name="workspace.write", arguments={"path": path, "text": "x"}), "thread")
        assert not rejected.ok
    assert len(host.calls) == 1
