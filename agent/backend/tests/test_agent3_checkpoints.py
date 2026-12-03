from types import SimpleNamespace
from typing import TypedDict

import pytest
from fastapi.testclient import TestClient
from langgraph.graph import START, StateGraph
from langgraph.types import Command, interrupt

from app.agent3.persistence.checkpoints import get_checkpointer, prune_thread_checkpoints
from app.api.main import create_app
from app.config import Settings


class State(TypedDict):
    value: int
    wait: str


def graph(saver):
    def advance(state: State):
        answer = interrupt(state["wait"]) if state["wait"] else 1
        return {"value": state["value"] + answer, "wait": ""}

    return StateGraph(State).add_node("advance", advance).add_edge(START, "advance").compile(checkpointer=saver)


@pytest.mark.parametrize("kind", ["approval", "question"])
def test_pruned_thread_can_continue_and_resume_interrupt(tmp_path, kind):
    owner = SimpleNamespace()
    saver = get_checkpointer(owner, tmp_path)
    try:
        assert get_checkpointer(owner, tmp_path) is saver
        assert saver.conn.execute("PRAGMA busy_timeout").fetchone() == (10000,)
        config = {"configurable": {"thread_id": "thread"}}
        app = graph(saver)
        for value in range(12):
            assert app.invoke({"value": value, "wait": ""}, config)["value"] == value + 1
        history = list(saver.list(config))
        assert len(history) > 25
        prune_thread_checkpoints(saver, "thread", keep=20)
        assert [state.config for state in saver.list(config)] == [state.config for state in history[:20]]
        assert app.get_state(config).values["value"] == 12
        assert saver.conn.execute("""
            SELECT count(*) FROM writes w WHERE NOT EXISTS (
              SELECT 1 FROM checkpoints c WHERE c.thread_id=w.thread_id AND
                c.checkpoint_ns=w.checkpoint_ns AND c.checkpoint_id=w.checkpoint_id
            )""").fetchone() == (0,)

        interrupted = app.invoke({"value": 12, "wait": kind}, config)
        assert interrupted["__interrupt__"][0].value == kind
        assert graph(saver).invoke(Command(resume=5), config)["value"] == 17
    finally:
        saver.conn.close()


def test_thread_delete_cascades_into_shared_checkpointer(tmp_path):
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        project = client.post("/api/projects", json={"name": "Delete checkpoints"}).json()["id"]
        thread = client.post("/api/agent3/threads", json={"project_id": project}).json()["id"]
        config = {"configurable": {"thread_id": thread}}
        saver = client.app.state.agent.a3checkpointer
        graph(saver).invoke({"value": 0, "wait": ""}, config)
        other = {"configurable": {"thread_id": "unrelated"}}
        graph(saver).invoke({"value": 2, "wait": ""}, other)
        assert saver.get_tuple(config) is not None
        assert client.delete(f"/api/agent3/threads/{thread}").status_code == 200
        assert client.get(f"/api/agent3/threads/{thread}").status_code == 404
        assert saver.get_tuple(config) is None
        assert saver.conn.execute("SELECT count(*) FROM writes WHERE thread_id=?", (thread,)).fetchone() == (0,)
        assert saver.get_tuple(other) is not None
