"""Tests for private intranet LLM provider configuration, two-step streaming probe, and single-container static hosting."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from fastapi.testclient import TestClient

from app import bootstrap
from app.api.main import create_app
from app.api.static_frontend import sandbox_csp
from app.config import Settings


def _start_mock_gateway(stream_mode: str = "tool_call"):
    """Local OpenAI-compatible mock gateway supporting /models, chat, and configurable SSE modes."""
    seen: list[dict] = []
    mode_ref = {"mode": stream_mode}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            seen.append({"method": "GET", "path": self.path, "headers": dict(self.headers)})
            if self.path.endswith("/models"):
                body = json.dumps({
                    "data": [
                        {"id": "deepseek-v4", "max_model_len": 65536},
                        {"id": "qwen3.8", "context_length": 32768},
                        {"id": "llama-3.3-70b"},
                    ]
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            req_body = json.loads(raw)
            seen.append({
                "method": "POST",
                "path": self.path,
                "headers": dict(self.headers),
                "body": req_body,
            })
            if mode_ref["mode"] == "auth_401":
                body = json.dumps({"error": {"message": "invalid api key"}}).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if req_body.get("stream"):
                cur_mode = mode_ref["mode"]
                if cur_mode == "non_sse_json":
                    # Simulates broken gateway returning plain JSON instead of SSE for stream=true.
                    body = json.dumps({"choices": [{"message": {"content": "wrong"}}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                model_name = req_body.get("model") or "deepseek-v4"
                chunks: list[dict] = []
                if cur_mode == "tool_call":
                    chunks.append({
                        "id": "chatcmpl-probe",
                        "object": "chat.completion.chunk",
                        "model": model_name,
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_probe_1",
                                    "type": "function",
                                    "function": {"name": "ping", "arguments": '{"message": "ok"}'},
                                }],
                            },
                            "finish_reason": None,
                        }],
                    })
                    chunks.append({
                        "id": "chatcmpl-probe",
                        "object": "chat.completion.chunk",
                        "model": model_name,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    })
                elif cur_mode == "text_only":
                    chunks.append({
                        "id": "chatcmpl-probe",
                        "object": "chat.completion.chunk",
                        "model": model_name,
                        "choices": [{
                            "index": 0,
                            "delta": {"role": "assistant", "content": "pong text only"},
                            "finish_reason": "stop",
                        }],
                    })
                elif cur_mode in {"bad_tool_json", "empty_tool_args", "wrong_tool_key", "non_string_message", "incomplete_sse"}:
                    args_str = {
                        "bad_tool_json": "{bad-json",
                        "empty_tool_args": "{}",
                        "wrong_tool_key": '{"echo": "ok"}',
                        "non_string_message": '{"message": 42}',
                        "incomplete_sse": '{"message": "ok"}',
                    }[cur_mode]
                    chunks.append({
                        "id": "chatcmpl-probe",
                        "object": "chat.completion.chunk",
                        "model": model_name,
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_bad_1",
                                    "type": "function",
                                    "function": {"name": "ping", "arguments": args_str},
                                }],
                            },
                            "finish_reason": None if cur_mode == "incomplete_sse" else "tool_calls",
                        }],
                    })
                sse_lines = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                raw_sse = sse_lines.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(raw_sse)))
                self.end_headers()
                self.wfile.write(raw_sse)
                return

            payload = {
                "id": "chatcmpl-private",
                "model": req_body.get("model") or "deepseek-v4",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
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
    return server, seen, mode_ref


def _clear_llm_env(monkeypatch):
    monkeypatch.setattr(bootstrap, "load_env_file", lambda: None)
    for key in (
        "WEBVSP_AGENT_FIXED_PROVIDER",
        "WEBVSP_AGENT_LLM_BASE_URL",
        "WEBVSP_AGENT_LLM_API_KEY",
        "WEBVSP_AGENT_LLM_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_blank_intranet_init_and_provider_crud_probe_and_reload(tmp_path: Path, monkeypatch):
    _clear_llm_env(monkeypatch)
    server, seen, mode_ref = _start_mock_gateway("tool_call")
    base_url = f"http://127.0.0.1:{server.server_port}/v1"
    server2, _, _ = _start_mock_gateway("tool_call")
    base_url_2 = f"http://127.0.0.1:{server2.server_port}/v1"
    try:
        app = create_app(Settings(tmp_path))
        with TestClient(app) as client:
            # 1) Fresh empty DB starts completely unconfigured: zero synthetic public DeepSeek providers.
            listed = client.get("/api/agent3/providers")
            assert listed.status_code == 200
            assert listed.json() == []
            cfg0 = client.get("/api/agent3/provider").json()
            assert cfg0["configured"] is False
            assert cfg0["base_url"] == ""

            # 2) Create custom intranet gateway WITHOUT activating (save decoupled from default selection).
            saved = client.put(
                "/api/agent3/providers/corp_llm",
                json={
                    "name": "内网推理集群",
                    "kind": "openai_compat",
                    "base_url": base_url,
                    "api_key": "",
                    "default_model": "deepseek-v4",
                    "enabled": True,
                    "activate": False,
                    "verify_tls": False,
                    "timeout_s": 120,
                    "thinking_protocol": "auto",
                    "extra_headers": {"X-Tenant": "aero-dept"},
                    "models": [
                        {
                            "id": "deepseek-v4",
                            "label": "DS-V4 自定义",
                            "context_window": 131072,
                            "max_output_tokens": 8192,
                            "context_window_manual": True,
                            "enabled": True,
                        },
                        {
                            "id": "embed-model",
                            "label": "embed-model",
                            "capabilities": ["embedding"],
                            "enabled": False,
                        },
                    ],
                },
            )
            assert saved.status_code == 200, saved.text
            body = saved.json()
            assert body["id"] == "corp_llm"
            assert body["active"] is False
            assert body["connection_uid"]
            uid_v1 = body["connection_uid"]
            assert body["key_present"] is False
            assert body["verify_tls"] is False
            assert body["timeout_s"] == 120.0
            assert body["thinking_protocol"] == "auto"
            assert body["extra_headers"] == {"X-Tenant": "aero-dept"}
            # Global default is still unconfigured until explicitly selected.
            assert client.get("/api/agent3/provider").json()["configured"] is False

            # 3) Fetch models reads max_model_len/context_length AND preserves user-edited deepseek-v4 fields.
            fetched = client.post("/api/agent3/provider/fetch-models", json={"provider_id": "corp_llm"})
            assert fetched.status_code == 200, fetched.text
            by_id = {m["id"]: m for m in fetched.json()["models"]}
            assert by_id["deepseek-v4"]["label"] == "DS-V4 自定义"
            assert by_id["deepseek-v4"]["context_window"] == 131072
            assert by_id["deepseek-v4"]["max_output_tokens"] == 8192
            assert by_id["qwen3.8"]["context_window"] == 32768
            assert by_id["llama-3.3-70b"]["supported_reasoning_efforts"] == []
            assert "embed-model" in by_id
            assert by_id["embed-model"]["capabilities"] == ["embedding"]

            # 4) Select global default explicitly via POST /api/agent3/provider/select.
            selected = client.post(
                "/api/agent3/provider/select",
                json={"provider_id": "corp_llm", "model_id": "deepseek-v4"},
            )
            assert selected.status_code == 200, selected.text
            assert selected.json()["provider"]["active"] is True
            assert selected.json()["config"]["context_window"] == 131072

            # 5) Two-step 5-outcome streaming probe + non-conflicting reasoning parameters.
            seen.clear()
            tested = client.post(
                "/api/agent3/provider/test",
                json={"provider_id": "corp_llm", "model": "deepseek-v4", "reasoning_effort": "off"},
            )
            assert tested.status_code == 200, tested.text
            t_json = tested.json()
            assert t_json["ok"] is True
            assert t_json["status"] == "passed"
            assert t_json["chat_ok"] is True
            assert t_json["tools_ok"] is True

            post_reqs = [item for item in seen if item["method"] == "POST"]
            assert len(post_reqs) == 2
            lower_headers = {k.lower(): v for k, v in post_reqs[0]["headers"].items()}
            assert "authorization" not in lower_headers
            assert "x-opencode-session" not in lower_headers
            assert lower_headers.get("x-tenant") == "aero-dept"
            assert post_reqs[0]["body"].get("thinking") == {"type": "disabled"}
            assert "reasoning_effort" not in post_reqs[0]["body"]
            assert post_reqs[1]["body"].get("stream") is True
            assert post_reqs[1]["body"].get("tools")

            # Qwen with reasoning_effort=medium must NOT send enable_thinking: False.
            seen.clear()
            tested_qwen = client.post(
                "/api/agent3/provider/test",
                json={"provider_id": "corp_llm", "model": "qwen3.8", "reasoning_effort": "medium"},
            )
            assert tested_qwen.status_code == 200
            q_posts = [item for item in seen if item["method"] == "POST"]
            assert q_posts[0]["body"].get("enable_thinking") is True
            assert q_posts[0]["body"].get("reasoning_effort") == "medium"

            # Plain OpenAI model with default effort must NOT inject any vendor thinking fields.
            seen.clear()
            tested_llama = client.post(
                "/api/agent3/provider/test",
                json={"provider_id": "corp_llm", "model": "llama-3.3-70b", "reasoning_effort": "default"},
            )
            assert tested_llama.status_code == 200
            l_posts = [item for item in seen if item["method"] == "POST"]
            assert "thinking" not in l_posts[0]["body"]
            assert "enable_thinking" not in l_posts[0]["body"]
            assert "reasoning_effort" not in l_posts[0]["body"]

            # Test remaining 4 outcomes: tools_unverified, stream_error, tool_call_error, chat_error.
            mode_ref["mode"] = "text_only"
            r_unv = client.post("/api/agent3/provider/test", json={"provider_id": "corp_llm", "model": "deepseek-v4"})
            assert r_unv.status_code == 200
            assert r_unv.json()["status"] == "tools_unverified"
            assert r_unv.json()["tools_ok"] is False

            mode_ref["mode"] = "non_sse_json"
            r_se = client.post("/api/agent3/provider/test", json={"provider_id": "corp_llm", "model": "deepseek-v4"})
            assert r_se.status_code == 200
            assert r_se.json()["ok"] is False
            assert r_se.json()["status"] == "stream_error"

            for bad_mode in ("bad_tool_json", "empty_tool_args", "wrong_tool_key", "non_string_message"):
                mode_ref["mode"] = bad_mode
                r_tce = client.post("/api/agent3/provider/test", json={"provider_id": "corp_llm", "model": "deepseek-v4"})
                assert r_tce.status_code == 200, bad_mode
                assert r_tce.json()["ok"] is False, bad_mode
                assert r_tce.json()["status"] == "tool_call_error", (bad_mode, r_tce.json())

            mode_ref["mode"] = "incomplete_sse"
            r_inc = client.post("/api/agent3/provider/test", json={"provider_id": "corp_llm", "model": "deepseek-v4"})
            assert r_inc.status_code == 200
            assert r_inc.json()["ok"] is False
            assert r_inc.json()["status"] == "stream_error"
            assert r_inc.json()["error_code"] == "INCOMPLETE_STREAM"

            mode_ref["mode"] = "auth_401"
            r_401 = client.post("/api/agent3/provider/test", json={"provider_id": "corp_llm", "model": "deepseek-v4"})
            assert r_401.status_code == 502
            assert r_401.json()["detail"]["status"] == "chat_error"
            mode_ref["mode"] = "tool_call"

            # 6) Rotate API key on same URL -> connection_uid stays identical.
            rot = client.put(
                "/api/agent3/providers/corp_llm",
                json={
                    "base_url": base_url,
                    "api_key": "sk-internal-12345678",
                    "default_model": "deepseek-v4",
                    "enabled": True,
                    "activate": False,
                },
            )
            assert rot.status_code == 200
            assert rot.json()["connection_uid"] == uid_v1
            assert rot.json()["key_present"] is True

            # 7) Update active gateway's base_url with activate=False -> connection_uid rotates AND startup reads NEW URL (P0 #3).
            moved = client.put(
                "/api/agent3/providers/corp_llm",
                json={
                    "base_url": base_url_2,
                    "default_model": "deepseek-v4",
                    "enabled": True,
                    "activate": False,
                },
            )
            assert moved.status_code == 200
            assert moved.json()["connection_uid"] != uid_v1

        # 8) Re-open fresh AppState on the same DB -> startup config matches live a3_providers (base_url_2)!
        reloaded = create_app(Settings(tmp_path))
        with TestClient(reloaded) as client2:
            cfg = client2.get("/api/agent3/provider").json()
            assert cfg["base_url"] == base_url_2
            assert cfg["model"] == "deepseek-v4"
            assert cfg["configured"] is True
            assert cfg["verify_tls"] is False
            assert cfg["timeout_s"] == 120.0
            assert cfg["extra_headers"] == {"X-Tenant": "aero-dept"}

            # Add second gateway without activating, verify cannot delete active gateway while >1 exist.
            gw2 = client2.put(
                "/api/agent3/providers/corp_backup",
                json={"name": "备用集群", "base_url": base_url, "default_model": "qwen3.8", "enabled": True, "activate": False},
            )
            assert gw2.status_code == 200
            assert gw2.json()["active"] is False
            assert client2.delete("/api/agent3/providers/corp_llm").status_code == 409

            # Switch default to corp_backup, then delete corp_llm cleanly.
            sw = client2.post("/api/agent3/provider/select", json={"provider_id": "corp_backup", "model_id": "qwen3.8"})
            assert sw.status_code == 200
            deleted = client2.delete("/api/agent3/providers/corp_llm")
            assert deleted.status_code == 200
            assert deleted.json() == {"deleted": "corp_llm"}

            # Deleting the sole remaining gateway clears active default back to unconfigured.
            deleted_last = client2.delete("/api/agent3/providers/corp_backup")
            assert deleted_last.status_code == 200
            assert client2.get("/api/agent3/providers").json() == []
            assert client2.get("/api/agent3/provider").json()["configured"] is False
    finally:
        server.shutdown()
        server.server_close()
        server2.shutdown()
        server2.server_close()


def test_deleting_last_model_clears_active_default_across_restart(tmp_path: Path, monkeypatch):
    _clear_llm_env(monkeypatch)
    base_url = "http://127.0.0.1:8000/v1"
    app = create_app(Settings(tmp_path))
    with TestClient(app) as client:
        saved = client.put(
            "/api/agent3/providers/corp_llm",
            json={
                "name": "测试网关",
                "base_url": base_url,
                "api_key": "sk-test",
                "default_model": "deepseek-v4",
                "enabled": True,
                "activate": True,
                "models": [
                    {
                        "id": "deepseek-v4",
                        "label": "DeepSeek V4",
                        "context_window": 131072,
                        "enabled": True,
                    }
                ],
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["active"] is True
        assert client.get("/api/agent3/provider").json()["configured"] is True

        # Removing the last model on the active gateway clears global default immediately.
        emptied = client.put(
            "/api/agent3/providers/corp_llm",
            json={
                "name": "测试网关",
                "base_url": base_url,
                "default_model": "",
                "enabled": True,
                "activate": False,
                "models": [],
            },
        )
        assert emptied.status_code == 200, emptied.text
        assert emptied.json()["active"] is False
        assert client.get("/api/agent3/provider").json()["configured"] is False

        # P2-8: Re-selecting the deleted last model MUST return 422 and NEVER re-insert it!
        reactivate = client.post(
            "/api/agent3/provider/select",
            json={"provider_id": "corp_llm", "model_id": "deepseek-v4"},
        )
        assert reactivate.status_code == 422, reactivate.text
        assert reactivate.json()["detail"]["code"] == "MODEL_NOT_FOUND"
        assert client.get("/api/agent3/provider").json()["configured"] is False
        providers_after = client.get("/api/agent3/providers").json()
        assert providers_after[0]["models"] == []
        assert providers_after[0]["default_model"] == ""

    # Survives restart: no stale default restored, and new threads cannot run until configured.
    reloaded = create_app(Settings(tmp_path))
    with TestClient(reloaded) as client2:
        assert client2.get("/api/agent3/provider").json()["configured"] is False
        proj_id = client2.post("/api/projects", json={"name": "Empty Default Check"}).json()["id"]
        th = client2.post("/api/agent3/threads", json={"project_id": proj_id, "title": "After Clear"}).json()
        assert th["provider_id"] is None and th["model_id"] is None
        res = client2.post(f"/api/agent3/threads/{th['id']}/turns", json={"text": "hi"})
        assert res.status_code == 422
        assert res.json()["detail"]["code"] == "NO_MODEL_CONFIGURED"


def test_streaming_probe_validates_all_tool_calls_regardless_of_order(tmp_path: Path, monkeypatch):
    """P2-10: SSE tool-call probe must validate every tool call, never pass on first valid ping."""
    _clear_llm_env(monkeypatch)
    current_calls: dict[str, list[tuple[str, str]]] = {"calls": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            if req.get("stream"):
                chunks = [
                    {
                        "index": i,
                        "type": "function",
                        "id": f"call_{i}",
                        "function": {"name": name, "arguments": args},
                    }
                    for i, (name, args) in enumerate(current_calls["calls"])
                ]
                payload = {
                    "id": "chunk_multi",
                    "object": "chat.completion.chunk",
                    "model": req["model"],
                    "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": chunks}, "finish_reason": "tool_calls"}],
                }
                body = f"data: {json.dumps(payload)}\n\ndata: [DONE]\n\n".encode("utf-8")
                mime = "text/event-stream"
            else:
                body = json.dumps(
                    {
                        "id": "sync_multi",
                        "object": "chat.completion",
                        "model": req["model"],
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                    }
                ).encode("utf-8")
                mime = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_port}/v1"
    try:
        good = ("ping", '{"message":"ok"}')
        bad = ("ping", "{}")
        unknown = ("not_ping", '{"message":"ok"}')
        cases = [
            ([good], "passed"),
            ([bad], "tool_call_error"),
            ([good, bad], "tool_call_error"),
            ([bad, good], "tool_call_error"),
            ([unknown, good], "tool_call_error"),
            ([good, unknown], "tool_call_error"),
        ]
        with TestClient(create_app(Settings(tmp_path))) as client:
            for calls, expected in cases:
                current_calls["calls"] = calls
                resp = client.post("/api/agent3/provider/test", json={"base_url": base_url, "model": "alpha"})
                assert resp.status_code == 200, resp.text
                assert resp.json()["status"] == expected, f"calls={calls} got={resp.json()}"
    finally:
        server.shutdown()
        server.server_close()


def test_single_container_static_frontend_headers_csp_and_ws(tmp_path: Path, monkeypatch):
    static_root = tmp_path / "static"
    (static_root / "assets").mkdir(parents=True)
    (static_root / "wasm").mkdir(parents=True)
    (static_root / "pyodide").mkdir(parents=True)
    (static_root / "index.html").write_text("<!doctype html><html><body>WebVSP</body></html>", encoding="utf-8")
    (static_root / "assets" / "sandbox.worker-abc123.js").write_text("self.postMessage('ok')", encoding="utf-8")
    (static_root / "wasm" / "vsp.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00")
    (static_root / "pyodide" / "pyodide.mjs").write_text("export const loadPyodide = () => {}", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside", encoding="utf-8")

    monkeypatch.setenv("WEBVSP_STATIC_DIR", str(static_root))
    app = create_app(Settings(tmp_path / "data"))

    with TestClient(app) as client:
        r_healthz = client.get("/healthz")
        assert r_healthz.status_code == 200
        assert r_healthz.text == "ok\n"

        r_root = client.get("/")
        assert r_root.status_code == 200
        assert r_root.headers["cross-origin-opener-policy"] == "same-origin"
        assert r_root.headers["cross-origin-embedder-policy"] == "require-corp"
        assert r_root.headers["cross-origin-resource-policy"] == "same-origin"
        assert r_root.headers["cache-control"] == "no-cache"
        assert "text/html" in r_root.headers["content-type"]

        r_wasm = client.head("/wasm/vsp.wasm")
        assert r_wasm.status_code == 200
        assert r_wasm.headers["content-type"] == "application/wasm"
        assert "must-revalidate" in r_wasm.headers["cache-control"]

        r_mjs = client.head("/pyodide/pyodide.mjs")
        assert r_mjs.status_code == 200
        assert "application/javascript" in r_mjs.headers["content-type"]

        r_worker = client.get(
            "/assets/sandbox.worker-abc123.js",
            headers={"host": "10.0.0.8:8080", "x-forwarded-proto": "https"},
        )
        assert r_worker.status_code == 200
        assert "immutable" in r_worker.headers["cache-control"]
        assert r_worker.headers["content-security-policy"] == sandbox_csp("https://10.0.0.8:8080", "/")

        r_worker_sub = client.get(
            "/assets/sandbox.worker-abc123.js",
            headers={"host": "intranet.corp", "x-forwarded-proto": "https", "x-forwarded-prefix": "/webvsp"},
        )
        assert r_worker_sub.headers["content-security-policy"] == sandbox_csp("https://intranet.corp", "/webvsp")

        r_missing = client.head("/assets/missing-sandbox-worker.js")
        assert r_missing.status_code == 404
        assert r_missing.headers["cache-control"] == "no-store"
        assert r_missing.headers["cross-origin-opener-policy"] == "same-origin"
        assert r_missing.headers["cross-origin-embedder-policy"] == "require-corp"
        assert r_missing.headers["cross-origin-resource-policy"] == "same-origin"

        r_traversal = client.get("/../secret.txt")
        assert r_traversal.status_code == 404

        r_api_head = client.head("/api/health")
        assert r_api_head.headers["cross-origin-opener-policy"] == "same-origin"
        assert r_api_head.headers["cross-origin-embedder-policy"] == "require-corp"
        assert r_api_head.headers["cross-origin-resource-policy"] == "same-origin"

        with client.websocket_connect("/ws/host") as ws:
            ws.send_text(json.dumps({"type": "ping", "ts": 42}))
            reply = json.loads(ws.receive_text())
            assert reply == {"type": "pong", "ts": 42}
