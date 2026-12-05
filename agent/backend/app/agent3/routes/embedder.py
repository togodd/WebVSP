"""Agent embedder endpoints."""
from __future__ import annotations
from app.agent3.routes.context import ctx
from typing import Any
from fastapi import APIRouter, HTTPException, Request
from app.agent3 import embeddings

from app.agent3.routes.schemas import (
    EmbedderIn, SafeSettingsRoute, endpoint_url, _key_hint,
)
MAX_KNOWLEDGE_BYTES = 25 * 1024 * 1024
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
MAX_SKILL_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_SKILL_FILES = 500
MAX_ASSET_BYTES = 128 * 1024 * 1024


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    def embedder_payload(store):
        active = store.embedder
        saved = store.embedder_settings()
        key = (saved or {}).get("api_key", "")
        mode = ("ollama" if isinstance(active, embeddings.OllamaEmbedder) else
                "openai_compat" if isinstance(active, embeddings.OpenAICompatEmbedder) else "lexical")
        return {"mode": mode, "base_url": getattr(active, "base_url", ""), "model": getattr(active, "model", ""),
                "dim": active.dim, "key_present": bool(key), "key_hint": _key_hint(key),
                "active_provider": active.name, "vectors": store.vec_enabled}

    def embedder_draft(state, store, body):
        if body.mode == "lexical":
            return body.mode, "", "", "", embeddings.FALLBACK_DIM
        saved = store.embedder_settings() or {}
        url = endpoint_url(body.base_url or (saved.get("base_url", "") if saved.get("mode") == body.mode else ""))
        model = body.model.strip() or (saved.get("model", "") if saved.get("mode") == body.mode else "")
        if not model:
            raise HTTPException(status_code=422, detail={"code": "NO_MODEL", "message": "请输入嵌入模型。"})
        from app.agent3.routes.provider import _active_provider, _key_for

        key = (body.api_key or "").strip() or _key_for(url, saved.get("base_url", ""), saved.get("api_key", ""))
        if body.reuse_provider_id:
            legacy = None if state.a3provider_fixed else store.provider_settings()
            if body.reuse_provider_id == _active_provider(state, store, legacy):
                selected = state.llm.config
                key = _key_for(url, selected.base_url, selected.api_key)
            else:
                provider = store.get_provider(body.reuse_provider_id)
                key = _key_for(url, provider["base_url"], provider["api_key"]) if provider else ""
            if not key:
                raise HTTPException(status_code=422, detail={
                    "code": "PROVIDER_KEY_UNAVAILABLE", "message": "该地址没有可复用的服务密钥。",
                })
        return body.mode, url, key if body.mode == "openai_compat" else "", model, body.dim

    def probe_embedder(mode, url, key, model):
        from app.models.provider_failure import ProviderFailure, classify

        try:
            if mode == "lexical":
                return embeddings.FALLBACK_DIM, 0
            if mode == "ollama":
                return embeddings.probe_ollama(url, model)
            return embeddings.probe_openai_compat(url, key, model)
        except Exception as error:
            failure = classify(error) or ProviderFailure("EMBEDDER_TEST_FAILED", "嵌入模型连接失败。")
            raise HTTPException(status_code=502, detail=failure.public()) from None

    @router.get("/embedder/config")
    def get_embedder(request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        return embedder_payload(store)

    @router.put("/embedder/config")
    def save_embedder(body: EmbedderIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        mode, url, key, model, dim = embedder_draft(state, store, body)
        if dim is None:
            dim, _ = probe_embedder(mode, url, key, model)
        with state.a3embedder_lock:
            previous_dim = store.embedder.dim
            saved = store.save_embedder_settings(mode, url, key, model, dim)
            active = embeddings.from_settings(saved)
            store.apply_embedder(active)
            embeddings.set_embedder(active)
            return {**embedder_payload(store), "reindex_recommended": dim != previous_dim or store.vec_mismatch is not None}

    @router.post("/embedder/test")
    def test_embedder(request: Request, body: EmbedderIn | None = None) -> dict[str, Any]:
        state, store = ctx(request)
        payload = embedder_payload(store)
        mode, url, key, model, _ = embedder_draft(state, store, body or EmbedderIn.model_validate(payload))
        dim, latency = probe_embedder(mode, url, key, model)
        return {"ok": True, "dim": dim, "latency_ms": round(latency), "mode": mode, "model": model}

    @router.get("/knowledge/embedder")
    def embedder_info(request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        active = store.embedder
        return {
            "provider": active.name,
            "dim": active.dim,
            "vectors": store.vec_enabled,
            "rebuilt": store.vec_rebuilt,
        }

    return router
