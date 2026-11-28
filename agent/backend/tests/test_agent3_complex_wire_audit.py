"""Observe Agent3's real ChatOpenAI serialization, without a provider or a browser."""
from __future__ import annotations

import json
import re
import socket
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain.agents.middleware import TodoListMiddleware
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.sqlite import SqliteSaver

from app.agent3 import skills
from app.agent3.candidates import Candidate, CandidateStore
from app.agent3.langchain_engine import LangChainRuntime
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.agent3.tools_impl import build_registry
from app.compute.registry import HostRegistry
from app.models.client import LLMConfig


MODEL = "wire-audit-model"
ENDPOINT = "https://agent3-wire.invalid/v1"
API_KEY = "wire-fixture-not-a-real-key"
SESSION = "wire-audit-session"
PROJECT = "wire-audit-project"
NAME = "wire-audit-method"
VERSION = "3.2.1"
DESCRIPTION = "A synthetic wire audit method."
HEADING = "Selected audit method"
BODY_MARKER = "SYNTHETIC_SECTION_MARKER_67d21"
UNSELECTED = "SYNTHETIC_UNSELECTED_MARKER_327b"
PRIVATE = "SYNTHETIC_PRIVATE_CHECKPOINT_44b6"
USER_TEXT = "Read the audit fixture method. USER_TEXT_457ac"
ANSWER = "Fixture method received. ASSISTANT_TEXT_88ac2"
SECTION = f"## {HEADING}\n\n记录 {BODY_MARKER}."
OUTLINE = [{"index": 1, "heading": None, "level": 0},
           {"index": 2, "heading": HEADING, "level": 2}]
CALL_IDS = ("call_wire_directory", "call_wire_section", "call_wire_candidate")
TOOL_NAMES = ("skill_load", "skill_load", "candidate_list")
REGISTRY_NAMES = ("skill.load", "skill.load", "candidate.list")
ARTIFACT_ONLY = "SYNTHETIC_ARTIFACT_TAIL_61af"
CANDIDATE_OBJECTIVE = "Synthetic candidate receipt prefix. " * 600 + ARTIFACT_ONLY


@pytest.fixture
def isolated_wire(monkeypatch, tmp_path):
    def deny_network(*args, **kwargs):
        pytest.fail("The wire audit must not resolve or connect to a network address")

    monkeypatch.setattr(socket, "getaddrinfo", deny_network)
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
    # Keep HTTP and SQLite away from real user configuration, even when run alone.
    for variable in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "WEBVSP_AGENT_HOME"):
        monkeypatch.setenv(variable, str(tmp_path))
    for variable in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2",
                     "LANGCHAIN_OPENAI_TCP_KEEPALIVE"):
        monkeypatch.setenv(variable, "false")
    for variable in ("OPENAI_PROXY", "OPENAI_ORG_ID", "OPENAI_ORGANIZATION", "OPENAI_PROJECT_ID",
                     "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", API_KEY)
    monkeypatch.setenv("WEBVSP_AGENT_TRACE_AUDIT", "1")
    monkeypatch.setenv("WEBVSP_AGENT_REASONING_EFFORT", "low")
    monkeypatch.setenv("WEBVSP_CONTEXT_TOKENS", "60000")
    monkeypatch.setenv("WEBVSP_CONTEXT_KEEP", "12")
    for kind in ("MODEL", "TOOL", "PYTHON"):
        monkeypatch.setenv(f"WEBVSP_AGENT_BATCH_{kind}_CALLS", "500")

    connect = sqlite3.connect
    db_path = tmp_path / "agent.sqlite3"
    checkpoint_path = tmp_path / "checkpoint.sqlite3"
    allowed = {db_path.resolve(), checkpoint_path.resolve()}

    def connect_only_to_test_db(database, *args, **kwargs):
        assert Path(database).resolve() in allowed, "Unexpected SQLite database in wire audit"
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect_only_to_test_db)
    store = AgentStore(db_path)
    skill_dir = tmp_path / NAME
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "scripts" / "sample.py").write_text("def run(payload):\n    return payload\n", encoding="utf-8")
    # Oversized overall, but the chosen section fits in a single observation.
    skill = (f"---\nname: {NAME}\nversion: {VERSION}\ndescription: {DESCRIPTION}\n---\n"
             f"{UNSELECTED}\n" + "Illustrative background only. " * 400 + f"\n\n{SECTION}\n")
    (skill_dir / "SKILL.md").write_bytes(skill.encode("utf-8"))
    digest = sha256(skill.encode("utf-8")).hexdigest()[:16]
    skills.install(store, PROJECT, skill_dir)
    assert skills.trial(store, PROJECT, NAME)["passed"]
    assert skills.enable(store, PROJECT, NAME)["digest"] == digest

    with closing(sqlite3.connect(checkpoint_path, check_same_thread=False)) as connection:
        state = SimpleNamespace(llm=SimpleNamespace(config=LLMConfig(ENDPOINT, API_KEY, MODEL, SESSION)),
                                a3checkpointer=SqliteSaver(connection), hosts=HostRegistry(), a3retry="never")
        yield state, store, digest, skill_dir


def _fingerprint(definitions):
    # Ignore list order here; the audit-vs-wire assertion separately tests order.
    ordered = sorted(definitions, key=lambda item: item["function"]["name"])
    return sha256(json.dumps(ordered, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _registry_reference(state, store, bound):
    # Before running the graph, construct a reference from registered specs (not
    # from AuditMiddleware or the captured HTTP payload). The native todo schema
    # is not in the WebVSP registry. Normalize schemas with LangChain's public API.
    owner = LangChainRuntime(state, store)
    owner._browser_binding = bound
    registry = build_registry(owner, PROJECT)
    specs = {re.sub(r"[^A-Za-z0-9_-]", "_", spec.name): spec for spec in registry.specs()}
    assert len(specs) == len(registry.specs()), "Two registered names collide on the wire"
    definitions = [convert_to_openai_tool(tool) for tool in TodoListMiddleware().tools]
    assert [tool["function"]["name"] for tool in definitions] == ["write_todos"]

    def not_executable(**kwargs):
        raise AssertionError("Registry reference tools only describe schemas")

    for name, spec in specs.items():
        reference = StructuredTool.from_function(
            func=not_executable, name=name, description=spec.description, args_schema=spec.parameters,
        )
        definitions.append(convert_to_openai_tool(reference))
    expected_effects = {"skill_load": "read", "python_run": "execute", "candidate_create": "write"}
    if bound:
        expected_effects.update(geometry_inspect="read", design_candidate_create="artifact",
                                analysis_submit="execute", workspace_save_candidate="write")
    else:
        expected_effects.update(analysis_status="read", workspace_write="write", report_build="artifact")
    assert {name: specs[name].effect for name in expected_effects} == expected_effects
    return set(specs) | {"write_todos"}, _fingerprint(definitions), len(specs)


def _check_declared_tools(definitions, expected_names, registry_digest, bound):
    functions = {item["function"]["name"]: item["function"] for item in definitions}
    assert len(functions) == len(definitions)
    assert functions.keys() == expected_names
    for item in definitions:
        assert set(item) == {"type", "function"} and item["type"] == "function"
        assert set(item["function"]) == {"name", "description", "parameters"}
    required = {"skill_load": {"name"}, "skill_run": {"skill", "script"}, "write_todos": {"todos"},
                "task_budget": {"task_id", "reason"}, "ask_user": {"question", "options"}}
    if bound:
        required.update(geometry_inspect={"model_ref", "geometry_id", "include"},
                        design_candidate_create={"base_ref", "operations"},
                        analysis_submit={"model_ref", "kind", "conditions"},
                        workspace_save_candidate={"candidate_ref", "path"})
        geometry = functions["geometry_inspect"]["parameters"]["properties"]
        assert {"section", "section_id", "parameter_names"} <= geometry.keys()
        station = next(branch for branch in geometry["section"]["anyOf"] if branch["type"] == "object")
        assert set(station["required"]) == {"surface_index", "section_index"}
        conditions = functions["analysis_submit"]["parameters"]["properties"]["conditions"]
        assert set(conditions["required"]) == {"alpha_start_deg", "alpha_end_deg", "alpha_points"}
        operations = functions["design_candidate_create"]["parameters"]["properties"]["operations"]
        set_parameter = next(option for option in operations["items"]["oneOf"]
                             if option["properties"]["kind"]["const"] == "set_parameter")
        assert set(set_parameter["required"]) == {"kind", "target", "parameter"}
        assert not {"design_candidate_build", "design_candidate_edit", "agent_workspace_write_bytes"} & functions.keys()
    else:
        required.update(analysis_status={"task_id"}, workspace_write={"path", "text"})
        assert set(functions["analysis_submit"]["parameters"]["properties"]) == {"alpha_start", "alpha_end", "alpha_npts"}
        assert "geometry_inspect" not in functions
    for name, fields in required.items():
        parameters = functions[name]["parameters"]
        assert set(parameters["required"]) == fields, name
        assert fields <= parameters["properties"].keys(), name
    assert set(functions["skill_load"]["parameters"]["properties"]) == {"name", "section"}
    assert functions["skill_load"]["parameters"]["properties"]["section"]["type"] == "integer"
    assert functions["skill_load"]["parameters"]["additionalProperties"] is False
    assert _fingerprint(definitions) == registry_digest, "Wire definitions differ from the registered projection"


def _reply(index, message, finish_reason):
    return httpx.Response(200, json={
        "id": f"chatcmpl-wire-{index}", "object": "chat.completion", "created": 1, "model": MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19},
    })


def _wire_tools(request):
    return [message for message in request["messages"] if message["role"] == "tool"]


def _wire_system_text(request):
    system, = (message for message in request["messages"] if message["role"] == "system")
    content = system["content"]
    if isinstance(content, str):
        return content
    assert all(block["type"] == "text" for block in content)
    return "".join(block["text"] for block in content)


@pytest.mark.parametrize("bound", [False, True], ids=["unbound", "browser-bound-offline"])
def test_agent3_complex_skill_and_audit_at_chat_openai_wire(isolated_wire, monkeypatch, bound):
    state, store, digest, skill_dir = isolated_wire
    expected_names, registry_digest, registered_count = _registry_reference(state, store, bound)
    captured, offered = [], []
    metadata = ["Available skills (metadata only; call skill_load for the body or section directory):",
                f"- {NAME}@{VERSION} digest={digest}: {DESCRIPTION} [scripts: sample.py]"]

    def provider(request):
        assert request.method == "POST" and str(request.url) == ENDPOINT + "/chat/completions"
        assert request.headers["authorization"] == f"Bearer {API_KEY}"
        assert request.headers["x-opencode-session"] == SESSION
        body = json.loads(request.read())
        captured.append(body)
        index = len(captured) - 1
        assert index <= len(CALL_IDS), "Unexpected request (or retry)"
        assert body["model"] == MODEL and not body.get("stream")
        assert body["reasoning_effort"] == "low"
        _check_declared_tools(body["tools"], expected_names, registry_digest, bound)
        assert not {"artifact", "checkpoint", "thread_id", "run_id", "api_key"} & body.keys()
        wire = json.dumps(body, ensure_ascii=False)
        assert all(secret not in wire for secret in (PRIVATE, UNSELECTED, ARTIFACT_ONLY, str(skill_dir), API_KEY, SESSION))
        system = _wire_system_text(body)
        lines = system.splitlines()
        start = lines.index(metadata[0])
        assert [lines[start], *(line for line in lines[start + 1:] if line.startswith("- "))] == metadata
        assert system.count(NAME) == 1
        assert BODY_MARKER not in system and HEADING not in system
        observations = _wire_tools(body)
        assert [item["tool_call_id"] for item in observations] == list(CALL_IDS[:index])
        assert all(set(item) == {"role", "tool_call_id", "content"} for item in observations)
        if index == 0:
            assert HEADING not in wire
        if index < 2:
            assert BODY_MARKER not in wire
        if index >= 1:
            directory = json.loads(observations[0]["content"])["data"]
            assert directory["name"] == NAME and directory["version"] == VERSION and directory["digest"] == digest
            assert directory["body"] is None and directory["section"] is None
            assert directory["section_count"] == 2 and directory["sections"] == OUTLINE
        if index >= 2:
            loaded = json.loads(observations[1]["content"])["data"]
            assert loaded["body"] == SECTION and loaded["section"] == 2 and loaded["digest"] == digest
            assert wire.count(BODY_MARKER) == 1
        if index == 3:
            preview = json.loads(observations[2]["content"])
            assert preview["ok"] and preview["truncated"] and "data" not in preview
            assert "Synthetic candidate receipt prefix." in preview["data_preview"]
            offered.append([])
            return _reply(index, {"role": "assistant", "content": ANSWER}, "stop")
        if index == 0:
            args = {"name": f"{NAME}@{VERSION}"}
        elif index == 1:
            args = {"name": NAME, "section": directory["sections"][1]["index"]}
        else:
            args = {}
        call = {"id": CALL_IDS[index], "type": "function",
                "function": {"name": TOOL_NAMES[index], "arguments": json.dumps(args)}}
        offered.append([call])
        return _reply(index, {"role": "assistant", "content": None, "tool_calls": [call]}, "tool_calls")

    # Swap only the HTTPX transport under Agent3's production cancellation wrapper.
    # The agent, ChatOpenAI model/adapter, OpenAI SDK, tools and audit are not replaced.
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(provider))
    thread = store.create_thread(PROJECT)
    tasks = EngineeringTaskStore(store)
    task = tasks.ensure_task(thread.id, PROJECT, "Inspect the synthetic method")
    tasks.update(task["id"], checkpoint={"internal": PRIVATE})
    # Read-only candidate_list gives the real Adapter a result that needs preview
    # truncation, independent of the separate section-size limit in skill_load.
    CandidateStore(store).save(Candidate(project_id=PROJECT, objective=CANDIDATE_OBJECTIVE))
    run = store.create_run(thread.id, browser_session_id=SESSION if bound else None)
    runtime = LangChainRuntime(state, store)
    runtime.run_turn(thread, run, USER_TEXT)
    finished = store.get_run(run.id)
    assert finished.status == "done", finished.error
    assert len(captured) == len(CALL_IDS) + 1
    assert [message["role"] for message in captured[0]["messages"]] == ["system", "user"]
    assert captured[0]["messages"][1]["content"] == USER_TEXT
    for index, request in enumerate(captured):
        assert [call for msg in request["messages"] for call in msg.get("tool_calls", [])] == [
            call for batch in offered[:index] for call in batch
        ]

    snapshot = state.a3checkpointer.get_tuple({"configurable": {"thread_id": thread.id}})
    checkpoint_messages = snapshot.checkpoint["channel_values"]["messages"]
    assert checkpoint_messages[-1].content == ANSWER
    memory_tools = [msg for msg in checkpoint_messages if isinstance(msg, ToolMessage)]
    assert [msg.tool_call_id for msg in memory_tools] == list(CALL_IDS)
    for index, (persisted, wire_message) in enumerate(zip(memory_tools, _wire_tools(captured[-1]), strict=True)):
        artifact = persisted.artifact
        assert persisted.name == TOOL_NAMES[index] and artifact["tool"] == REGISTRY_NAMES[index]
        assert persisted.content == wire_message["content"]
        content = json.loads(persisted.content)
        is_preview = index == 2
        assert artifact["model_output_truncated"] is is_preview and artifact["ok"] is True
        if is_preview:
            assert artifact["data"]["candidates"][0]["objective"] == CANDIDATE_OBJECTIVE
            assert ARTIFACT_ONLY not in persisted.content
        else:
            assert artifact["data"] == content["data"]
        assert artifact["call_id"] != persisted.tool_call_id  # Registry vs provider identity
        assert all(artifact["call_id"] not in json.dumps(request) for request in captured)
        assert {"artifact", "call_id", "duration_ms", "evidence_id", "model_output_truncated"}.isdisjoint(content)
    assert memory_tools[0].artifact["data"]["body"] is None
    assert memory_tools[1].artifact["data"]["body"] == SECTION
    results = [event.payload for event in store.list_events(thread.id) if event.type == "tool_result"]
    assert [(row["call_id"], row["tool"], row["data"]) for row in results] == [
        (message.tool_call_id, message.artifact["tool"], message.artifact["data"]) for message in memory_tools
    ]

    recorded, rows, cursor = store.read_audit(run.id, after=0, limit=100)
    assert recorded and cursor is None

    def by_kind(kind):
        return [row["metadata"] for row in rows if row["kind"] == kind]

    spans = ["model_started", "model_finished"]
    dispatch = ["tool_entered", "registry_entered", "registry_returned", "tool_returned"]
    assert [row["kind"] for row in rows] == ["runtime_ready", *spans, *((dispatch + spans) * len(CALL_IDS))]
    ready, = by_kind("runtime_ready")
    assert ready["browser_bound"] is bound and ready["tool_count"] == registered_count
    starts, ends = by_kind("model_started"), by_kind("model_finished")
    assert len({item["invocation_id"] for item in starts}) == len(captured)
    for start, end, request, reply_calls in zip(starts, ends, captured, offered, strict=True):
        names = [item["function"]["name"] for item in request["tools"]]
        ids = [item["tool_call_id"] for item in _wire_tools(request)]
        assert start["invocation_id"] == end["invocation_id"]
        assert start["model"] == request["model"]
        assert start["schema_count"] == len(names) == registered_count + 1
        assert start["tool_names"] == names[:64]
        assert start["message_count"] == len(request["messages"]) - 1  # The system message is counted separately.
        assert start["system_bytes"] == len(_wire_system_text(request).encode("utf-8"))
        assert start["observation_count"] == len(ids) and start["observation_ids"] == ids
        assert end["ok"] is True and end["invalid_call_count"] == 0
        assert end["offered_call_count"] == len(reply_calls)
        assert end["offered_call_ids"] == [call["id"] for call in reply_calls]
        assert end["finish_reason"] == ("tool_calls" if reply_calls else "stop")
        assert (end["input_tokens"], end["output_tokens"], end["total_tokens"]) == (12, 7, 19)
    attempts = by_kind("tool_entered")
    assert len({item["attempt_id"] for item in attempts}) == len(CALL_IDS)
    for index, wire_message in enumerate(_wire_tools(captured[-1])):
        assert attempts[index]["known_tool"] is True
        for kind in dispatch:
            item = by_kind(kind)[index]
            assert (item["call_id"], item["tool"], item["attempt_id"]) == (
                wire_message["tool_call_id"], TOOL_NAMES[index], attempts[index]["attempt_id"])
        returned = by_kind("tool_returned")[index]
        assert returned["message_bytes"] == len(wire_message["content"].encode("utf-8"))
        assert returned["ok"] is True and returned["truncated"] is (index == 2)
    audit_json = json.dumps(rows, ensure_ascii=False)
    assert all(secret not in audit_json for secret in (
        USER_TEXT, ANSWER, NAME, digest, BODY_MARKER, UNSELECTED, ARTIFACT_ONLY, PRIVATE, str(skill_dir), API_KEY,
        *(msg.artifact["call_id"] for msg in memory_tools),
    ))
