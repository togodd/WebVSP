import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def test_app_shutdown_stops_workers_and_closes_checkpointer(tmp_path):
    app = create_app(Settings(tmp_path))
    state = app.state.agent
    with TestClient(app) as client:
        project = client.post("/api/projects", json={"name": "Preserved"}).json()
        assert client.get("/api/health").status_code == 200
    assert not state.a3runs._watchdog.is_alive()
    assert all(not thread.is_alive() for thread in state.a3runs.queue._threads)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        state.a3checkpointer.conn.execute("SELECT 1")
    state.close()
    with TestClient(create_app(Settings(tmp_path))) as client:
        assert (
            client.get(f"/api/projects/{project['id']}").json()["project"]["name"]
            == "Preserved"
        )


def test_cors_default_and_explicit_origins(tmp_path, monkeypatch):
    monkeypatch.delenv("WEBVSP_AGENT_CORS_ORIGINS", raising=False)
    for origin in (
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:8090",
    ):
        assert origin in Settings(tmp_path).cors_origins
    monkeypatch.setenv(
        "WEBVSP_AGENT_CORS_ORIGINS", " https://webvsp.example , https://other.example "
    )
    with TestClient(create_app(Settings(tmp_path))) as client:
        headers = {
            "Origin": "https://webvsp.example",
            "Access-Control-Request-Method": "POST",
        }
        response = client.options("/api/projects", headers=headers)
        assert (
            response.headers["access-control-allow-origin"] == "https://webvsp.example"
        )
        headers["Origin"] = "http://localhost:5173"
        assert client.options("/api/projects", headers=headers).status_code == 400


def test_failed_startup_closes_created_checkpointer(tmp_path, monkeypatch):
    from app.bootstrap import AppState
    import app.agent3.runs
    import app.bootstrap

    connection = sqlite3.connect(":memory:")
    from types import SimpleNamespace

    monkeypatch.setattr(
        app.bootstrap,
        "_build_checkpointer",
        lambda settings: SimpleNamespace(conn=connection),
    )

    def fail(*args, **kwargs):
        raise RuntimeError("startup failed")

    monkeypatch.setattr(app.agent3.runs, "RunService", fail)
    with pytest.raises(RuntimeError, match="startup failed"):
        AppState(Settings(tmp_path))
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_failed_sqlite_saver_releases_connection(tmp_path, monkeypatch):
    from app.bootstrap import _build_checkpointer
    from langgraph.checkpoint import sqlite as checkpoint_sqlite
    from langgraph.checkpoint.memory import InMemorySaver

    connection = sqlite3.connect(":memory:")
    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: connection)

    def fail(*args, **kwargs):
        raise RuntimeError("unavailable")

    monkeypatch.setattr(checkpoint_sqlite, "SqliteSaver", fail)
    assert isinstance(_build_checkpointer(Settings(tmp_path)), InMemorySaver)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
