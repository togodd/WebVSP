"""Context compaction is LangChain's SummarizationMiddleware, not our own trimming."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent3.langchain_engine import LangChainRuntime
from app.agent3.store import AgentStore


class RecordingModel(BaseChatModel):
    """Records every prompt it receives and always answers briefly."""

    calls: list[list[str]] = []

    @property
    def _llm_type(self) -> str:
        return "recording"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        RecordingModel.calls.append([str(message.content) for message in messages])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])


def _runtime() -> tuple[LangChainRuntime, Any]:
    store = AgentStore(Path(tempfile.mkdtemp()) / "ctx.db")
    thread = store.create_thread("p1", "t")
    state = type("State", (), {"a3llm_override": RecordingModel()})()
    return LangChainRuntime(state, store), thread


def test_a_full_context_is_summarised_before_the_next_call(monkeypatch):
    monkeypatch.setenv("WEBVSP_CONTEXT_TOKENS", "1")   # trigger immediately
    monkeypatch.setenv("WEBVSP_CONTEXT_KEEP", "2")
    RecordingModel.calls = []
    runtime, thread = _runtime()
    agent, _ = runtime._agent(thread, "p1")
    config = {"configurable": {"thread_id": thread.id}}
    # The middleware counts the history that already exists, so the second turn is
    # the first one that can trigger a summary.
    agent.invoke({"messages": [{"role": "user", "content": "第一轮的问题 " * 20}]}, config=config)
    agent.invoke({"messages": [{"role": "user", "content": "第二轮的问题 " * 20}]}, config=config)
    prompts = [" ".join(call) for call in RecordingModel.calls]
    assert any("Context Extraction Assistant" in prompt for prompt in prompts)
    from app.agent3.task_state import EngineeringTaskStore
    task = EngineeringTaskStore(runtime.store).current(thread.id)
    assert task["budget"]["model_used"] == len(RecordingModel.calls)


def test_a_small_context_is_not_summarised(monkeypatch):
    monkeypatch.setenv("WEBVSP_CONTEXT_TOKENS", "100000")
    monkeypatch.setenv("WEBVSP_CONTEXT_KEEP", "12")
    RecordingModel.calls = []
    runtime, thread = _runtime()
    agent, _ = runtime._agent(thread, "p1")
    config = {"configurable": {"thread_id": thread.id}}
    agent.invoke({"messages": [{"role": "user", "content": "短问题"}]}, config=config)
    agent.invoke({"messages": [{"role": "user", "content": "另一个短问题"}]}, config=config)
    prompts = [" ".join(call) for call in RecordingModel.calls]
    assert not any("Context Extraction Assistant" in prompt for prompt in prompts)


def test_summary_attempts_have_matching_audit_and_persisted_rows(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.agent3.task_middleware import BudgetedSummarization
    from app.agent3.task_state import EngineeringTaskStore
    monkeypatch.setenv('WEBVSP_AGENT_TRACE_AUDIT','1')
    store=AgentStore(tmp_path/'summary.db')
    thread=store.create_thread('p','summary')
    run=store.create_run(thread.id)
    rows=[]
    owner=SimpleNamespace(store=store,_thread_id=thread.id,_project_id='p',_request_text='summary',_run_id=run.id,
        state=SimpleNamespace(database=SimpleNamespace(save_model_call=lambda pid,row:rows.append(row))))
    model=RecordingModel()
    BudgetedSummarization(owner,model)([AIMessage(content='previous answer')])
    _,audit,_=store.read_audit(run.id,0,100)
    assert sum(r['kind']=='model_started' for r in audit)==sum(r['kind']=='model_finished' for r in audit)==len(rows)==1
    assert rows[0]['kind']=='summary' and rows[0]['ok']
    assert EngineeringTaskStore(store).current(thread.id)['budget']['model_used']==1


def test_summary_ledger_keeps_active_refs_and_verified_scalars():
    from app.agent3.task_middleware import _summary_ledger

    message = ToolMessage(
        name="vsp_analyze",
        tool_call_id="call",
        content="{}",
        artifact={
            "ok": True,
            "data": {
                "candidate_ref": "candidate_active",
                "snapshot_sha256": "a" * 64,
                "digest": {
                    "reference": {"Sref": 2.0, "cref": 0.5, "Xcg": 1.1},
                    "rows": [{"alpha_deg": 2.0, "CL": 0.42, "CD": 0.03}],
                },
                "report": {"converged": True, "solver_launches": 3},
            },
        },
    )
    ledger = _summary_ledger([message])
    assert "candidate_active" in ledger
    assert "snapshot_sha256" in ledger
    assert "Sref" in ledger
    assert "solver_launches" in ledger
