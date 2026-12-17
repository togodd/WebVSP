"""End-to-end backend tests for thread-level model isolation, approval resume safety,
dynamic context budgets, keyless memory extraction, cross-thread token isolation,
and cross-environment project bundle import/export.
"""
from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from app import bootstrap
from app.agent3.context_assembler import (
    ContextBudgetExceededError,
    maybe_compact_history,
    preflight_check_context_budget,
)
from app.agent3.memory_extractor import extract_thread_memory
from app.agent3.models import Approval, ToolCall
from app.agent3.provider_config import (
    IMPORTED_PROVIDER_SENTINEL,
    build_run_llm_snapshot,
    resolve_context_budget,
)
from app.api.main import create_app
from app.config import Settings
from app.models.client import LLMConfig


def _clear_llm_env(monkeypatch):
    monkeypatch.setattr(bootstrap, "load_env_file", lambda: None)
    for key in (
        "WEBVSP_AGENT_FIXED_PROVIDER",
        "WEBVSP_AGENT_LLM_BASE_URL",
        "WEBVSP_AGENT_LLM_API_KEY",
        "WEBVSP_AGENT_LLM_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


def _start_sse_gateway(reply_prefix: str, *, prompt_tokens: int = 1200):
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            req = json.loads(raw)
            seen.append({"headers": dict(self.headers), "body": req})
            model_name = req.get("model") or "model"
            if req.get("stream"):
                c1 = {
                    "id": "cmpl-1",
                    "object": "chat.completion.chunk",
                    "model": model_name,
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": f"{reply_prefix}:{model_name}"}, "finish_reason": None}],
                }
                c2 = {
                    "id": "cmpl-1",
                    "object": "chat.completion.chunk",
                    "model": model_name,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 12, "total_tokens": prompt_tokens + 12},
                }
                body = (f"data: {json.dumps(c1)}\n\ndata: {json.dumps(c2)}\n\ndata: [DONE]\n\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            # Non-streaming (memory extractor or summary)
            content = json.dumps([{"kind": "decision", "text": f"Prefer {reply_prefix} wing sweep 12 deg"}])
            payload = {
                "id": "cmpl-sync",
                "model": model_name,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, seen


def _wait_thread_idle(client: TestClient, thread_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        last = client.get(f"/api/agent3/threads/{thread_id}").json()
        if last["thread"]["status"] in {"idle", "failed", "paused"}:
            return last
        time.sleep(0.05)
    raise AssertionError(f"thread {thread_id} did not settle: {last.get('thread', {}).get('status')}")


def test_context_budget_invariant_clamps_output_and_preflight_enforces_window():
    # Core P0 #1 invariant: estimated_input + actual_request_output <= context_window
    for window, configured_out in [(32768, 16384), (32768, 4096), (8192, 4096), (8192, 8000)]:
        b = resolve_context_budget(window, configured_out)
        assert b.output_limit is not None
        assert b.effective_input_budget + b.output_limit <= window

    # Unset max_output_tokens omits output_limit while still reserving safe headroom.
    b_none = resolve_context_budget(32768, None)
    assert b_none.output_limit is None
    assert b_none.output_reserve == 4096
    assert b_none.effective_input_budget == 28672

    # Preflight trims oversized tool output first, then raises ContextBudgetExceededError if still over window.
    small_budget = resolve_context_budget(8192, 4096)  # effective_input_budget == 4096
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "x" * 20_000},  # ~5700 tokens (> 4096 even with no tool outputs)
    ]
    with pytest.raises(ContextBudgetExceededError):
        preflight_check_context_budget(msgs, [], small_budget)


def test_small_window_compacts_below_12_messages(tmp_path: Path, monkeypatch):
    _clear_llm_env(monkeypatch)
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "SmallWindow"}).json()["id"]
        state = app.state.agent
        store = state.a3store
        th = store.create_thread(pid, "32K thread")
        run = store.create_run(th.id)
        # Only 3 messages (< 12!), yet one huge tool payload exceeds 75% of 16K budget.
        store.append_message(th.id, "user", "Analyze wing drag", run_id=run.id)
        store.append_message(th.id, "assistant", "", run_id=run.id, tool_calls=[{"id": "c1", "name": "fs_read", "arguments": {}}])
        store.append_message(th.id, "tool", "A" * 45_000, run_id=run.id, tool_call_id="c1", tool_name="fs_read", ok=True)

        small_cfg = LLMConfig(
            base_url="http://127.0.0.1:9/v1",
            api_key="",
            model="small-16k",
            session="s",
            allow_empty_key=True,
            context_window=16384,
            max_output_tokens=2048,
        )
        # Mock deterministic summary so compaction does not hit network.
        state.a3native_client_override = lambda **_: type("R", (), {"content": "Compacted checkpoint summary", "model": "small-16k", "usage": {}})()
        compacted = maybe_compact_history(state, store, th.id, pid, run.id, llm_config=small_cfg)
        assert compacted is True
        after = store.list_messages_since_summary(th.id)
        assert after[0]["role"] == "summary"


def test_dual_thread_isolation_token_isolation_approval_safety_and_bundle_roundtrip(tmp_path: Path, monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("WEBVSP_DISABLE_AUTO_MEMORY", "1")
    gw_a, seen_a = _start_sse_gateway("GW_A", prompt_tokens=24000)
    gw_b, seen_b = _start_sse_gateway("GW_B", prompt_tokens=1900)
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        app = create_app(Settings(tmp_path / "env1"))
        with TestClient(app) as client:
            pid = client.post("/api/projects", json={"name": "IsolationTest"}).json()["id"]

            # Register two intranet keyless gateways with different context windows.
            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "内网网关 A",
                    "base_url": url_a,
                    "default_model": "model-a",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "model-a", "label": "Model A", "context_window": 131072, "enabled": True}],
                },
            ).status_code == 200
            assert client.put(
                "/api/agent3/providers/gw_b",
                json={
                    "name": "内网网关 B",
                    "base_url": url_b,
                    "default_model": "model-b",
                    "enabled": True,
                    "activate": False,
                    "thinking_protocol": "qwen",
                    "models": [{"id": "model-b", "label": "Model B", "context_window": 32768, "enabled": True}],
                },
            ).status_code == 200

            # Thread A inherits global default (gw_a / model-a); Thread B binds explicitly to gw_b / model-b; Thread C stays empty.
            ta = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Thread A"}).json()
            assert ta["provider_id"] == "gw_a"
            assert ta["model_id"] == "model-a"
            assert ta["context_budget"] == 131072

            tb = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Thread B"}).json()
            # Flat PATCH preserves rename contract AND updates binding.
            renamed_b = client.patch(f"/api/agent3/threads/{tb['id']}", json={"title": "Thread B Renamed"}).json()
            assert renamed_b["id"] == tb["id"]
            assert renamed_b["title"] == "Thread B Renamed"
            assert "thread" not in renamed_b

            bound_b = client.patch(
                f"/api/agent3/threads/{tb['id']}",
                json={"provider_id": "gw_b", "model_id": "model-b", "reasoning_effort": "low"},
            ).json()
            assert bound_b["provider_id"] == "gw_b"
            assert bound_b["model_id"] == "model-b"
            assert bound_b["reasoning_effort"] == "low"
            assert bound_b["context_budget"] == 32768

            tc = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Empty Thread C"}).json()

            # Changing global default to gw_b must NOT mutate existing Thread A's binding!
            assert client.post("/api/agent3/provider/select", json={"provider_id": "gw_b", "model_id": "model-b"}).status_code == 200
            assert client.get(f"/api/agent3/threads/{ta['id']}").json()["thread"]["provider_id"] == "gw_a"

            # Run Thread A and Thread B concurrently -> each hits its own gateway!
            r_a = client.post(f"/api/agent3/threads/{ta['id']}/turns", json={"text": "hello A"})
            r_b = client.post(f"/api/agent3/threads/{tb['id']}/turns", json={"text": "hello B"})
            assert r_a.status_code == 202 and r_b.status_code == 202
            res_a = _wait_thread_idle(client, ta["id"])
            res_b = _wait_thread_idle(client, tb["id"])

            assert any(e["type"] == "assistant_message" and "GW_A:model-a" in e["payload"]["content"] for e in res_a["events"])
            assert any(e["type"] == "assistant_message" and "GW_B:model-b" in e["payload"]["content"] for e in res_b["events"])
            assert len(seen_a) >= 1 and len(seen_b) >= 1

            # Cross-thread token isolation: A=24000 (131072), B=1900 (32768), empty C=0 (zero contamination!).
            usage_a = client.get("/api/agent3/usage", params={"project_id": pid, "thread_id": ta["id"]}).json()
            usage_b = client.get("/api/agent3/usage", params={"project_id": pid, "thread_id": tb["id"]}).json()
            usage_c = client.get("/api/agent3/usage", params={"project_id": pid, "thread_id": tc["id"]}).json()
            assert usage_a["last_prompt_tokens"] == 24000 and usage_a["context_budget"] == 131072
            assert usage_b["last_prompt_tokens"] == 1900 and usage_b["context_budget"] == 32768
            assert usage_c["last_prompt_tokens"] == 0

            # Keyless memory extraction works against Thread A's own bound gateway (even though global default is gw_b!).
            seen_a.clear()
            created_mem = extract_thread_memory(app.state.agent, app.state.agent.a3store, ta["id"], manual=True)
            assert len(created_mem) == 1
            assert "GW_A" in created_mem[0]["text"]
            assert len(seen_a) == 1

            # Approval pause: backend blocks model switching while waiting_approval (409 THREAD_RUNNING),
            # AND changing gw_a's base_url aborts approval BEFORE claiming (no deadlock, can stop & rebind!).
            store = app.state.agent.a3store
            run_p, _, _ = store.enqueue_run(
                ta["id"],
                message={"text": "modify wing"},
                llm_snapshot={
                    "provider_id": "gw_a",
                    "connection_uid": store.get_provider("gw_a")["connection_uid"],
                    "base_url": url_a,
                    "model": "model-a",
                    "context_window": 131072,
                    "reasoning_effort": "default",
                },
            )
            assert store.claim_queued_run(ta["id"], run_p.id)
            ap = Approval(thread_id=ta["id"], run_id=run_p.id, call=ToolCall(name="fs_write", arguments={"path": "/work/x.txt"}))
            assert store.publish_approval(ap)

            # While waiting_approval, PATCH model must return 409 THREAD_RUNNING.
            blocked_patch = client.patch(
                f"/api/agent3/threads/{ta['id']}",
                json={"provider_id": "gw_b", "model_id": "model-b"},
            )
            assert blocked_patch.status_code == 409
            assert blocked_patch.json()["detail"]["code"] == "THREAD_RUNNING"

            # Change gw_a base_url (rotates connection_uid) -> approving must fail 409 BEFORE claiming!
            assert client.put(
                "/api/agent3/providers/gw_a",
                json={"base_url": url_b, "default_model": "model-a", "enabled": True, "activate": False},
            ).status_code == 200
            ap_resp = client.post(f"/api/agent3/approvals/{ap.id}", json={"approved": True})
            assert ap_resp.status_code == 409
            assert ap_resp.json()["detail"]["code"] == "MODEL_BINDING_CHANGED"
            # Approval was NOT consumed!
            assert store.get_approval(ap.id).status == "pending"

            # User stops old run -> thread enters paused -> user can now switch model cleanly!
            assert client.post(f"/api/agent3/threads/{ta['id']}/stop").status_code == 200
            rebound = client.patch(
                f"/api/agent3/threads/{ta['id']}",
                json={"provider_id": "gw_b", "model_id": "model-b"},
            )
            assert rebound.status_code == 200
            assert rebound.json()["provider_id"] == "gw_b"

            # Deleting gw_a makes any thread bound to gw_a fail explicitly (no silent fallback).
            td = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Bound to A"}).json()
            assert client.patch(f"/api/agent3/threads/{td['id']}", json={"provider_id": "gw_a", "model_id": "model-a"}).status_code == 200
            assert client.delete("/api/agent3/providers/gw_a").status_code == 200
            turn_deleted = client.post(f"/api/agent3/threads/{td['id']}/turns", json={"text": "hi"})
            assert turn_deleted.status_code == 409
            assert turn_deleted.json()["detail"]["code"] == "MODEL_BINDING_UNAVAILABLE"

            # Export project bundle -> strip provider_id/base_url/secrets, and import into a second env
            # that happens to have a same-named `gw_b` -> imported threads MUST require re-selection!
            exp = client.post(f"/api/projects/{pid}/bundle/export")
            assert exp.status_code == 200
            bundle_bytes = exp.content

        app2 = create_app(Settings(tmp_path / "env2"))
        with TestClient(app2) as client2:
            # Target env has same-named gateway `gw_b`!
            assert client2.put(
                "/api/agent3/providers/gw_b",
                json={"name": "另一环境同名网关", "base_url": url_b, "default_model": "model-b", "enabled": True, "activate": True},
            ).status_code == 200
            imp = client2.post(
                "/api/projects/bundle/import",
                files={"file": ("proj.zip", bundle_bytes, "application/zip")},
            )
            assert imp.status_code in (200, 201), imp.text
            new_pid = imp.json()["project"]["id"]
            imported_threads = client2.get("/api/agent3/threads", params={"project_id": new_pid}).json()
            assert len(imported_threads) >= 2
            for ith in imported_threads:
                assert ith["provider_id"] == IMPORTED_PROVIDER_SENTINEL
                assert ith["binding_invalid"] is True
                # Cannot accidentally run against same-named gw_b until user re-selects!
                r_imp = client2.post(f"/api/agent3/threads/{ith['id']}/turns", json={"text": "run imported"})
                assert r_imp.status_code == 409
                assert r_imp.json()["detail"]["code"] == "MODEL_BINDING_IMPORTED"
            # Verify exported/imported run snapshots never contain base_url or api_key.
            rows = app2.state.agent.a3store._connect().execute("SELECT llm_snapshot_json FROM a3_runs").fetchall()
            for row in rows:
                if row["llm_snapshot_json"]:
                    parsed = json.loads(row["llm_snapshot_json"])
                    assert "base_url" not in parsed
                    assert "api_key" not in parsed
                    assert "provider_id" not in parsed
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()


def test_review_regressions_compaction_rebind_approval_latch_and_reasoning(tmp_path: Path, monkeypatch) -> None:
    """Regression suite covering all 5 P1 findings from code review."""
    import os

    monkeypatch.setattr(bootstrap, "load_env_file", lambda: None)
    monkeypatch.setenv("WEBVSP_DISABLE_AUTO_MEMORY", "1")
    for key in list(os.environ):
        if key.startswith("WEBVSP_AGENT_LLM") or key == "WEBVSP_AGENT_FIXED_PROVIDER":
            monkeypatch.delenv(key, raising=False)

    gw_a, seen_a = _start_sse_gateway("GW_A", prompt_tokens=24000)
    gw_b, seen_b = _start_sse_gateway("GW_B", prompt_tokens=1500)
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"

    try:
        # --- P1-4: Empty-DB thread latches on first turn and never drifts when default changes ---
        root_latch = tmp_path / "latch"
        with TestClient(create_app(Settings(root_latch))) as client:
            pid = client.post("/api/projects", json={"name": "Latch Project"}).json()["id"]
            t_unbound = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Early"}).json()
            assert t_unbound["provider_id"] is None and t_unbound["model_id"] is None

            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "GW A",
                    "base_url": url_a,
                    "default_model": "model-a",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "model-a", "context_window": 131072}],
                },
            ).status_code == 200
            assert client.put(
                "/api/agent3/providers/gw_b",
                json={
                    "name": "GW B",
                    "base_url": url_b,
                    "default_model": "model-b",
                    "enabled": True,
                    "activate": False,
                    "models": [{"id": "model-b", "context_window": 131072}],
                },
            ).status_code == 200

            assert client.post(f"/api/agent3/threads/{t_unbound['id']}/turns", json={"text": "turn 1"}).status_code == 202
            assert _wait_thread_idle(client, t_unbound["id"])["thread"]["status"] == "idle"
            # Thread must now be persisted to gw_a / model-a.
            th_after = client.get(f"/api/agent3/threads/{t_unbound['id']}").json()["thread"]
            assert th_after["provider_id"] == "gw_a" and th_after["model_id"] == "model-a"

            # Change global default to gw_b / model-b -> existing thread MUST still call GW_A even after restart!
            assert client.post("/api/agent3/provider/select", json={"provider_id": "gw_b", "model_id": "model-b"}).status_code == 200

        with TestClient(create_app(Settings(root_latch))) as client_reopened:
            seen_a.clear()
            seen_b.clear()
            assert client_reopened.post(f"/api/agent3/threads/{t_unbound['id']}/turns", json={"text": "turn 2"}).status_code == 202
            assert _wait_thread_idle(client_reopened, t_unbound["id"])["thread"]["status"] == "idle"
            assert len(seen_a) >= 1 and len(seen_b) == 0

        # --- P1-2: Deleting a gateway permanently detaches bound threads even if same ID is recreated ---
        root_rebind = tmp_path / "rebind"
        with TestClient(create_app(Settings(root_rebind))) as client:
            pid = client.post("/api/projects", json={"name": "Rebind Project"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_reuse",
                json={"name": "Old A", "base_url": url_a, "default_model": "qwen3", "enabled": True, "activate": True, "models": [{"id": "qwen3"}]},
            ).status_code == 200
            th = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Bound"}).json()
            assert client.delete("/api/agent3/providers/gw_reuse").status_code == 200
            # Recreate gateway with the EXACT SAME ID pointing to completely different url_b!
            assert client.put(
                "/api/agent3/providers/gw_reuse",
                json={"name": "New B", "base_url": url_b, "default_model": "qwen3", "enabled": True, "activate": False, "models": [{"id": "qwen3"}]},
            ).status_code == 200
            th_state = client.get(f"/api/agent3/threads/{th['id']}").json()["thread"]
            assert th_state["binding_invalid"] is True
            r_turn = client.post(f"/api/agent3/threads/{th['id']}/turns", json={"text": "must not route to B"})
            assert r_turn.status_code == 409
            assert r_turn.json()["detail"]["code"] == "MODEL_BINDING_UNAVAILABLE"

        # --- P1-3: Deleting only the bound model blocks waiting approval BEFORE claiming ---
        root_ap = tmp_path / "approval_del_model"
        app_ap = create_app(Settings(root_ap))
        with TestClient(app_ap) as client:
            store = app_ap.state.agent.a3store
            pid = client.post("/api/projects", json={"name": "Approval Del"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_1",
                json={
                    "name": "GW",
                    "base_url": url_a,
                    "default_model": "model-a",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "model-a"}, {"id": "model-b"}],
                },
            ).status_code == 200
            tid = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Pending"}).json()["id"]
            snap = build_run_llm_snapshot(app_ap.state.agent.llm.config)
            run, _, _ = store.enqueue_run(tid, message={"text": "edit"}, llm_snapshot=snap)
            assert store.claim_queued_run(tid, run.id)
            ap = Approval(thread_id=tid, run_id=run.id, call=ToolCall(name="fs_write", arguments={"path": "/work/a.txt"}))
            assert store.publish_approval(ap)

            # Remove model-a while keeping model-b on the same gateway.
            assert client.put(
                "/api/agent3/providers/gw_1",
                json={"name": "GW", "base_url": url_a, "default_model": "model-b", "enabled": True, "activate": False, "models": [{"id": "model-b"}]},
            ).status_code == 200
            seen_a.clear()
            dec = client.post(f"/api/agent3/approvals/{ap.id}", json={"approved": True})
            assert dec.status_code == 409
            assert dec.json()["detail"]["code"] == "MODEL_BINDING_UNAVAILABLE"
            assert store.get_approval(ap.id).status == "pending"
            assert len(seen_a) == 0

        # --- P1-5: Switching from reasoning model to plain model atomically resets reasoning_effort ---
        root_reason = tmp_path / "reasoning_clamp"
        with TestClient(create_app(Settings(root_reason))) as client:
            pid = client.post("/api/projects", json={"name": "Reason Clamp"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_r",
                json={
                    "name": "GW R",
                    "base_url": url_b,
                    "default_model": "qwen3.8",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "qwen3.8"}, {"id": "plain-chat"}],
                },
            ).status_code == 200
            tid = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Clamp"}).json()["id"]
            r1 = client.patch(f"/api/agent3/threads/{tid}", json={"reasoning_effort": "low"}).json()
            assert r1["reasoning_effort"] == "low"
            r2 = client.patch(f"/api/agent3/threads/{tid}", json={"provider_id": "gw_r", "model_id": "plain-chat"}).json()
            assert r2["reasoning_effort"] == "default"
            assert r2["supported_reasoning_efforts"] == []
            seen_b.clear()
            assert client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "hello plain"}).status_code == 202
            assert _wait_thread_idle(client, tid)["thread"]["status"] == "idle"
            assert len(seen_b) >= 1
            for req in seen_b:
                assert "reasoning_effort" not in req["body"]
                assert "enable_thinking" not in req["body"]
                assert "thinking" not in req["body"]

        # --- P1-1: Compaction compacts ONLY prior history and preserves active user message 100% verbatim ---
        root_ctx = tmp_path / "compaction_verbatim"
        app_ctx = create_app(Settings(root_ctx))
        head = "STARTMARK-6F6D"
        tail = "ENDMARK-8C9E"
        long_active = f"{head} " + ("aircraft wing constraint detail. " * 90) + f" {tail}"
        with TestClient(app_ctx) as client:
            store = app_ctx.state.agent.a3store
            pid = client.post("/api/projects", json={"name": "Compaction Verbatim"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_c",
                json={
                    "name": "GW C",
                    "base_url": url_a,
                    "default_model": "big-128k",
                    "enabled": True,
                    "activate": True,
                    "models": [
                        {"id": "big-128k", "context_window": 131072},
                        {"id": "small-16k", "context_window": 16384},
                    ],
                },
            ).status_code == 200
            tid = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Ctx"}).json()["id"]
            # Seed substantial prior history (~45K chars -> ~13K tokens, exceeding 16K budget's 75% threshold).
            store.append_message(tid, "user", "Prior analysis turn " + ("wing geometry table " * 1200))
            store.append_message(
                tid,
                "assistant",
                "Prior summary output " + ("polar table entry " * 1200),
                metadata={"model": "big-128k", "usage": {"input_tokens": 24000, "output_tokens": 500}},
            )
            # Switch to 16K model -> /usage resets stale cross-model last_prompt_tokens to 0.
            assert client.patch(f"/api/agent3/threads/{tid}", json={"provider_id": "gw_c", "model_id": "small-16k"}).status_code == 200
            u = client.get("/api/agent3/usage", params={"project_id": pid, "thread_id": tid}).json()
            assert u["last_prompt_tokens"] == 0 and u["context_budget"] == 16384

            seen_a.clear()
            assert client.post(f"/api/agent3/threads/{tid}/turns", json={"text": long_active}).status_code == 202
            res = _wait_thread_idle(client, tid)
            assert res["thread"]["status"] == "idle"
            assert any(e["type"] == "checkpoint" for e in res["events"])
            # The streaming chat request to small-16k MUST receive the FULL verbatim active user message (head AND tail)!
            stream_reqs = [r for r in seen_a if r["body"].get("stream") is True]
            assert len(stream_reqs) >= 1
            sent_payload = json.dumps(stream_reqs[-1]["body"]["messages"], ensure_ascii=False)
            assert head in sent_payload and tail in sent_payload and long_active in sent_payload

        # Reopen DB -> summary + verbatim active user + assistant all intact.
        reopened_ctx = create_app(Settings(root_ctx))
        with TestClient(reopened_ctx):
            rows_after = reopened_ctx.state.agent.a3store.list_messages_since_summary(tid)
            assert [r["role"] for r in rows_after] == ["summary", "user", "assistant"]
            assert tail in str(rows_after[1]["content"])
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()


def test_fixed_mode_enforces_run_snapshot_and_imported_thread_confirmation(tmp_path: Path, monkeypatch):
    """P1-2: Fixed deployment validates frozen Run snapshots across restarts AND blocks unconfirmed imported threads."""
    _clear_llm_env(monkeypatch)
    gw_a, seen_a = _start_sse_gateway("GW_A")
    gw_b, seen_b = _start_sse_gateway("GW_B")
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        root = tmp_path / "fixed_mode"
        monkeypatch.setenv("WEBVSP_AGENT_FIXED_PROVIDER", "1")
        monkeypatch.setenv("WEBVSP_AGENT_LLM_BASE_URL", url_a)
        monkeypatch.setenv("WEBVSP_AGENT_LLM_MODEL", "alpha")
        monkeypatch.setenv("WEBVSP_AGENT_LLM_API_KEY", "k1")

        # 1) Create waiting-approval run under fixed gateway A / alpha.
        app1 = create_app(Settings(root))
        with TestClient(app1) as client1:
            store1 = app1.state.agent.a3store
            pid = client1.post("/api/projects", json={"name": "Fixed Proj"}).json()["id"]
            th = client1.post("/api/agent3/threads", json={"project_id": pid, "title": "Fixed Approval"}).json()
            assert th["provider_id"] == "fixed_env"
            assert th["model_id"] == "alpha"
            tid = th["id"]
            cfg_a = app1.state.agent.llm.config

            run, _, _ = store1.enqueue_run(
                tid,
                message={"text": "save file"},
                llm_snapshot=build_run_llm_snapshot(cfg_a, reasoning_effort="default"),
            )
            assert store1.claim_queued_run(tid, run.id)
            ap = Approval(
                thread_id=tid,
                run_id=run.id,
                call=ToolCall(id="c_fix_1", name="save_candidate", arguments={"path": "/work/x.vsp3"}),
                project_id=pid,
            )
            assert store1.publish_approval(ap)

            # Also create a cross-environment imported thread: must be blocked even in fixed mode!
            imp = store1.create_thread(pid, "Imported Fixed", provider_id=IMPORTED_PROVIDER_SENTINEL, model_id=None)
            imp_id = imp.id
            blocked = client1.post(f"/api/agent3/threads/{imp_id}/turns", json={"text": "run imported"})
            assert blocked.status_code == 409
            assert blocked.json()["detail"]["code"] == "MODEL_BINDING_IMPORTED"
            # Confirming a different model is rejected; confirming the local fixed model succeeds!
            wrong = client1.patch(f"/api/agent3/threads/{imp_id}", json={"provider_id": "fixed_env", "model_id": "beta"})
            assert wrong.status_code == 409
            confirmed = client1.patch(f"/api/agent3/threads/{imp_id}", json={"provider_id": "fixed_env", "model_id": "alpha"})
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["binding_invalid"] is False
            assert confirmed.json()["provider_id"] == "fixed_env"
            assert confirmed.json()["model_id"] == "alpha"
            assert client1.post(f"/api/agent3/threads/{imp_id}/turns", json={"text": "now confirmed"}).status_code == 202
            assert _wait_thread_idle(client1, imp_id)["thread"]["status"] == "idle"
            assert len(seen_a) >= 1 and seen_a[-1]["body"]["model"] == "alpha"

        # 2) Restart service with changed fixed config (gateway B / beta): approval resume MUST fail BEFORE claiming!
        monkeypatch.setenv("WEBVSP_AGENT_LLM_BASE_URL", url_b)
        monkeypatch.setenv("WEBVSP_AGENT_LLM_MODEL", "beta")
        seen_a.clear()
        seen_b.clear()
        app2 = create_app(Settings(root))
        with TestClient(app2) as client2:
            store2 = app2.state.agent.a3store
            res = client2.post(f"/api/agent3/approvals/{ap.id}", json={"approved": False, "reason": "no"})
            assert res.status_code == 409, res.text
            assert res.json()["detail"]["code"] == "MODEL_BINDING_CHANGED"
            # Approval stayed pending and gateway B received ZERO requests.
            assert store2.get_approval(ap.id).status == "pending"
            assert len(seen_b) == 0
            assert len(seen_a) == 0

        # 3) Restart with SAME endpoint A but different fixed model (beta): STILL blocked!
        monkeypatch.setenv("WEBVSP_AGENT_LLM_BASE_URL", url_a)
        monkeypatch.setenv("WEBVSP_AGENT_LLM_MODEL", "beta")
        app3 = create_app(Settings(root))
        with TestClient(app3) as client3:
            res3 = client3.post(f"/api/agent3/approvals/{ap.id}", json={"approved": False})
            assert res3.status_code == 409, res3.text
            assert res3.json()["detail"]["code"] == "MODEL_BINDING_CHANGED"
            assert app3.state.agent.a3store.get_approval(ap.id).status == "pending"
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()


def test_env_gateway_persists_real_identity_and_isolates_threads_across_new_default(tmp_path: Path, monkeypatch):
    """P1-3: Non-fixed env-configured gateway gets a persistent DB identity so existing threads stay bound."""
    _clear_llm_env(monkeypatch)
    gw_a, seen_a = _start_sse_gateway("ENV_A")
    gw_b, seen_b = _start_sse_gateway("DB_B")
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        root = tmp_path / "env_gateway"
        monkeypatch.setenv("WEBVSP_AGENT_LLM_BASE_URL", url_a)
        monkeypatch.setenv("WEBVSP_AGENT_LLM_MODEL", "alpha")
        monkeypatch.setenv("WEBVSP_AGENT_LLM_API_KEY", "env-key")

        app = create_app(Settings(root))
        with TestClient(app) as client:
            # 1) Env gateway appears as a real provider and supports explicit selection & thread binding.
            providers = client.get("/api/agent3/providers").json()
            assert len(providers) == 1
            assert providers[0]["id"] == "env_gateway"
            assert providers[0]["active"] is True

            pid = client.post("/api/projects", json={"name": "Env Proj"}).json()["id"]
            th = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Env Thread"}).json()
            assert th["provider_id"] == "env_gateway"
            assert th["model_id"] == "alpha"
            tid = th["id"]

            # Explicit PATCH back to env_gateway succeeds (previously returned 422!).
            patched = client.patch(f"/api/agent3/threads/{tid}", json={"provider_id": "env_gateway", "model_id": "alpha"})
            assert patched.status_code == 200, patched.text

            # First turn hits gateway A.
            assert client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "turn 1"}).status_code == 202
            assert _wait_thread_idle(client, tid)["thread"]["status"] == "idle"
            assert len(seen_a) >= 1 and len(seen_b) == 0

            # 2) Add gateway B and make B the global default.
            assert client.put(
                "/api/agent3/providers/gw_b",
                json={
                    "name": "GW B",
                    "base_url": url_b,
                    "default_model": "beta",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "beta", "context_window": 32768}],
                },
            ).status_code == 200

            # 3) Existing thread MUST stay bound to env_gateway (A) and NEVER drift to B!
            seen_a.clear()
            seen_b.clear()
            assert client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "turn 2"}).status_code == 202
            assert _wait_thread_idle(client, tid)["thread"]["status"] == "idle"
            assert len(seen_a) >= 1 and seen_a[-1]["body"]["model"] == "alpha"
            assert len(seen_b) == 0

            # New thread inherits new global default (gw_b / beta).
            th2 = client.post("/api/agent3/threads", json={"project_id": pid, "title": "New Thread"}).json()
            assert th2["provider_id"] == "gw_b" and th2["model_id"] == "beta"
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()


def test_turn_enqueue_transaction_atomicity_idempotency_and_concurrent_switch(tmp_path: Path, monkeypatch):
    """P1-4: Verify transactional ordering for idempotency, invalid attachments, and concurrent model switch."""
    _clear_llm_env(monkeypatch)
    gw_a, seen_a = _start_sse_gateway("TX_A")
    gw_b, seen_b = _start_sse_gateway("TX_B")
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        root = tmp_path / "tx_atomicity"
        app = create_app(Settings(root))
        with TestClient(app) as client:
            store = app.state.agent.a3store
            pid = client.post("/api/projects", json={"name": "TX Proj"}).json()["id"]

            # 1) Create unbound thread on blank DB, then configure gw_a & gw_b.
            unbound = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Unbound"}).json()
            assert unbound["provider_id"] is None and unbound["model_id"] is None
            tid_unbound = unbound["id"]

            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "GW A",
                    "base_url": url_a,
                    "default_model": "model-a",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "model-a", "context_window": 131072}],
                },
            ).status_code == 200
            assert client.put(
                "/api/agent3/providers/gw_b",
                json={
                    "name": "GW B",
                    "base_url": url_b,
                    "default_model": "model-b",
                    "enabled": True,
                    "activate": False,
                    "models": [{"id": "model-b", "context_window": 32768}],
                },
            ).status_code == 200

            # 2) Sub-bug #2: Invalid attachment on first turn returns 404 AND leaves thread UNBOUND!
            bad_att = client.post(
                f"/api/agent3/threads/{tid_unbound}/turns",
                json={"text": "with missing att", "attachment_ids": ["nonexistent_att_id"]},
            )
            assert bad_att.status_code == 404, bad_att.text
            th_after_bad = store.get_thread(tid_unbound)
            assert th_after_bad is not None
            assert th_after_bad.provider_id is None and th_after_bad.model_id is None

            # 3) Sub-bug #1: Concurrent PATCH switching A -> B between pre-read and enqueue_run's BEGIN IMMEDIATE:
            #    Run snapshot & actual wire request MUST use B (matching DB thread binding), NEVER stale A!
            tid_race = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Race"}).json()["id"]
            assert store.get_thread(tid_race).provider_id == "gw_a"

            orig_enqueue = store.enqueue_run
            switched_once = {"done": False}

            def _interleaving_enqueue(*args, **kwargs):
                if not switched_once["done"] and args and args[0] == tid_race:
                    switched_once["done"] = True
                    # Simulate concurrent PATCH /threads/{id} committing right before BEGIN IMMEDIATE.
                    patch_res = client.patch(
                        f"/api/agent3/threads/{tid_race}",
                        json={"provider_id": "gw_b", "model_id": "model-b"},
                    )
                    assert patch_res.status_code == 200, patch_res.text
                return orig_enqueue(*args, **kwargs)

            monkeypatch.setattr(store, "enqueue_run", _interleaving_enqueue)
            seen_a.clear()
            seen_b.clear()
            r_race = client.post(f"/api/agent3/threads/{tid_race}/turns", json={"text": "race turn"})
            assert r_race.status_code == 202, r_race.text
            run_id_race = r_race.json()["run"]["id"]
            assert _wait_thread_idle(client, tid_race)["thread"]["status"] == "idle"
            saved_run = store.get_run(run_id_race)
            assert saved_run is not None and saved_run.llm_snapshot is not None
            assert saved_run.llm_snapshot["provider_id"] == "gw_b"
            assert saved_run.llm_snapshot["model"] == "model-b"
            assert len(seen_b) >= 1 and seen_b[-1]["body"]["model"] == "model-b"
            assert len(seen_a) == 0
            monkeypatch.setattr(store, "enqueue_run", orig_enqueue)

            # 4) Sub-bug #3: Idempotent client_message_id retry AFTER bound gateway is deleted
            #    returns original 202 receipt instead of 409 MODEL_BINDING_UNAVAILABLE!
            tid_idem = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Idem"}).json()["id"]
            assert client.patch(
                f"/api/agent3/threads/{tid_idem}",
                json={"provider_id": "gw_b", "model_id": "model-b"},
            ).status_code == 200
            cid_1 = "11111111-1111-4111-8111-111111111111"
            cid_2 = "22222222-2222-4222-8222-222222222222"
            first = client.post(
                f"/api/agent3/threads/{tid_idem}/turns",
                json={"text": "idempotent msg", "client_message_id": cid_1},
            )
            assert first.status_code == 202, first.text
            first_run_id = first.json()["run"]["id"]
            first_msg_seq = first.json()["message"]["seq"]
            assert _wait_thread_idle(client, tid_idem)["thread"]["status"] == "idle"

            # Delete gw_b (not active default, so deletion succeeds and detaches tid_idem to __deleted__).
            assert client.delete("/api/agent3/providers/gw_b").status_code == 200
            retry = client.post(
                f"/api/agent3/threads/{tid_idem}/turns",
                json={"text": "idempotent msg", "client_message_id": cid_1},
            )
            assert retry.status_code == 202, retry.text
            assert retry.json()["run"]["id"] == first_run_id
            assert retry.json()["message"]["seq"] == first_msg_seq
            # A brand-new message on the same detached thread still fails with 409.
            fresh = client.post(
                f"/api/agent3/threads/{tid_idem}/turns",
                json={"text": "new msg after delete", "client_message_id": cid_2},
            )
            assert fresh.status_code == 409
            assert fresh.json()["detail"]["code"] == "MODEL_BINDING_UNAVAILABLE"
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()


def test_same_model_name_across_gateways_resets_prompt_tokens_and_avoids_spurious_compaction(
    tmp_path: Path, monkeypatch
):
    """P1-6: Switching gw_a/qwen3 (128K, 24k prompt tokens) -> gw_b/qwen3 (16K) resets token baseline."""
    _clear_llm_env(monkeypatch)
    gw_a, seen_a = _start_sse_gateway("A_QWEN", prompt_tokens=24_000)
    gw_b, seen_b = _start_sse_gateway("B_QWEN", prompt_tokens=900)
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        root = tmp_path / "same_name_cross_gw"
        app = create_app(Settings(root))
        with TestClient(app) as client:
            pid = client.post("/api/projects", json={"name": "Same Model Pair"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "GW A",
                    "base_url": url_a,
                    "default_model": "qwen3",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "qwen3", "context_window": 131072}],
                },
            ).status_code == 200
            assert client.put(
                "/api/agent3/providers/gw_b",
                json={
                    "name": "GW B",
                    "base_url": url_b,
                    "default_model": "qwen3",
                    "enabled": True,
                    "activate": False,
                    "models": [{"id": "qwen3", "context_window": 16384}],
                },
            ).status_code == 200

            tid = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Pair"}).json()["id"]
            # Turn 1 on gw_a/qwen3 reports 24,000 prompt tokens on a tiny history.
            assert client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "First short turn"}).status_code == 202
            assert _wait_thread_idle(client, tid)["thread"]["status"] == "idle"
            u_a = client.get("/api/agent3/usage", params={"project_id": pid, "thread_id": tid}).json()
            assert u_a["last_prompt_tokens"] == 24_000

            # Switch to gw_b/qwen3 (SAME model_id, DIFFERENT gateway, 16K window).
            assert client.patch(
                f"/api/agent3/threads/{tid}",
                json={"provider_id": "gw_b", "model_id": "qwen3"},
            ).status_code == 200
            u_b = client.get("/api/agent3/usage", params={"project_id": pid, "thread_id": tid}).json()
            assert u_b["last_prompt_tokens"] == 0
            assert u_b["context_budget"] == 16384

            # Turn 2 on gw_b/qwen3 MUST NOT spuriously compact the tiny history!
            seen_b.clear()
            assert client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "Second short turn"}).status_code == 202
            res = _wait_thread_idle(client, tid)
            assert res["thread"]["status"] == "idle"
            assert not any(e["type"] == "checkpoint" for e in res["events"])
            assert len(seen_b) >= 1 and len(seen_a) >= 1

        # Reopen DB -> original uncompacted history preserved intact (no summary row).
        reopened = create_app(Settings(root))
        with TestClient(reopened):
            rows = reopened.state.agent.a3store.list_messages_since_summary(tid)
            assert all(r["role"] != "summary" for r in rows)
            assert [r["role"] for r in rows] == ["user", "assistant", "user", "assistant"]
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()


def test_compaction_preserves_user_message_starting_with_continue_unfinished_task(
    tmp_path: Path, monkeypatch
):
    """P2-7: Real user prompt starting with 'Continue the unfinished task.' is NEVER dropped during compaction."""
    _clear_llm_env(monkeypatch)
    gw_a, seen_a = _start_sse_gateway("PREFIX_OK")
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    try:
        root = tmp_path / "prefix_verbatim"
        app = create_app(Settings(root))
        unique_tail = "UNIQUE-CONSTRAINT-CLMAX-2.15"
        tricky_user_prompt = (
            "Continue the unfinished task. "
            + ("Keep fuselage length fixed at 11.4m and verify trim margin. " * 60)
            + f" {unique_tail}"
        )
        with TestClient(app) as client:
            store = app.state.agent.a3store
            pid = client.post("/api/projects", json={"name": "Prefix Verbatim"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_p",
                json={
                    "name": "GW P",
                    "base_url": url_a,
                    "default_model": "small-16k",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "small-16k", "context_window": 16384}],
                },
            ).status_code == 200
            tid = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Prefix"}).json()["id"]
            store.append_message(tid, "user", "Old turn " + ("wing chord sweep " * 1200))
            store.append_message(tid, "assistant", "Old reply " + ("polar summary " * 1200))

            seen_a.clear()
            assert client.post(
                f"/api/agent3/threads/{tid}/turns",
                json={"text": tricky_user_prompt},
            ).status_code == 202
            res = _wait_thread_idle(client, tid)
            assert res["thread"]["status"] == "idle"
            assert any(e["type"] == "checkpoint" for e in res["events"])
            stream_reqs = [r for r in seen_a if r["body"].get("stream") is True]
            assert len(stream_reqs) >= 1
            sent_payload = json.dumps(stream_reqs[-1]["body"]["messages"], ensure_ascii=False)
            assert tricky_user_prompt in sent_payload and unique_tail in sent_payload

        reopened = create_app(Settings(root))
        with TestClient(reopened):
            rows = reopened.state.agent.a3store.list_messages_since_summary(tid)
            assert [r["role"] for r in rows] == ["summary", "user", "assistant"]
            assert rows[1]["content"] == tricky_user_prompt
    finally:
        gw_a.shutdown()
        gw_a.server_close()


def test_unbound_thread_enqueue_resolves_default_from_tx_not_stale_memory(
    tmp_path: Path, monkeypatch
):
    """P1-1: Deleting the last gateway before in-memory LLM refresh must NOT let an unbound thread latch it."""
    _clear_llm_env(monkeypatch)
    gw_a, seen_a = _start_sse_gateway("A_REPLY")
    gw_b, seen_b = _start_sse_gateway("B_REPLY")
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        root = tmp_path / "unbound_tx_race"
        app = create_app(Settings(root))
        with TestClient(app) as client:
            store = app.state.agent.a3store
            pid = client.post("/api/projects", json={"name": "Tx Race"}).json()["id"]
            # 1) Create unbound thread while no provider is configured.
            th = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Unbound"}).json()
            tid = th["id"]
            assert th["provider_id"] is None and th["model_id"] is None

            # 2) Configure and activate gw_a.
            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "GW A",
                    "base_url": url_a,
                    "default_model": "qwen3",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "qwen3", "context_window": 131072}],
                },
            ).status_code == 200
            assert app.state.agent.llm.config.provider_id == "gw_a"

            # 3) Commit DB deletion of gw_a WITHOUT refreshing in-memory state.llm.config yet
            #    (exact race window between store.delete_provider and _refresh_state_llm).
            assert store.delete_provider("gw_a") is True
            assert app.state.agent.llm.config.provider_id == "gw_a"

            # 4) First turn on unbound thread during this window MUST fail 422 and NEVER latch gw_a!
            turn_res = client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "first during delete"})
            assert turn_res.status_code == 422, turn_res.text
            assert turn_res.json()["detail"]["code"] == "NO_MODEL_CONFIGURED"

            detail = client.get(f"/api/agent3/threads/{tid}").json()["thread"]
            assert detail["provider_id"] is None and detail["model_id"] is None
            assert detail["binding_invalid"] is False
            assert len(seen_a) == 0

            # Also verify POST /threads during the same stale-memory gap stays unbound.
            th2 = client.post("/api/agent3/threads", json={"project_id": pid, "title": "During Gap"}).json()
            assert th2["provider_id"] is None and th2["model_id"] is None

            # 5) Recreate same provider id `gw_a` pointing to gw_b, NOT activated as default.
            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "GW B Reused ID",
                    "base_url": url_b,
                    "default_model": "qwen3",
                    "enabled": True,
                    "activate": False,
                    "models": [{"id": "qwen3", "context_window": 16384}],
                },
            ).status_code == 200

        # 6) Reopen DB after restart: thread must STILL be unbound, reject unchosen sends, and never hit gw_b.
        reopened = create_app(Settings(root))
        with TestClient(reopened) as client2:
            after = client2.get(f"/api/agent3/threads/{tid}").json()["thread"]
            assert after["provider_id"] is None and after["model_id"] is None
            blocked = client2.post(f"/api/agent3/threads/{tid}/turns", json={"text": "second after reboot"})
            assert blocked.status_code == 422, blocked.text
            assert blocked.json()["detail"]["code"] == "NO_MODEL_CONFIGURED"
            assert len(seen_b) == 0
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()


def test_legacy_or_imported_assistant_without_identity_resets_token_baseline(
    tmp_path: Path, monkeypatch
):
    """P2-1: Legacy/imported assistant rows lacking provider_id/connection_uid must NOT pollute new gateway token budget or trigger compaction."""
    _clear_llm_env(monkeypatch)
    gw_b, seen_b = _start_sse_gateway("B:qwen3")
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        root = tmp_path / "legacy_import_tokens"
        app = create_app(Settings(root))
        with TestClient(app) as client:
            store = app.state.agent.a3store
            pid = client.post("/api/projects", json={"name": "Legacy Import"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_b",
                json={
                    "name": "GW B",
                    "base_url": url_b,
                    "default_model": "qwen3",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "qwen3", "context_window": 16384}],
                },
            ).status_code == 200

            # Simulate a thread imported from an older version (e.g. 99e1ba77):
            # - thread arrives marked __imported__
            # - assistant message has `model: "qwen3"` + `input_tokens: 24000`, NO provider_id/connection_uid
            # - run snapshot was sanitized/legacy (model + context_window only, no provider_id/connection_uid)
            imp = store.create_thread(pid, "Imported Legacy", provider_id=IMPORTED_PROVIDER_SENTINEL, model_id=None)
            tid = imp.id
            legacy_run, _, _ = store.enqueue_run(
                tid,
                message={"text": "old short turn"},
                llm_snapshot={"model": "qwen3", "context_window": 131072, "reasoning_effort": "default"},
            )
            store.finish_run(legacy_run.id, "done")
            store.set_thread_status(tid, "idle")
            store.append_message(tid, "user", "old short turn", run_id=legacy_run.id)
            store.append_message(
                tid,
                "assistant",
                "old reply",
                run_id=legacy_run.id,
                metadata={"model": "qwen3", "usage": {"input_tokens": 24000, "output_tokens": 12}},
            )

            # User confirms local 16K gateway gw_b / qwen3 (same model name!).
            assert client.patch(
                f"/api/agent3/threads/{tid}",
                json={"provider_id": "gw_b", "model_id": "qwen3"},
            ).status_code == 200

            # /usage MUST reset unverifiable legacy prompt tokens to 0 instead of reusing 24,000!
            u = client.get("/api/agent3/usage", params={"project_id": pid, "thread_id": tid}).json()
            assert u["last_prompt_tokens"] == 0
            assert u["context_budget"] == 16384

            # Sending a short turn MUST NOT trigger spurious compaction!
            seen_b.clear()
            assert client.post(f"/api/agent3/threads/{tid}/turns", json={"text": "second short turn"}).status_code == 202
            res = _wait_thread_idle(client, tid)
            assert res["thread"]["status"] == "idle"
            assert not any(e["type"] == "checkpoint" for e in res["events"])
            assert len(seen_b) == 1
            assert seen_b[0]["body"].get("stream") is True

        # Reopen DB -> original uncompacted history preserved intact (no summary row).
        reopened = create_app(Settings(root))
        with TestClient(reopened):
            rows = reopened.state.agent.a3store.list_messages_since_summary(tid)
            assert [r["role"] for r in rows] == ["user", "assistant", "user", "assistant"]
    finally:
        gw_b.shutdown()
        gw_b.server_close()


def test_create_and_patch_thread_binding_serialize_against_concurrent_provider_delete(
    tmp_path: Path, monkeypatch
):
    """P1-1 (round 3): POST /threads and PATCH /threads/{id} resolve & validate inside BEGIN IMMEDIATE,
    so a concurrent DELETE /providers/{id} can NEVER leave a thread bound to a deleted gateway ID
    that silently routes history to a later recreated non-default gateway reusing that ID."""
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor

    _clear_llm_env(monkeypatch)
    gw_a, seen_a = _start_sse_gateway("A_ORIG")
    gw_b, seen_b = _start_sse_gateway("B_REUSED")
    url_a = f"http://127.0.0.1:{gw_a.server_port}/v1"
    url_b = f"http://127.0.0.1:{gw_b.server_port}/v1"
    try:
        root = tmp_path / "create_patch_delete_tx"
        app = create_app(Settings(root))
        with TestClient(app) as client:
            store = app.state.agent.a3store
            pid = client.post("/api/projects", json={"name": "Tx Bind"}).json()["id"]
            assert client.put(
                "/api/agent3/providers/gw_keep",
                json={
                    "name": "GW Keep",
                    "base_url": url_a,
                    "default_model": "keep-model",
                    "enabled": True,
                    "activate": False,
                    "models": [{"id": "keep-model", "context_window": 131072}],
                },
            ).status_code == 200
            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "GW A",
                    "base_url": url_a,
                    "default_model": "qwen3",
                    "enabled": True,
                    "activate": True,
                    "models": [{"id": "qwen3", "context_window": 131072}],
                },
            ).status_code == 200

            # Seed an existing thread bound to gw_keep with private history that must NEVER leak to gw_b.
            t_existing = client.post("/api/agent3/threads", json={"project_id": pid, "title": "Existing"}).json()
            assert client.patch(
                f"/api/agent3/threads/{t_existing['id']}",
                json={"provider_id": "gw_keep", "model_id": "keep-model"},
            ).status_code == 200
            store.append_message(t_existing["id"], "user", "history for the original gateway")
            store.append_message(t_existing["id"], "assistant", "original reply")

            # Hold a real SQLite BEGIN IMMEDIATE write lock that deletes gw_a + clears a3_provider,
            # launch BOTH POST /threads and PATCH /threads/{t_existing} concurrently so they block
            # on BEGIN IMMEDIATE, then commit the DELETE!
            blocker = sqlite3.connect(str(store.path), timeout=30.0)
            blocker.execute("BEGIN IMMEDIATE")
            blocker.execute("DELETE FROM a3_providers WHERE id = 'gw_a'")
            blocker.execute("DELETE FROM a3_provider WHERE id = 1")

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_create = pool.submit(
                    lambda: client.post("/api/agent3/threads", json={"project_id": pid, "title": "During Delete"})
                )
                fut_patch = pool.submit(
                    lambda: client.patch(
                        f"/api/agent3/threads/{t_existing['id']}",
                        json={"provider_id": "gw_a", "model_id": "qwen3"},
                    )
                )
                time.sleep(0.15)
                blocker.commit()
                blocker.close()
                res_create = fut_create.result(timeout=10)
                res_patch = fut_patch.result(timeout=10)

            # 1) POST /threads saw deleted default inside BEGIN IMMEDIATE -> created UNBOUND, never latched gw_a.
            assert res_create.status_code == 200, res_create.text
            created_thread = res_create.json()
            assert created_thread["provider_id"] is None and created_thread["model_id"] is None

            # 2) PATCH /threads/{id} saw deleted gw_a inside BEGIN IMMEDIATE -> rejected 422, kept gw_keep!
            assert res_patch.status_code == 422, res_patch.text
            assert res_patch.json()["detail"]["code"] == "MODEL_BINDING_UNAVAILABLE"
            after_patch = client.get(f"/api/agent3/threads/{t_existing['id']}").json()["thread"]
            assert after_patch["provider_id"] == "gw_keep"
            assert after_patch["model_id"] == "keep-model"

            # 3) Recreate gw_a pointing to a DIFFERENT endpoint gw_b with activate=False (NOT default).
            assert client.put(
                "/api/agent3/providers/gw_a",
                json={
                    "name": "GW B Reused",
                    "base_url": url_b,
                    "default_model": "qwen3",
                    "enabled": True,
                    "activate": False,
                    "models": [{"id": "qwen3", "context_window": 16384}],
                },
            ).status_code == 200

        # 4) Reopen DB after restart: neither thread routes to recreated gw_b!
        reopened = create_app(Settings(root))
        with TestClient(reopened) as client2:
            r_new = client2.post(
                f"/api/agent3/threads/{created_thread['id']}/turns",
                json={"text": "after restart on created"},
            )
            assert r_new.status_code == 422
            assert len(seen_b) == 0

            r_exist = client2.post(
                f"/api/agent3/threads/{t_existing['id']}/turns",
                json={"text": "after restart on existing"},
            )
            assert r_exist.status_code == 202
            assert _wait_thread_idle(client2, t_existing["id"])["thread"]["status"] == "idle"
            assert len(seen_b) == 0
            assert len(seen_a) >= 1
    finally:
        gw_a.shutdown()
        gw_a.server_close()
        gw_b.shutdown()
        gw_b.server_close()
