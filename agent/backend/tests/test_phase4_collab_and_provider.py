"""Phase 4 regression tests: approval session rebind, ephemeral tool_progress, provider probe polish."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.agent3.engine_executor import BrowserWasmExecutor
from app.agent3.models import Approval, ToolCall
from app.agent3.provider_client import (
    build_chat_completion_kwargs,
    probe_streaming_tool_call,
)
from app.agent3.provider_config import LLMConfig
from app.agent3.routes.schemas import ApprovalIn
from app.agent3.store import AgentStore


def test_approval_in_and_claim_rebind_browser_session(tmp_path):
    """After a browser refresh, approving with the new browser_session_id rebinds a3_run_hosts."""
    old_sid = "11111111-1111-4111-8111-111111111111"
    new_sid = "22222222-2222-4222-8222-222222222222"

    body = ApprovalIn(approved=True, scope="once", browser_session_id=new_sid)
    assert body.browser_session_id == new_sid

    store = AgentStore(tmp_path / "agent.db")
    thread = store.create_thread("proj-refresh", "refresh-approval")
    run, _, _ = store.enqueue_run(thread.id, old_sid, message={"text": "apply model"})
    assert store.run_host(run.id) == old_sid

    assert store.claim_queued_run(thread.id, run.id)
    approval = Approval(
        thread_id=thread.id,
        run_id=run.id,
        project_id=thread.project_id,
        call=ToolCall(id="call_apply", name="design_vsp", arguments={"action": "apply_live"}),
        reason="confirm live apply",
    )
    assert store.publish_approval(approval)

    claimed = store.claim_approval(approval.id, True, browser_session_id=new_sid)
    assert claimed is not None
    assert claimed.status == "approved"
    assert store.run_host(run.id) == new_sid


def test_tool_progress_is_ephemeral_and_writes_zero_sqlite_rows(tmp_path, monkeypatch):
    """Browser progress heartbeats flow over SSE event_bus without bloating a3_events."""
    store = AgentStore(tmp_path / "ephemeral.db")
    thread = store.create_thread("proj-progress", "progress-thread")
    run, _, _ = store.enqueue_run(thread.id, "11111111-1111-4111-8111-111111111111", message={"text": "run"})

    published: list[tuple[str, str, dict]] = []
    orig_pub = store.event_bus.publish_ephemeral

    def spy_pub(tid: str, ev_type: str, payload: dict) -> None:
        published.append((tid, ev_type, payload))
        orig_pub(tid, ev_type, payload)

    monkeypatch.setattr(store.event_bus, "publish_ephemeral", spy_pub)

    from app.compute import websocket_host
    import app.agent3.engine_executor as ee

    def fake_call_browser(state, session, project, run_id, api, payload, cancel):
        cb = websocket_host.browser_progress.get()
        assert cb is not None
        cb({"stage": "vspaero", "percent": 40, "message": "solving alpha=2"})
        cb({"stage": "vspaero", "percent": 80, "message": "solving alpha=6"})
        return {"ok": True}

    monkeypatch.setattr(ee, "call_browser", fake_call_browser)

    hosts = SimpleNamespace(
        session=lambda sid: object(),
        snapshot_handles=lambda sid: set(),
        clear_snapshots=lambda sid: None,
        remember_snapshot=lambda sid, sha: None,
    )
    runtime = SimpleNamespace(
        store=store,
        state=SimpleNamespace(hosts=hosts),
        _thread_id=thread.id,
        _browser_run=run.id,
        _browser_project=thread.project_id,
        _browser_session="11111111-1111-4111-8111-111111111111",
        current_cancel=lambda: None,
    )
    before_events = len(store.list_events(thread.id, after=0))
    res = BrowserWasmExecutor(runtime).request("engineering_design_native_analysis", {"kind": "vspaero"})
    assert res == {"ok": True}
    after_events = len(store.list_events(thread.id, after=0))
    assert after_events == before_events

    assert len(published) == 2
    assert published[0][0] == thread.id
    assert published[0][1] == "tool_progress"
    assert published[0][2]["seq"] == 0
    assert published[0][2]["type"] == "tool_progress"
    assert published[0][2]["payload"]["percent"] == 40
    assert "_after" not in published[0][2]


def test_gpt6_omits_temperature_when_reasoning_enabled():
    cfg = LLMConfig(
        session="test-gpt6",
        base_url="https://api.openai.com/v1",
        api_key="sk-test",
        model="gpt-6-preview",
        thinking_protocol="openai_reasoning_effort",
    )
    with_effort = build_chat_completion_kwargs(
        cfg,
        [{"role": "user", "content": "hi"}],
        reasoning_effort="low",
    )
    assert "temperature" not in with_effort
    assert with_effort["reasoning_effort"] == "low"

    no_effort = build_chat_completion_kwargs(
        cfg,
        [{"role": "user", "content": "hi"}],
        reasoning_effort="off",
    )
    assert "temperature" in no_effort


def test_probe_streaming_tool_call_uses_1024_token_budget(monkeypatch):
    """Thinking models get up to 1024 output tokens during stage-2 tool probe instead of 256."""
    import app.agent3.provider_client as pc

    captured: dict = {}

    class _FakeStream:
        def __aiter__(self):
            async def _gen():
                yield SimpleNamespace(
                    model="deepseek-r1",
                    usage=None,
                    choices=[
                        SimpleNamespace(
                            finish_reason="tool_calls",
                            delta=SimpleNamespace(
                                content=None,
                                reasoning_content="thinking..." * 40,
                                tool_calls=[
                                    SimpleNamespace(
                                        index=0,
                                        id="call_probe_1",
                                        function=SimpleNamespace(name="ping", arguments='{"message":"ok"}'),
                                    )
                                ],
                            ),
                        )
                    ],
                )

            return _gen()

    class _FakeClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            captured.update(kwargs)
            return _FakeStream()

        async def close(self):
            return None

    cfg = LLMConfig(
        session="test-probe",
        base_url="http://127.0.0.1:9999/v1",
        api_key="sk-test",
        model="deepseek-r1",
        context_window=65536,
        max_output_tokens=4096,
    )
    monkeypatch.setattr(pc, "_build_openai_client", lambda state, c: (_FakeClient(), c))

    res = probe_streaming_tool_call(cfg, reasoning_effort="low")
    assert res["ok"] is True
    assert res["status"] == "passed"
    assert captured.get("max_completion_tokens") == 1024 or captured.get("max_tokens") == 1024


def test_fs_read_pattern_supports_pipe_alternation():
    """fs_read pattern='a|b|c' matches lines containing any alternative token (e.g. /docs/api/aerolib)."""
    from app.agent3.fs_tools import _format_numbered_slice

    doc = "\n".join([
        "atmosphere(alt_m, velocity_m_s)",
        "hover_power(weight_n, disk_area_m2)",
        "ducted_fan_thrust(power_w, diameter_m)",
        "wing_loading(mass_kg, area_m2)",
    ])
    res = _format_numbered_slice(doc, line_start=1, line_count=50, pattern="hover|duct|propulsion")
    assert res["matched_lines"] == 2
    assert "hover_power" in res["content"]
    assert "ducted_fan_thrust" in res["content"]
    assert "wing_loading" not in res["content"]


def test_aerolib_performance_accepts_max_power_and_max_thrust_aliases():
    """aerolib.performance normalizes max_power_kw -> power_sl_kw and max_thrust_n -> thrust_weight_sl."""
    from app.engineering import aerolib as al

    out = al.performance(
        aircraft_class="uav",
        propulsion_type="electric",
        mtow_kg=40.0,
        sref_m2=1.2,
        aspect_ratio=6.5,
        cd0=0.028,
        oswald_e=0.80,
        cl_max=1.35,
        cruise_altitude_m=0.0,
        v_cruise_m_s=28.0,
        max_power_kw=24.0,
        max_thrust_n=530.0,
        save=False,
    )
    assert isinstance(out, dict)
    assert out.get("applicability", {}).get("applicable") is True
