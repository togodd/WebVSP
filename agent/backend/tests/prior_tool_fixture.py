"""Fixtures for tool receipts and model-visible prior observations."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from app.agent3.agent_context import AgentContextMiddleware
from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.model_tools import model_specs
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.agent3.tools_impl import build_registry
from app.artifacts.store import ArtifactStore
from app.domain.schemas import Project
from app.store.sqlite_store import Database


class _Request:
    def __init__(self, messages):
        self.messages = messages

    def override(self, **kwargs):
        return _Request(kwargs.get('messages', self.messages))


@pytest.fixture
def prior_harness(tmp_path):
    database = Database(tmp_path / 'agent.db')
    database.init()
    database.save_project(Project(id='p', name='Prior observations'))
    database.save_project(Project(id='q', name='Other project'))
    store = AgentStore(database.path)
    thread = store.create_thread('p')
    tasks = EngineeringTaskStore(store)
    state = SimpleNamespace(database=database,
                            artifacts=ArtifactStore(tmp_path / 'artifacts'), hosts=None)
    runtime = SimpleNamespace(state=state, store=store, _thread_id=thread.id, tasks=tasks,
                              _browser_binding=True, _browser_session='stage1a',
                              browser_call=lambda *args: pytest.fail('prior tests must not dispatch browser work'))
    registry = build_registry(runtime, 'p')
    return SimpleNamespace(database=database, store=store, thread=thread, tasks=tasks,
                           state=state, runtime=runtime, registry=registry, tmp_path=tmp_path)


def _tool(registry, thread_id, name):
    spec = next(item for item in model_specs(registry) if item.name == name)
    return _tool_from_spec(spec, registry, thread_id)


def _call(harness, name, arguments):
    content, artifact = _tool(harness.registry, harness.thread.id, name).func(**arguments)
    return json.loads(content), content, artifact


def _registry(harness, project_id):
    runtime = SimpleNamespace(state=harness.state, store=harness.store,
                              _thread_id=harness.thread.id, _browser_binding=True,
                              _browser_session='stage1a',
                              browser_call=lambda *args: pytest.fail('read-only prior test dispatched browser work'))
    return build_registry(runtime, project_id)


def _next_provider_messages(harness, content):
    owner = SimpleNamespace(state=harness.state, tasks=harness.tasks,
                            _skills_block=lambda thread: '', _memory_block=lambda project: '',
                            _browser_session=None)
    middleware = AgentContextMiddleware(owner, harness.thread)
    captured = {}
    middleware.wrap_model_call(
        _Request([HumanMessage(content='load the methods'),
                  ToolMessage(content=content, tool_call_id='knowledge1', name='knowledge')]),
        lambda request: captured.setdefault('request', request),
    )
    return captured['request'].messages
