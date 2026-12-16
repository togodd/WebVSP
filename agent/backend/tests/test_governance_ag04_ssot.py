"""Focused AG-04 regression tests for backend SSOT, config validation, and compute layer."""
from __future__ import annotations

import base64
import hashlib
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config
from app.agent3.design.analysis_options import NativeOptions
from app.agent3.engine_executor import BrowserWasmExecutor, RoutingEngineExecutor
from app.agent3.evidence import ProjectEvidence
from app.agent3.tools import ToolError
from app.api.main import create_app
from app.bootstrap import AppState
from app.compute.native_executor import (
    _MAX_KNOWN_SNAPSHOTS_PER_HOST,
    NativeExecError,
    NativeOpenVspExecutor,
    hydrate_snapshot_dict,
    post_native_execute,
)
from app.primitives import CAD_EXPORT_FORMATS, same_origin_url


def test_same_origin_url_normalizes_default_ports_and_rejects_mismatches() -> None:
    assert same_origin_url("https://api.example.com/v1", "https://API.EXAMPLE.COM:443/v2")
    assert same_origin_url("http://127.0.0.1:80/a", "http://127.0.0.1/b")
    assert not same_origin_url("https://api.example.com:8443/v1", "https://api.example.com/v1")
    assert not same_origin_url("http://api.example.com", "https://api.example.com")
    assert not same_origin_url("", "https://api.example.com")
    assert not same_origin_url("not-a-url", "https://api.example.com")
    assert not same_origin_url(None, "https://api.example.com")


def test_config_validation_and_live_env_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEBVSP_AGENT_WORKERS", "6")
    assert config.agent_workers() == 6
    monkeypatch.setenv("WEBVSP_AGENT_WORKERS", "9")
    with pytest.raises(ValueError, match="within 1..8"):
        config.agent_workers()
    monkeypatch.setenv("WEBVSP_AGENT_WORKERS", "abc")
    with pytest.raises(ValueError, match="integer"):
        config.agent_workers()

    monkeypatch.setenv("WEBVSP_TASK_PROMPT_TOKEN_LIMIT", "500")
    with pytest.raises(ValueError, match=">= 10000"):
        config.task_prompt_token_limit()
    monkeypatch.delenv("WEBVSP_CONTEXT_LIMIT", raising=False)
    monkeypatch.delenv("WEBVSP_CONTEXT_TOKENS", raising=False)
    assert config.context_window_limit() == 128_000

    monkeypatch.setenv("WEBVSP_NATIVE_WORKER_URL", "http://vsp-worker:8091/")
    monkeypatch.delenv("WEBVSP_ENGINE_EXECUTOR", raising=False)
    assert config.native_worker_config() == ("http://vsp-worker:8091", "auto")
    monkeypatch.setenv("WEBVSP_ENGINE_EXECUTOR", "invalid")
    assert config.native_worker_config() == ("http://vsp-worker:8091", "auto")
    monkeypatch.delenv("WEBVSP_NATIVE_WORKER_URL", raising=False)
    assert config.native_worker_config() == ("", "browser")

    monkeypatch.setenv("WEBVSP_RENDER_CONTEXT_KEEP_IMAGES", "9")
    assert config.render_context_keep_images() == 4
    monkeypatch.setenv("WEBVSP_RENDER_CONTEXT_KEEP_IMAGES", "-2")
    assert config.render_context_keep_images() == 0
    monkeypatch.setenv("WEBVSP_RENDER_CONTEXT_KEEP_IMAGES", "bad")
    assert config.render_context_keep_images() == 2

    monkeypatch.setenv("WEBVSP_HOUSEKEEPING_INTERVAL_S", "inf")
    assert config.housekeeping_interval_s() == 21600.0
    monkeypatch.setenv("WEBVSP_HOUSEKEEPING_INTERVAL_S", "nan")
    assert config.housekeeping_interval_s() == 21600.0
    monkeypatch.setenv("WEBVSP_HOUSEKEEPING_INTERVAL_S", "0.2")
    assert config.housekeeping_interval_s() == 1.0


def test_native_executor_snapshot_cache_is_bounded_lru() -> None:
    host = "http://ag04-lru-test:8091"
    executor = NativeOpenVspExecutor(runtime=SimpleNamespace(), base_url=host)
    executor.clear_snapshots()
    try:
        shas = [hashlib.sha256(f"snap-{i}".encode()).hexdigest() for i in range(_MAX_KNOWN_SNAPSHOTS_PER_HOST + 25)]
        for sha in shas[:_MAX_KNOWN_SNAPSHOTS_PER_HOST]:
            executor.remember_snapshot(sha)
        # Touch shas[0] so it becomes most recently used; shas[1] becomes oldest.
        assert executor.has_snapshot(shas[0]) is True
        for sha in shas[_MAX_KNOWN_SNAPSHOTS_PER_HOST:]:
            executor.remember_snapshot(sha)
        assert len(NativeOpenVspExecutor._known_snapshots[host]) == _MAX_KNOWN_SNAPSHOTS_PER_HOST
        assert executor.has_snapshot(shas[0]) is True
        assert executor.has_snapshot(shas[1]) is False
        assert executor.has_snapshot(shas[-1]) is True
    finally:
        executor.clear_snapshots()


def test_native_executor_mixed_hydration_skips_cached_sha_and_recovers_on_miss() -> None:
    host = "http://ag04-hydrate-test:8091"
    raw_a = b"snapshot-a-bytes"
    raw_b = b"snapshot-b-bytes"
    sha_a = hashlib.sha256(raw_a).hexdigest()
    sha_b = hashlib.sha256(raw_b).hexdigest()
    store_map = {sha_a: raw_a, sha_b: raw_b}

    class _FakeArtifacts:
        def __init__(self) -> None:
            self.reads: list[str] = []

        def read_bytes(self, sha: str) -> bytes:
            self.reads.append(sha)
            return store_map[sha]

    artifacts = _FakeArtifacts()
    runtime = SimpleNamespace(state=SimpleNamespace(artifacts=artifacts))
    executor = NativeOpenVspExecutor(runtime=runtime, base_url=host)
    executor.clear_snapshots()
    executor.remember_snapshot(sha_a)

    sent_payloads: list[dict] = []

    def _fake_post(operation: str, payload: dict, timeout_s: int) -> dict:
        sent_payloads.append(payload)
        if len(sent_payloads) == 1:
            return {"ok": False, "code": "SNAPSHOT_MISS", "effect_state": "no_change"}
        return {"ok": True, "snapshot_sha256": sha_a}

    try:
        with patch.object(executor, "_post_execute", side_effect=_fake_post):
            result = executor.execute(
                "python",
                {
                    "snapshot_sha256": sha_a,
                    "snapshot_base64": base64.b64encode(raw_a).decode("ascii"),
                    "base": {"snapshot_sha256": sha_b},
                },
            )
        assert result["ok"] is True
        # First call: sha_a was cached (not re-hydrated / stripped); sha_b was hydrated.
        assert "snapshot_base64" not in sent_payloads[0]
        assert sent_payloads[0]["base"]["snapshot_base64"] == base64.b64encode(raw_b).decode("ascii")
        assert artifacts.reads == [sha_b, sha_b]
        # Retry after SNAPSHOT_MISS: both sha_a (from original args) and sha_b are present.
        assert sent_payloads[1]["snapshot_base64"] == base64.b64encode(raw_a).decode("ascii")
        assert sent_payloads[1]["base"]["snapshot_base64"] == base64.b64encode(raw_b).decode("ascii")
    finally:
        executor.clear_snapshots()


def test_post_native_execute_raises_native_exec_error_and_router_maps_to_tool_error() -> None:
    bad_json_resp = httpx.Response(200, content=b"{invalid json", request=httpx.Request("POST", "http://w/execute"))
    with patch("httpx.Client.post", return_value=bad_json_resp):
        with pytest.raises(NativeExecError, match="malformed JSON"):
            post_native_execute("http://w", "native_analysis", {}, 10)

    runtime = SimpleNamespace(state=SimpleNamespace(hosts=SimpleNamespace(session=lambda _s: None)))
    browser = BrowserWasmExecutor(runtime)
    native = NativeOpenVspExecutor(runtime, "http://w")
    router = RoutingEngineExecutor(runtime, browser, native, "native")

    with patch.object(
        native,
        "execute",
        side_effect=NativeExecError("worker timeout", code="HOST_TIMEOUT", effect_state="no_change"),
    ):
        with pytest.raises(ToolError) as exc_info:
            router.run_python({"code": "1+1"})
    assert exc_info.value.data["code"] == "HOST_TIMEOUT"


def test_appstate_composes_evidence_and_native_export_uses_canonical_formats(tmp_path) -> None:
    assert not issubclass(AppState, ProjectEvidence)
    assert "bem" in CAD_EXPORT_FORMATS
    opts = NativeOptions(analysis="export_cad", export_format="bem", prop_id="PROP_1")
    assert opts.export_format == "bem"

    app = create_app(config.Settings(tmp_path))
    with TestClient(app) as client:
        assert isinstance(app.state.agent.evidence, ProjectEvidence)
        resp = client.post(
            "/api/native/export",
            files={"file": ("model.vsp3", b"<Vsp_Geometry/>", "application/xml")},
            data={"format": "bem"},
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "INVALID_FORMAT"


def test_hydrate_snapshot_dict_handles_minimal_runtime_and_value_error() -> None:
    payload = {"snapshot_sha256": "a" * 64, "snapshot_base64": "YWJj"}
    # No hydration needed -> does not touch runtime.state.artifacts
    assert hydrate_snapshot_dict(SimpleNamespace(), payload) == payload
    # Missing .artifacts -> returns cleanly without AttributeError
    assert hydrate_snapshot_dict(SimpleNamespace(), {"snapshot_sha256": "a" * 64}) == {"snapshot_sha256": "a" * 64}

    class _BadArtifacts:
        def read_bytes(self, _sha: str) -> bytes:
            raise ValueError("embedded null byte")

    rt = SimpleNamespace(state=SimpleNamespace(artifacts=_BadArtifacts()))
    assert hydrate_snapshot_dict(rt, {"snapshot_sha256": "bad\x00sha"}) == {"snapshot_sha256": "bad\x00sha"}
