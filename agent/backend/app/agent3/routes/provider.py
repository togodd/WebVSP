"""Agent provider endpoints."""

from __future__ import annotations
import json
import re
from dataclasses import replace
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request

from app.agent3.routes.schemas import (
    FetchModelsIn, ModelSwitchIn, NamedProviderIn, ProviderIn, SafeSettingsRoute,
    TestModelIn, _key_hint, endpoint_url,
)
from app.agent3.routes.context import ctx
from app.models.client import ChatClient
from app.models.provider_failure import ProviderFailure, classify
from app.models.proxy import proxy_for
from app.models.reasoning import configured_reasoning_effort


def _capabilities(model_id: str) -> list[str]:
    value = model_id.lower()
    if any(token in value for token in ("embed", "bge", "nomic")):
        return ["embedding"]
    result = ["chat", "tools"]
    if re.search(r"(^|[-/:])(?:r1|o[134])(?:$|[-:])|reasoning|deepseek-v4", value):
        result.append("reasoning")
    if re.search(r"(^|[-/])vl|vision|gpt-4o|gpt-5|gpt-6|claude|gemini|deepseek-v4\.1-flash|hy4-flash|glm-5\.3-flash|qwen3\.8-flash", value):
        result.append("vision")
    return result


def _active_provider(state, store, saved):
    if saved and saved["active_provider_id"]:
        return saved["active_provider_id"]
    return next((pid for pid, (_, _, url) in store.PROVIDER_PRESETS.items()
                 if url and url == state.llm.config.base_url), "custom")


def _public_named(item, *, active=False, fixed=False):
    key = item.get("api_key", "")
    return {
        "id": item["id"], "name": item["name"], "kind": item["kind"],
        "base_url": item["base_url"], "default_model": item.get("default_model", ""),
        "enabled": bool(item.get("enabled", 1)), "active": active,
        "key_present": bool(key), "key_hint": _key_hint(key),
        "models": [{**model, "capabilities": model.get("capabilities") or _capabilities(model["id"])}
                   for model in json.loads(item.get("models_json") or "[]")],
        "fixed": fixed,
    }


def _fixed():
    return HTTPException(status_code=409, detail={
        "code": "FIXED_PROVIDER", "message": "This deployment fixes the model and endpoint.",
    })


def _same_origin(left, right):
    if not left or not right:
        return False
    x, y = httpx.URL(left), httpx.URL(right)
    return (x.scheme, x.host, x.port) == (y.scheme, y.host, y.port)


def _key_for(base_url, stored_url, key):
    """Only reuse a credential with the same provider origin."""
    return key if _same_origin(base_url, stored_url) else ""


def _persist_compat(state, store, config, retry, models):
    old = store.provider_settings()
    active_id = old["active_provider_id"] if old else None
    if not active_id or not _same_origin(config.base_url, old["base_url"]):
        active_id = next((pid for pid, (_, _, url) in store.PROVIDER_PRESETS.items()
                          if url and url == config.base_url), "custom")
    saved = store.get_provider(active_id) or {}
    name, kind, _ = store.PROVIDER_PRESETS.get(active_id, (active_id, "openai_compat", ""))
    metadata = {item["id"]: item for item in json.loads(saved.get("models_json", "[]"))}
    catalog = [{**metadata.get(item["id"], {}), **item} for item in models]
    store.save_named_provider(
        active_id, saved.get("name", name), saved.get("kind", kind),
        config.base_url, config.api_key, config.model, True, catalog, activate_retry=retry,
    )
    state.llm = ChatClient(config, recorder=state._record_model_call)
    state.a3retry = retry


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    @router.get("/providers")
    def providers(request: Request) -> list[dict[str, Any]]:
        state, store = ctx(request)
        current = state.llm.config
        fixed = state.a3provider_fixed
        legacy = None if fixed else store.provider_settings()
        active_id = _active_provider(state, store, legacy)
        items = {
            pid: {"id": pid, "name": name, "kind": kind, "base_url": url}
            for pid, (name, kind, url) in store.PROVIDER_PRESETS.items()
        }
        items.update({item["id"]: item for item in store.list_providers()})
        active = items[active_id]
        if not legacy or not legacy["active_provider_id"]:
            models = [{"id": item["model_id"], "label": item["label"]} for item in (legacy or {}).get("models", [])]
            active = {**active, "base_url": current.base_url, "default_model": current.model, "enabled": True,
                      "api_key": current.api_key, "models_json": json.dumps(models or [{"id": current.model, "label": current.model}])}
            items[active_id] = active
        return [_public_named(item, active=pid == active_id, fixed=fixed) for pid, item in items.items()]

    @router.put("/providers/{provider_id}")
    def save_named(provider_id: str, body: NamedProviderIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        if state.a3provider_fixed:
            raise _fixed()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", provider_id):
            raise HTTPException(status_code=422, detail={"code": "INVALID_PROVIDER_ID", "message": "Invalid provider ID."})
        url = endpoint_url(body.base_url)
        with state.a3provider_lock:
            legacy = store.provider_settings()
            active = provider_id == _active_provider(state, store, legacy)
            activate = body.activate or active
            existing = store.get_provider(provider_id) or {}
            name, kind, _ = store.PROVIDER_PRESETS.get(provider_id, (provider_id, "openai_compat", ""))
            kind = body.kind or existing.get("kind", kind)
            current = state.llm.config
            old_url, old_key = ((current.base_url, existing.get("api_key", current.api_key)) if active else
                                (existing.get("base_url", ""), existing.get("api_key", "")))
            key = (body.api_key or "").strip() or _key_for(url, old_url, old_key)
            model = body.default_model.strip()
            if activate and (not body.enabled or not model or (not key and kind != "ollama")):
                raise HTTPException(status_code=422, detail={"code": "INCOMPLETE_PROVIDER", "message": "请填写模型与凭据。"})
            models = (json.loads(existing.get("models_json", "[]")) if body.models is None else
                      [item.model_dump() for item in body.models])
            if model and not any(item["id"] == model for item in models):
                models.insert(0, {"id": model, "label": model})
            saved = store.save_named_provider(
                provider_id, body.name or existing.get("name", name), kind, url, key, model, body.enabled,
                models, activate_retry=state.a3retry if activate else None,
            )
            if activate:
                updated = replace(current, base_url=url, api_key=key or "ollama", model=model)
                state.llm = ChatClient(updated, recorder=state._record_model_call)
        return _public_named(saved, active=activate)

    @router.post("/provider/fetch-models")
    def fetch_models(body: FetchModelsIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        current = state.llm.config
        saved = store.get_provider(body.provider_id) if body.provider_id else None
        preset = store.PROVIDER_PRESETS.get(body.provider_id or "")
        url = endpoint_url(body.base_url or (saved or {}).get("base_url")
                           or (preset[2] if preset else "") or current.base_url)
        if state.a3provider_fixed:
            if url != current.base_url:
                raise _fixed()
            key = current.api_key
        else:
            old_url, old_key = ((saved["base_url"], saved["api_key"]) if saved else
                                (current.base_url, current.api_key))
            key = (body.api_key or "").strip() or _key_for(url, old_url, old_key)
        try:
            response = httpx.get(f"{url}/models", headers={"Authorization": f"Bearer {key}"} if key else {},
                                 timeout=12, proxy=proxy_for(httpx.URL(url).host), trust_env=False)
            response.raise_for_status()
            data = response.json()
            ids = dict.fromkeys(item["id"] for item in data["data"] if isinstance(item, dict)
                                and isinstance(item.get("id"), str) and 0 < len(item["id"]) <= 120
                                and (not key or key not in item["id"]))
            return {"models": [{"id": model, "label": model, "capabilities": _capabilities(model)}
                               for model in ids]}
        except Exception as error:
            failure = classify(error) or ProviderFailure("PROVIDER_FETCH_FAILED", "无法获取模型列表")
            raise HTTPException(status_code=502, detail=failure.public()) from None

    @router.get("/provider")
    def provider(request: Request) -> dict[str, Any]:
        """The saved connection. The key itself is never returned."""
        state, store = ctx(request)
        config = state.llm.config
        fixed = getattr(state, "a3provider_fixed", False)
        saved = None if fixed else store.provider_settings()
        models = saved["models"] if saved else []
        if not models:
            models = [{"model_id": config.model, "label": config.model}]
        return {
            **config.public(),
            "key_present": bool(config.api_key),
            "key_hint": _key_hint(config.api_key),
            "retry": getattr(state, "a3retry", "default"),
            "persisted": saved is not None,
            "fixed": fixed,
            "models": [
                {
                    "id": item["model_id"],
                    "label": item["label"],
                    "default": item["model_id"] == config.model,
                }
                for item in models
            ],
        }

    @router.put("/provider")
    def save_provider(body: ProviderIn, request: Request) -> dict[str, Any]:
        """Persist one connection and its model catalog; apply it to this process."""
        state, store = ctx(request)
        if getattr(state, "a3provider_fixed", False):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "FIXED_PROVIDER",
                    "message": "This deployment fixes the model and endpoint.",
                },
            )
        current = state.llm.config
        url = endpoint_url(body.base_url)
        key = (body.api_key or "").strip() or _key_for(url, current.base_url, current.api_key)
        if not key:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "NO_KEY",
                    "message": "需要 API key：首次保存请填写，之后留空表示沿用",
                },
            )
        if body.retry not in ("default", "never", "always"):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "INVALID_RETRY",
                    "message": "重试策略只能是 default / never / always",
                },
            )
        models = [
            {"id": item.id.strip(), "label": (item.label or item.id).strip()}
            for item in body.models
            if item.id.strip()
        ]
        if not any(item["id"] == body.model for item in models):
            models.insert(0, {"id": body.model, "label": body.model})
        updated = replace(current,
            base_url=endpoint_url(body.base_url),
            api_key=key,
            model=body.model,
            session=current.session,
            timeout_s=current.timeout_s,
        )
        with state.a3provider_lock:
            _persist_compat(state, store, updated, body.retry, models)
        return {
            **updated.public(),
            "key_present": True,
            "key_hint": _key_hint(key),
            "retry": body.retry,
            "persisted": True,
            "models": [
                {
                    "id": item["id"],
                    "label": item["label"],
                    "default": item["id"] == body.model,
                }
                for item in models
            ],
        }

    @router.post("/provider/test")
    def test_provider(body: TestModelIn, request: Request) -> dict[str, Any]:
        """Test a saved or draft connection without changing it."""
        state, store = ctx(request)
        import time

        import httpx

        from app.models.client import ChatClient, LLMConfig, LLMError
        from app.models.provider_failure import ProviderFailure

        current = state.llm.config
        saved = store.get_provider(body.provider_id) if body.provider_id else None
        base_url = endpoint_url(body.base_url or (saved or {}).get("base_url") or current.base_url)
        model = body.model or (saved or {}).get("default_model") or current.model
        fixed = getattr(state, "a3provider_fixed", False)
        if fixed and (base_url != current.base_url or model != current.model):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "FIXED_PROVIDER",
                    "message": "Test the configured model and endpoint only.",
                },
            )
        key = (
            current.api_key
            if fixed
            else (body.api_key or "").strip() or (
                _key_for(base_url, saved["base_url"], saved["api_key"]) if saved else
                _key_for(base_url, current.base_url, current.api_key)
            )
        )
        if not key and (body.provider_id == "ollama" or (saved or {}).get("kind") == "ollama"):
            key = "ollama"
        if not key:
            raise HTTPException(
                status_code=409,
                detail={"code": "NO_KEY", "message": "没有配置 API key"},
            )
        draft = ChatClient(
            LLMConfig(
                base_url=base_url,
                api_key=key,
                model=model,
                session=current.session,
                timeout_s=min(current.timeout_s, 20.0),
            )
        )
        started = time.perf_counter()
        effort = body.reasoning_effort if body.reasoning_effort is not None else configured_reasoning_effort()
        try:
            via_proxy = bool(proxy_for(httpx.URL(base_url).host))
            draft.chat(
                [{"role": "user", "content": body.prompt}],
                max_tokens=20 if effort == "none" else 512,
                reasoning_effort=effort,
            )
        except (
            Exception
        ) as error:  # The provider body and SDK error text are not public.
            failure = (
                error.failure if isinstance(error, LLMError) else None
            ) or ProviderFailure(
                "PROVIDER_TEST_FAILED",
                "Could not verify the model provider connection.",
            )
            raise HTTPException(status_code=502, detail=failure.public()) from None
        return {
            "ok": True,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "reasoning_effort": effort or "provider_default",
            "via_proxy": via_proxy,
            "model": model,
        }

    @router.post("/provider/switch")
    def switch_provider(body: ModelSwitchIn, request: Request) -> dict[str, Any]:
        """Compatibility: switch the model and persist it with the current settings."""
        state, store = ctx(request)
        if getattr(state, "a3provider_fixed", False):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "FIXED_PROVIDER",
                    "message": "This deployment fixes the model and endpoint.",
                },
            )
        current = state.llm.config
        model = body.model or current.model
        base_url = endpoint_url(body.base_url or current.base_url)
        key = body.api_key or _key_for(base_url, current.base_url, current.api_key)
        if not key:
            raise HTTPException(status_code=409, detail={"code": "NO_KEY", "message": "没有配置 API key"})
        saved = store.provider_settings() or {"models": [], "retry": "default"}
        models = [
            {
                "id": item.get("id") or item["model_id"],
                "label": item.get("label") or item.get("model_id") or item["id"],
            }
            for item in saved["models"]
        ]
        existing = next((item for item in models if item["id"] == model), None)
        models = [item for item in models if item["id"] != model]
        models.insert(
            0, {"id": model, "label": existing["label"] if existing else model}
        )
        updated = replace(current, base_url=base_url, api_key=key, model=model)
        with state.a3provider_lock:
            _persist_compat(state, store, updated, saved["retry"], models)
        return updated.public()

    return router
