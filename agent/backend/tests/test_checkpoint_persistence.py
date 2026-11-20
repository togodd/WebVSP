"""Conversation state survives a restart: the model keeps the thread's history."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent3.langchain_engine import LangChainRuntime
from app.agent3.store import AgentStore


class RecordingModel(BaseChatModel):
    calls: list[list[str]] = []

    @property
    def _llm_type(self) -> str:
        return "recording"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        RecordingModel.calls.append([str(message.content) for message in messages])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])


def _checkpointer(path: Path):
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    return SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))


def test_the_second_process_sees_the_first_process_history():
    directory = Path(tempfile.mkdtemp())
    db = directory / "agent.db"
    store = AgentStore(db)
    thread = store.create_thread("p1", "t")
    checkpoint = directory / "checkpoints.db"

    def run(text: str) -> list[list[str]]:
        state = type("State", (), {
            "a3llm_override": RecordingModel(),
            "a3checkpointer": _checkpointer(checkpoint),
        })()
        RecordingModel.calls = []
        runtime = LangChainRuntime(state, store)
        agent, _ = runtime._agent(thread, "p1")
        agent.invoke({"messages": [{"role": "user", "content": text}]},
                     config={"configurable": {"thread_id": thread.id}})
        return RecordingModel.calls

    run("第一轮：检查翼展")
    second = run("第二轮：刚才那个是多少")
    joined = " ".join(" ".join(call) for call in second)
    assert "第一轮" in joined  # the earlier turn is still in the model context
