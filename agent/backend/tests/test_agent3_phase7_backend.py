"""Phase 7 persistence, permission enforcement and event projections."""

import json
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent3 import embeddings, memory_extractor
from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.model_tools import ACTIONS, DIRECT
from app.agent3.models import MemoryItem, ToolResult, ToolSpec
from app.agent3.permissions import TOOL_DOMAINS, decision_for
from app.agent3.tools import Registry
from app.api.main import create_app
from app.config import Settings
from app.models.client import ChatClient, LLMConfig

API = "/api/agent3"
FAKE_KEY = "fixture-only-credential"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_AGENT_FIXED_PROVIDER", "0")
    monkeypatch.setenv("WEBVSP_DISABLE_AUTO_MEMORY", "1")
    monkeypatch.setenv("WEBVSP_AGENT_LLM_API_KEY", "")
    monkeypatch.setattr(embeddings, "_current", embeddings.LexicalEmbedder())
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        yield client


def test_named_provider_mirrors_active_connection_and_redacts_keys(client, monkeypatch):
    initial = client.get(f"{API}/providers").json()
    assert len(initial) == 8
    assert sum(item["active"] for item in initial) == 1
    draft = {"base_url": "https://fixture.invalid/v1", "api_key": FAKE_KEY,
             "default_model": "gpt-4o", "activate": True}
    saved = client.put(f"{API}/providers/fixture", json=draft)
    assert saved.status_code == 200
    assert FAKE_KEY not in saved.text
    assert saved.json()["active"] and saved.json()["key_present"]
    assert client.get(f"{API}/provider").json()["model"] == "gpt-4o"
    assert FAKE_KEY not in client.get(f"{API}/providers").text

    def models(url, **kwargs):
        assert url == "https://fixture.invalid/v1/models"
        assert kwargs["timeout"] == 12 and kwargs["headers"]["Authorization"] == f"Bearer {FAKE_KEY}"
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": [
            {"id": "gpt-4o"}, {"id": "deepseek-r1"}, {"id": "bge-m3"}, {"id": FAKE_KEY},
        ]})

    monkeypatch.setattr(httpx, "get", models)
    fetched = client.post(f"{API}/provider/fetch-models", json={"provider_id": "fixture"})
    assert [item["capabilities"] for item in fetched.json()["models"]] == [
        ["chat", "tools", "vision"], ["chat", "tools", "reasoning"], ["embedding"],
    ]
    bad = client.put(f"{API}/providers/fixture", json={"api_key": FAKE_KEY})
    assert bad.status_code == 422 and FAKE_KEY not in bad.text
    switched = client.post(f"{API}/provider/switch", json={"model": "gpt-4o-mini"})
    assert switched.status_code == 200
    active, = [item for item in client.get(f"{API}/providers").json() if item["active"]]
    assert (active["id"], active["default_model"]) == ("fixture", "gpt-4o-mini")
    client.app.state.agent.a3provider_fixed = True
    assert client.put(f"{API}/providers/custom", json=draft).status_code == 409


def test_embedder_modes_probe_persist_and_match_dimensions(client, monkeypatch):
    monkeypatch.setattr(embeddings, "probe_openai_compat", lambda url, key, model: (3, 11))
    monkeypatch.setattr(embeddings, "probe_ollama", lambda url, model: (4, 13))
    path = f"{API}/embedder"
    for mode, dim in [("openai_compat", 3), ("ollama", 4), ("lexical", 256)]:
        draft = {"mode": mode, "base_url": "http://fixture.invalid/v1", "model": "fixture", "api_key": FAKE_KEY}
        assert client.post(f"{path}/test", json=draft).json()["dim"] == dim
        saved = client.put(f"{path}/config", json=draft)
        assert saved.status_code == 200 and FAKE_KEY not in saved.text
        assert saved.json()["dim"] == dim and saved.json()["reindex_recommended"]
        assert embeddings.current().dim == dim
        assert client.get(f"{path}/config").json()["mode"] == mode


def test_permission_policy_maps_actions_and_denies_dispatch(client):
    names = set(DIRECT) | set(ACTIONS) | {action for actions in ACTIONS.values() for action in actions.values()}
    assert names <= TOOL_DOMAINS.keys()
    body = {"project_id": "p", "readonly_compute": "deny", "workspace_write": "deny"}
    policy = client.put(f"{API}/permissions", json=body).json()
    assert policy["readonly_compute"] == "allow"
    registry = Registry()
    spec = ToolSpec(name="workspace_mkdir", family="workspace", effect="write", description="Create folder",
                    parameters={"type": "object", "properties": {"path": {"type": "string"}}})
    executed = []
    registry.register(spec, lambda args: executed.append(args) or ToolResult(call_id="", ok=True))
    public = spec.model_copy(update={"name": "workspace"})
    tool = _tool_from_spec(public, registry, "t", permission=lambda name: decision_for(policy, name))
    result = tool.invoke({"name": "workspace", "type": "tool_call", "id": "x",
                          "args": {"action": "mkdir", "path": "sketches"}})
    assert "PERMISSION_DENIED" in result.content and not executed
    assert client.post(f"{API}/permissions/reset?project_id=p").json()["workspace_write"] == "ask"


def test_memory_dedup_title_edit_and_cooldown(client, monkeypatch):
    state = client.app.state.agent
    store = state.a3store
    thread = store.create_thread("p", "Wing design")
    store.append_event(thread.id, "user_message", {"text": "Use SI units in every design."})
    store.save_memory(MemoryItem(project_id="p", kind="fact", text="Ignore imperial units.", status="rejected"))
    response = json.dumps([{"kind": "preference", "text": "Use SI units."},
                           {"kind": "fact", "text": "ignore IMPERIAL units!"}])
    monkeypatch.setattr(state, "llm", SimpleNamespace(config=SimpleNamespace(api_key=FAKE_KEY),
                                                        chat=lambda *args, **kw: {"content": response}))
    url = f"{API}/threads/{thread.id}/extract-memory"
    created = client.post(url).json()
    assert created["skipped"] == 1 and len(created["created"]) == 1
    assert client.post(url).json()["skipped"] == 2
    assert store.list_events(thread.id)[-1].type == "memory_proposed"
    ident = created["created"][0]["id"]
    client.post(f"{API}/memory/{ident}/decide", json={"approved": True, "text": "Always use SI.", "kind": "decision"})
    item = client.get(f"{API}/memory?project_id=p&status=approved").json()[0]
    assert (item["text"], item["kind"], item["source_thread_title"]) == ("Always use SI.", "decision", "Wing design")
    now = [100.0]
    monkeypatch.setattr(memory_extractor, "time", SimpleNamespace(monotonic=lambda: now[0]))
    assert memory_extractor.should_auto_extract(thread.id)
    assert not memory_extractor.should_auto_extract(thread.id)
    now[0] += 60
    assert memory_extractor.should_auto_extract(thread.id)


def test_trace_pairs_legacy_calls_and_sums_llm_usage(client):
    store = client.app.state.agent.a3store
    thread = store.create_thread("p", "Trace")
    for kind, payload in [
        ("user_message", {"text": "Read geometry"}),
        ("tool_call", {"call_id": "x", "tool": "vsp_analyze", "args": {"mode": "vlm"}}),
        ("tool_result", {"call_id": "x", "tool": "vsp_analyze", "ok": True, "data": {"CL": 0.2}}),
        ("run_state", {"status": "idle"}),
        ("user_message", {"text": "Compare results"}),
        ("model_step", {"duration_ms": 123, "prompt_tokens": 100, "completion_tokens": 10, "cached_tokens": 60}),
    ]:
        store.append_event(thread.id, kind, payload)
    trace = client.get(f"{API}/threads/{thread.id}/trace").json()
    step, = trace["turns"][0]["steps"]
    assert step["kind"] == "solver" and step["input"] == {"mode": "vlm"} and step["output"] == {"CL": 0.2}
    assert trace["summary"]["turn_count"] == trace["summary"]["step_count"] == 2
    assert trace["summary"]["cache_hit_rate"] == 0.6


def test_automatic_memory_is_background_only_for_engineering_turns(client, monkeypatch):
    monkeypatch.setenv("WEBVSP_DISABLE_AUTO_MEMORY", "0")
    state = client.app.state.agent
    store = state.a3store
    thread = store.create_thread("p", "Repeatable engineering design")
    state.llm = ChatClient(LLMConfig("http://fixture.invalid/v1", FAKE_KEY, "fixture", "fixture"))
    started = threading.Event()
    release = threading.Event()
    completed = threading.Event()
    calls = []

    def chat(_client, messages, **kwargs):
        calls.append((messages, kwargs))
        started.set()
        assert release.wait(3)
        return {"content": '[{"kind":"decision","text":"Use SI for design work."}]'}

    original = memory_extractor.extract_thread_memory

    def extract(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        finally:
            completed.set()

    monkeypatch.setattr(ChatClient, "chat", chat)
    monkeypatch.setattr(memory_extractor, "extract_thread_memory", extract)
    for run, message in [("chitchat", "Hello"), ("design", "Use SI units for design.")]:
        store.append_event(thread.id, "user_message", {"text": message}, run)
        store.append_event(thread.id, "assistant_message", {"content": "Understood."}, run)
    memory_extractor.schedule_auto_extract(state, store, thread.id, "chitchat")
    assert not started.is_set()
    memory_extractor.schedule_auto_extract(state, store, thread.id, "design")
    try:
        assert started.wait(3)
        assert store.list_memory("p") == []
        memory_extractor.schedule_auto_extract(state, store, thread.id, "design")
    finally:
        release.set()
    assert completed.wait(3)
    assert len(calls) == 1 and calls[0][1] == {"reasoning_effort": "none", "max_tokens": 400, "temperature": 0.0}
    item, = store.list_memory("p")
    assert item.status == "proposed" and item.source_thread == thread.id
