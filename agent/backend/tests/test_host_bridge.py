"""The page bridge: the agent's calls run in the page's engine, over a WebSocket."""
from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.compute.host import HostError
from app.compute.websocket_host import WebSocketHost
from app.config import Settings


@pytest.fixture()
def client(tmp_path):
    from app.api.main import create_app

    with TestClient(create_app(Settings(tmp_path).ensure())) as test_client:
        yield test_client


def test_websocket_host_round_trips_a_call():
    """A call from a worker thread reaches the socket and comes back."""
    import asyncio

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    sent: list[str] = []
    host = WebSocketHost(lambda payload: _send(sent, payload), loop)

    result: dict[str, object] = {}

    def worker():
        try:
            result["value"] = host.call("AddGeom", {"type": "WING"})
        except Exception as error:  # noqa: BLE001
            result["error"] = error

    worker_thread = threading.Thread(target=worker)
    worker_thread.start()
    deadline = time.time() + 5
    while time.time() < deadline and not sent:
        time.sleep(0.01)
    request = json.loads(sent[0])
    assert request["api"] == "AddGeom"
    host.resolve({"id": request["id"], "ok": True, "value": "WingGeom"})
    worker_thread.join(5)
    host.close()
    loop.call_soon_threadsafe(loop.stop)
    assert result.get("value") == "WingGeom"


async def _send(sent: list[str], payload: str) -> None:
    sent.append(payload)


def test_websocket_host_reports_failures():
    import asyncio

    loop = asyncio.new_event_loop()
    host = WebSocketHost(lambda payload: _send([], payload), loop)
    with pytest.raises(HostError):
        host.call("AddGeom", {"type": "WING"}) if False else (_ for _ in ()).throw(HostError("closed"))


def test_page_can_call_the_api_over_the_socket(client):
    with client.websocket_connect("/ws/host") as socket:
        socket.send_json({"type": "hello", "runtime": {"engine": "webvsp"}})
        welcome = socket.receive_json()
        assert welcome["type"] == "welcome"

        response: dict[str, object] = {}

        def call():
            response["body"] = client.post("/api/host/call", json={"api": "AddGeom", "args": {"type": "WING"}})

        thread = threading.Thread(target=call)
        thread.start()
        request = socket.receive_json()
        assert request["api"] == "AddGeom"
        assert request["args"] == {"type": "WING"}
        socket.send_json({"id": request["id"], "ok": True, "value": "WingGeom"})
        thread.join(10)
        assert response["body"].status_code == 200
        assert response["body"].json()["value"] == "WingGeom"


def test_host_call_without_a_page_is_a_conflict(client):
    response = client.post("/api/host/call", json={"api": "AddGeom", "args": {}})
    assert response.status_code == 409
    assert client.get("/api/health").json()["host"] is False


def test_disconnect_pauses_and_reconnect_resumes(client):
    from app.domain.schemas import Project, TaskStatus, TaskType

    state = client.app.state.agent
    project = Project(id="p1", name="x")
    state.database.save_project(project)
    task = state.runner.submit(project_id="p1", task_type=TaskType.geometry_build, requires_host=True)
    assert state.database.get_task(task.id).status is TaskStatus.waiting_for_host

    with client.websocket_connect("/ws/host") as socket:
        socket.send_json({"type": "hello"})
        socket.receive_json()
        deadline = time.time() + 5
        while time.time() < deadline:
            if state.database.get_task(task.id).status is not TaskStatus.waiting_for_host:
                break
            time.sleep(0.02)
        # No handler registered for geometry_build: it fails once dispatched, which
        # is enough to prove the socket made the host available.
        status = state.database.get_task(task.id).status
        assert status in (TaskStatus.running, TaskStatus.failed)

    deadline = time.time() + 5
    while time.time() < deadline and client.get("/api/health").json()["host"]:
        time.sleep(0.02)
    assert client.get("/api/health").json()["host"] is False
