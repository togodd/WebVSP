import json
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
from langchain.agents.middleware import ModelResponse
from langchain_core.messages import AIMessage

from app.agent3.text_tool_calls import TextToolCallMiddleware, parse_dsml_tool_calls
from app.api.main import create_app
from app.config import Settings
from tests.test_agent3_save_guard import ScriptedModel


def _sample():
    bar = "\uff5c"
    return (
        "先在隔离体中完成计算。\n\n"
        f"<{bar}DSML{bar} calls>\n"
        f"<{bar}DSML{bar} invoke name=\"constraint_analysis\">\n"
        f"<{bar}DSML{bar} parameter name=\"mass_kg\" string=\"false\">350</{bar}DSML{bar} parameter>\n"
        f"<{bar}DSML{bar} parameter name=\"options\" string=\"false\">"
        f"{json.dumps({'cruise_speed_mps': 30})}</{bar}DSML{bar} parameter>\n"
        f"</{bar}DSML{bar} invoke>\n"
        f"<{bar}DSML{bar} invoke name=\"view_image\">\n"
        f"<{bar}DSML{bar} parameter name=\"candidate_ref\" string=\"true\">candidate</{bar}DSML{bar} parameter>\n"
        f"</{bar}DSML{bar} invoke>\n"
        f"</{bar}DSML{bar} calls>"
    )


def test_dsml_text_calls_parse_only_for_the_exposed_tool_surface():
    prose, calls = parse_dsml_tool_calls(_sample(), {"constraint_analysis"})
    assert prose == "先在隔离体中完成计算。"
    assert len(calls) == 1
    assert calls[0]["name"] == "constraint_analysis"
    assert calls[0]["args"] == {"mass_kg": 350, "options": {"cruise_speed_mps": 30}}
    assert calls[0]["type"] == "tool_call" and calls[0]["id"].startswith("call_")


def test_dsml_middleware_rewrites_message_into_real_tool_calls():
    request = SimpleNamespace(tools=[SimpleNamespace(name="constraint_analysis")])
    response = ModelResponse(result=[AIMessage(content=_sample())])
    result = TextToolCallMiddleware().wrap_model_call(request, lambda _: response)
    message = result.result[0]
    assert message.content == "先在隔离体中完成计算。"
    assert [call["name"] for call in message.tool_calls] == ["constraint_analysis"]
    assert message.additional_kwargs["webvsp_recovered_text_tool_calls"] == 1


def test_dsml_middleware_never_executes_a_withheld_tool():
    request = SimpleNamespace(tools=[SimpleNamespace(name="calculate")])
    response = ModelResponse(result=[AIMessage(content=_sample())])
    result = TextToolCallMiddleware().wrap_model_call(request, lambda _: response)
    message = result.result[0]
    assert message.tool_calls == []
    assert "DSML" in message.content


def test_text_encoded_call_executes_through_the_real_agent_graph(tmp_path):
    bar = "\uff5c"
    text_call = (
        "先执行确定性计算。\n"
        f"<{bar}DSML{bar} calls>\n"
        f"<{bar}DSML{bar} invoke name=\"calculate\">\n"
        f"<{bar}DSML{bar} parameter name=\"expression\" string=\"true\">1 + 2</{bar}DSML{bar} parameter>\n"
        f"</{bar}DSML{bar} invoke>\n"
        f"</{bar}DSML{bar} calls>"
    )
    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        state.a3llm_override = ScriptedModel(replies=[
            AIMessage(content=text_call),
            AIMessage(content="计算结果为 3。"),
        ])
        project = client.post("/api/projects", json={"name": "text tool"}).json()["id"]
        thread = client.post("/api/agent3/threads", json={"project_id": project}).json()["id"]
        run = client.post(
            f"/api/agent3/threads/{thread}/turns",
            json={"text": "计算 1 + 2"},
        ).json()["run"]["id"]
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and state.a3store.get_run(run).status in {"queued", "running"}:
            time.sleep(.02)
        events = state.a3store.list_events(thread)
        results = [event.payload for event in events if event.run_id == run and event.type == "tool_result"]
        assert [(result["tool"], result["ok"]) for result in results] == [("calculate", True)]
        answers = [event.payload["content"] for event in events
                   if event.run_id == run and event.type == "assistant_message"
                   and event.payload.get("source") != "runtime"]
        assert answers[-1] == "计算结果为 3。"
