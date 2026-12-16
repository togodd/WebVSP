"""Agent provider endpoints: pure intranet multi-gateway catalog, discovery, and two-step probe."""

from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request

from app.agent3.provider_client import probe_streaming_tool_call
from app.agent3.provider_config import (
    DEFAULT_CONTEXT_WINDOW,
    extract_fetched_context_window,
    llm_config_from_provider_row,
    merge_fetched_models,
    normalize_model_entry,
    parse_headers_json,
    parse_models_json,
    resolve_active_default_config,
)
from app.agent3.routes.context import ctx
from app.agent3.routes.schemas import (
    FetchModelsIn,
    ModelSwitchIn,
    NamedProviderIn,
    ProviderIn,
    ProviderSelectIn,
    SafeSettingsRoute,
    TestModelIn,
    _key_hint,
    endpoint_url,
    sanitize_headers,
)
from app.models.capabilities import infer_model_capabilities as _capabilities
from app.models.client import (
    ChatClient,
    LLMConfig,
    LLMError,
    normalize_thinking_protocol,
    supported_reasoning_efforts,
)
from app.models.provider_failure import ProviderFailure, classify
from app.models.proxy import proxy_for
from app.primitives import same_origin_url


def _active_provider(state, store, saved) -> str | None:
    if saved and saved.get("active_provider_id"):
        return str(saved["active_provider_id"])
    return getattr(state.llm.config, "provider_id", None)


def _public_named(item: dict[str, Any], *, active: bool = False, fixed: bool = False) -> dict[str, Any]:
    key = str(item.get("api_key") or "")
    proto = normalize_thinking_protocol(item.get("thinking_protocol"))
    models = parse_models_json(item.get("models_json"), thinking_protocol=proto)
    return {
        "id": item["id"],
        "name": item["name"],
        "kind": item.get("kind") or "openai_compat",
        "base_url": item["base_url"],
        "default_model": item.get("default_model", ""),
        "enabled": bool(item.get("enabled", 1)),
        "active": active,
        "builtin": False,
        "key_present": bool(key),
        "key_hint": _key_hint(key),
        "verify_tls": bool(item.get("verify_tls", 1)),
        "timeout_s": item.get("timeout_s"),
        "extra_headers": parse_headers_json(item.get("extra_headers_json")),
        "thinking_mode": item.get("thinking_mode") or "auto",
        "thinking_protocol": proto,
        "connection_uid": str(item.get("connection_uid") or ""),
        "models": models,
        "fixed": fixed,
    }


def _fixed() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "FIXED_PROVIDER",
            "message": "This deployment fixes the model and endpoint.",
        },
    )


def _key_for(base_url: str, stored_url: str, key: str) -> str:
    """Only reuse a credential with the same provider origin."""
    return key if same_origin_url(base_url, stored_url) else ""


def _refresh_state_llm(state, store) -> None:
    """Re-synchronize `state.llm` from the unified provider resolver."""
    env_like = replace(
        state.llm.config,
        base_url="",
        api_key="",
        model="",
        allow_empty_key=False,
        provider_id=None,
        connection_uid="",
    )
    resolved, _, retry = resolve_active_default_config(store, env_like, fixed=state.a3provider_fixed)
    state.llm = ChatClient(resolved, recorder=state._record_model_call)
    state.a3retry = retry


def _persist_compat(state, store, config: LLMConfig, retry: str, models: list[dict[str, Any]]):
    old = store.provider_settings()
    active_id = old["active_provider_id"] if old and old.get("active_provider_id") else None
    if not active_id or not same_origin_url(config.base_url, (old or {}).get("base_url", "")):
        active_id = "default_gateway"
    saved = store.get_provider(active_id) or {}
    proto = normalize_thinking_protocol(config.thinking_protocol)
    metadata = {m["id"]: m for m in parse_models_json(saved.get("models_json"), thinking_protocol=proto)}
    catalog = [
        normalize_model_entry({**metadata.get(item["id"], {}), **item}, thinking_protocol=proto)
        for item in models
    ]
    row = store.save_named_provider(
        active_id,
        saved.get("name") or "内网网关",
        saved.get("kind") or "openai_compat",
        config.base_url,
        config.api_key,
        config.model,
        True,
        catalog,
        activate_retry=retry,
        verify_tls=config.verify_tls,
        timeout_s=config.timeout_s,
        extra_headers=dict(config.extra_headers),
        thinking_mode=config.thinking_mode,
        thinking_protocol=proto,
    )
    resolved = llm_config_from_provider_row(
        row,
        model_id=config.model,
        session=config.session,
        default_timeout_s=config.timeout_s,
    )
    state.llm = ChatClient(resolved, recorder=state._record_model_call)
    state.a3retry = retry


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    @router.get("/providers")
    def providers(request: Request) -> list[dict[str, Any]]:
        state, store = ctx(request)
        current = state.llm.config
        fixed = state.a3provider_fixed
        if fixed:
            if not current.configured:
                return []
            return [
                _public_named(
                    {
                        "id": current.provider_id or "fixed_env",
                        "name": "环境变量固定模型",
                        "kind": "openai_compat",
                        "base_url": current.base_url,
                        "default_model": current.model,
                        "enabled": 1,
                        "api_key": current.api_key,
                        "verify_tls": int(current.verify_tls),
                        "timeout_s": current.timeout_s,
                        "extra_headers_json": json.dumps(dict(current.extra_headers)),
                        "thinking_mode": current.thinking_mode,
                        "thinking_protocol": current.thinking_protocol,
                        "connection_uid": current.connection_uid,
                        "models_json": json.dumps(
                            [
                                {
                                    "id": current.model,
                                    "label": current.model,
                                    "context_window": current.context_window,
                                    "max_output_tokens": current.max_output_tokens,
                                    "vision": current.vision,
                                    "enabled": True,
                                }
                            ]
                        ),
                    },
                    active=True,
                    fixed=True,
                )
            ]

        legacy = store.provider_settings()
        active_id = _active_provider(state, store, legacy)
        rows = store.list_providers()
        items: dict[str, dict[str, Any]] = {row["id"]: row for row in rows}

        # Preserve pre-migration legacy DB that only had a3_provider (never synthesize public DeepSeek on empty DB).
        if not items and legacy and legacy.get("base_url") and legacy.get("model"):
            legacy_models = [
                {"id": item["model_id"], "label": item["label"]}
                for item in legacy.get("models", [])
            ] or [{"id": legacy["model"], "label": legacy["model"]}]
            synth_id = legacy.get("active_provider_id") or "legacy_gateway"
            items[synth_id] = {
                "id": synth_id,
                "name": "已保存网关",
                "kind": "openai_compat",
                "base_url": legacy["base_url"],
                "default_model": legacy["model"],
                "enabled": 1,
                "api_key": legacy.get("api_key", ""),
                "verify_tls": int(bool(legacy.get("verify_tls", True))),
                "timeout_s": legacy.get("timeout_s"),
                "extra_headers_json": json.dumps(legacy.get("extra_headers") or {}),
                "thinking_mode": legacy.get("thinking_mode") or "auto",
                "thinking_protocol": legacy.get("thinking_protocol") or "auto",
                "connection_uid": "",
                "models_json": json.dumps(legacy_models),
            }
            active_id = synth_id
        elif not items and current.configured:
            # Environment-configured gateway without DB rows.
            env_id = current.provider_id or "env_gateway"
            items[env_id] = {
                "id": env_id,
                "name": "环境变量网关",
                "kind": "openai_compat",
                "base_url": current.base_url,
                "default_model": current.model,
                "enabled": 1,
                "api_key": current.api_key,
                "verify_tls": int(current.verify_tls),
                "timeout_s": current.timeout_s,
                "extra_headers_json": json.dumps(dict(current.extra_headers)),
                "thinking_mode": current.thinking_mode,
                "thinking_protocol": current.thinking_protocol,
                "connection_uid": current.connection_uid,
                "models_json": json.dumps(
                    [
                        {
                            "id": current.model,
                            "label": current.model,
                            "context_window": current.context_window,
                            "max_output_tokens": current.max_output_tokens,
                            "vision": current.vision,
                            "enabled": True,
                        }
                    ]
                ),
            }
            active_id = env_id

        return [
            _public_named(item, active=(pid == active_id and bool(item.get("enabled", 1))), fixed=False)
            for pid, item in items.items()
        ]

    @router.put("/providers/{provider_id}")
    def save_named(provider_id: str, body: NamedProviderIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        if state.a3provider_fixed:
            raise _fixed()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", provider_id):
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_PROVIDER_ID", "message": "无效的网关 ID。"},
            )
        url = endpoint_url(body.base_url)
        extra_headers = sanitize_headers(body.extra_headers) if body.extra_headers is not None else None
        with state.a3provider_lock:
            legacy = store.provider_settings()
            was_active = provider_id == _active_provider(state, store, legacy)
            existing = store.get_provider(provider_id) or {}
            kind = body.kind or existing.get("kind") or "openai_compat"
            old_url = str(existing.get("base_url") or "")
            old_key = str(existing.get("api_key") or "")
            if body.clear_api_key:
                key = ""
            else:
                key = (body.api_key or "").strip() or _key_for(url, old_url, old_key)

            thinking_mode = body.thinking_mode or existing.get("thinking_mode") or "auto"
            thinking_protocol = normalize_thinking_protocol(
                body.thinking_protocol or existing.get("thinking_protocol") or "auto"
            )
            verify_tls = (
                bool(body.verify_tls)
                if body.verify_tls is not None
                else bool(existing.get("verify_tls", 1))
            )
            timeout_s = body.timeout_s if "timeout_s" in body.model_fields_set else existing.get("timeout_s")
            final_headers = (
                extra_headers
                if extra_headers is not None
                else parse_headers_json(existing.get("extra_headers_json"))
            )

            existing_models = parse_models_json(existing.get("models_json"), thinking_protocol=thinking_protocol)
            if body.models is None:
                models = existing_models
            else:
                existing_by_id = {m["id"]: m for m in existing_models}
                models = []
                for item in body.models:
                    dumped = item.model_dump()
                    prev = existing_by_id.get(dumped["id"], {})
                    if dumped.get("context_window") is None:
                        dumped["context_window"] = prev.get("context_window", DEFAULT_CONTEXT_WINDOW)
                    if dumped.get("vision") is None:
                        dumped["vision"] = prev.get("vision", "auto")
                    if not dumped.get("capabilities"):
                        dumped["capabilities"] = prev.get("capabilities") or _capabilities(dumped["id"])
                    models.append(normalize_model_entry(dumped, thinking_protocol=thinking_protocol))

            model = body.default_model.strip()
            if not model and models:
                first_enabled = next((m["id"] for m in models if m.get("enabled", True)), models[0]["id"])
                model = first_enabled
            if model and not any(item["id"] == model for item in models):
                models.insert(0, normalize_model_entry({"id": model, "label": model}, thinking_protocol=thinking_protocol))

            if body.activate and (not body.enabled or not model):
                raise HTTPException(
                    status_code=422,
                    detail={"code": "INCOMPLETE_PROVIDER", "message": "请至少配置并启用一个模型后再设为默认。"},
                )

            saved = store.save_named_provider(
                provider_id,
                (body.name or existing.get("name") or provider_id).strip() or provider_id,
                kind,
                url,
                key,
                model,
                body.enabled,
                models,
                activate_retry=state.a3retry if body.activate else None,
                verify_tls=verify_tls,
                timeout_s=timeout_s,
                extra_headers=final_headers,
                thinking_mode=thinking_mode,
                thinking_protocol=thinking_protocol,
            )
            if body.activate or was_active:
                _refresh_state_llm(state, store)
            after_legacy = store.provider_settings()
            is_now_active = bool(after_legacy and after_legacy.get("active_provider_id") == provider_id)
        return _public_named(saved, active=is_now_active)

    @router.post("/provider/select")
    def select_default_provider(body: ProviderSelectIn, request: Request) -> dict[str, Any]:
        """Set the global default (provider_id, model_id) for new threads without touching existing threads."""
        state, store = ctx(request)
        if state.a3provider_fixed:
            raise _fixed()
        with state.a3provider_lock:
            row = store.get_provider(body.provider_id)
            if row is None:
                raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "未找到该网关。"})
            if not bool(row.get("enabled", 1)):
                raise HTTPException(status_code=422, detail={"code": "PROVIDER_DISABLED", "message": "请先启用该网关。"})
            proto = normalize_thinking_protocol(row.get("thinking_protocol"))
            models = parse_models_json(row.get("models_json"), thinking_protocol=proto)
            target_meta = next((m for m in models if m["id"] == body.model_id), None)
            if models and target_meta is None:
                raise HTTPException(status_code=422, detail={"code": "MODEL_NOT_FOUND", "message": f"该网关下未找到模型 {body.model_id}。"})
            if target_meta is not None and not target_meta.get("enabled", True):
                raise HTTPException(status_code=422, detail={"code": "MODEL_DISABLED", "message": "请先启用该模型。"})
            saved = store.set_active_default(body.provider_id, body.model_id, retry=state.a3retry)
            _refresh_state_llm(state, store)
        return {
            "provider": _public_named(saved, active=True),
            "default_model": body.model_id,
            "config": state.llm.config.public(),
        }

    @router.delete("/providers/{provider_id}")
    def delete_named(provider_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        if state.a3provider_fixed:
            raise _fixed()
        with state.a3provider_lock:
            legacy = store.provider_settings()
            was_active = provider_id == _active_provider(state, store, legacy)
            all_rows = store.list_providers()
            if was_active and len(all_rows) > 1:
                raise HTTPException(
                    status_code=409,
                    detail={"code": "ACTIVE_PROVIDER", "message": "请先将其他网关设为默认后再删除当前默认网关。"},
                )
            deleted = store.delete_provider(provider_id)
            if deleted and was_active:
                _refresh_state_llm(state, store)
        if not deleted:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "未找到该网关。"})
        return {"deleted": provider_id}

    @router.post("/provider/fetch-models")
    def fetch_models(body: FetchModelsIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        current = state.llm.config
        saved = store.get_provider(body.provider_id) if body.provider_id else None
        raw_url = body.base_url or (saved or {}).get("base_url") or current.base_url
        url = endpoint_url(raw_url)
        if state.a3provider_fixed:
            if url != current.base_url:
                raise _fixed()
            key = current.api_key
            verify_tls = current.verify_tls
            extra_headers = dict(current.extra_headers)
            proto = current.thinking_protocol
        else:
            old_url, old_key = (
                (saved["base_url"], saved["api_key"])
                if saved
                else (current.base_url, current.api_key)
            )
            key = "" if body.clear_api_key else ((body.api_key or "").strip() or _key_for(url, old_url, old_key))
            verify_tls = (
                bool(body.verify_tls)
                if body.verify_tls is not None
                else bool((saved or {}).get("verify_tls", current.verify_tls))
            )
            extra_headers = (
                sanitize_headers(body.extra_headers)
                if body.extra_headers is not None
                else parse_headers_json((saved or {}).get("extra_headers_json"))
            )
            proto = normalize_thinking_protocol((saved or {}).get("thinking_protocol") or current.thinking_protocol)
        headers: dict[str, str] = {}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        headers.update(extra_headers)
        try:
            client_kwargs: dict[str, Any] = {
                "timeout": 12,
                "proxy": proxy_for(httpx.URL(url).host),
                "trust_env": False,
            }
            if not verify_tls:
                client_kwargs["verify"] = False
            with httpx.Client(**client_kwargs) as client:
                response = client.get(f"{url}/models", headers=headers)
            response.raise_for_status()
            data = response.json()
            raw_list = data.get("data") if isinstance(data, dict) else None
            if not isinstance(raw_list, list):
                raise ValueError("missing data list")
            fetched_entries: list[dict[str, Any]] = []
            seen: set[str] = set()
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                mid = item.get("id")
                if not isinstance(mid, str) or not (0 < len(mid) <= 120):
                    continue
                if key and key in mid:
                    continue
                if mid in seen:
                    continue
                seen.add(mid)
                detected_ctx = extract_fetched_context_window(item)
                fetched_entries.append(
                    {
                        "id": mid,
                        "label": mid,
                        "context_window": detected_ctx,
                        "capabilities": _capabilities(mid),
                    }
                )
            existing_models = (
                parse_models_json(saved.get("models_json"), thinking_protocol=proto)
                if saved
                else []
            )
            merged = merge_fetched_models(existing_models, fetched_entries, thinking_protocol=proto)
            return {
                "models": merged,
                "fetched_count": len(fetched_entries),
            }
        except Exception as error:
            failure = classify(error) or ProviderFailure("PROVIDER_FETCH_FAILED", "无法获取模型列表")
            raise HTTPException(status_code=502, detail=failure.public()) from None

    @router.get("/provider")
    def provider(request: Request) -> dict[str, Any]:
        """The active default connection. The key itself is never returned."""
        state, store = ctx(request)
        config = state.llm.config
        fixed = getattr(state, "a3provider_fixed", False)
        saved = None if fixed else store.provider_settings()
        active_row = (
            store.get_provider(saved["active_provider_id"])
            if saved and saved.get("active_provider_id")
            else None
        )
        if active_row:
            proto = normalize_thinking_protocol(active_row.get("thinking_protocol"))
            models = [
                {
                    "id": item["id"],
                    "label": item["label"],
                    "context_window": item["context_window"],
                    "default": item["id"] == config.model,
                }
                for item in parse_models_json(active_row.get("models_json"), thinking_protocol=proto)
            ]
        else:
            legacy_models = saved["models"] if saved else []
            models = [
                {
                    "id": item["model_id"],
                    "label": item["label"],
                    "context_window": config.context_window,
                    "default": item["model_id"] == config.model,
                }
                for item in legacy_models
            ]
            if not models and config.model:
                models = [
                    {
                        "id": config.model,
                        "label": config.model,
                        "context_window": config.context_window,
                        "default": True,
                    }
                ]
        return {
            **config.public(),
            "key_present": bool(config.api_key),
            "key_hint": _key_hint(config.api_key),
            "retry": getattr(state, "a3retry", "default"),
            "persisted": saved is not None,
            "fixed": fixed,
            "models": models,
        }

    @router.put("/provider")
    def save_provider(body: ProviderIn, request: Request) -> dict[str, Any]:
        """Compatibility endpoint: persist one connection and apply as global default."""
        state, store = ctx(request)
        if getattr(state, "a3provider_fixed", False):
            raise _fixed()
        current = state.llm.config
        url = endpoint_url(body.base_url)
        key = "" if body.clear_api_key else ((body.api_key or "").strip() or _key_for(url, current.base_url, current.api_key))
        if body.retry not in ("default", "never", "always"):
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_RETRY", "message": "重试策略只能是 default / never / always"},
            )
        extra_headers = sanitize_headers(body.extra_headers)
        models = [
            item.model_dump()
            for item in body.models
            if item.id.strip()
        ]
        if not any(item["id"] == body.model for item in models):
            models.insert(0, {"id": body.model, "label": body.model})
        updated = replace(
            current,
            base_url=url,
            api_key=key,
            model=body.model,
            session=current.session,
            timeout_s=float(body.timeout_s) if body.timeout_s is not None else current.timeout_s,
            verify_tls=body.verify_tls,
            extra_headers=tuple(sorted(extra_headers.items())),
            allow_empty_key=True,
            thinking_mode=body.thinking_mode,
            thinking_protocol=body.thinking_protocol,
        )
        with state.a3provider_lock:
            _persist_compat(state, store, updated, body.retry, models)
        applied = state.llm.config
        return {
            **applied.public(),
            "key_present": bool(key),
            "key_hint": _key_hint(key),
            "retry": body.retry,
            "persisted": True,
            "models": [
                {
                    "id": item["id"],
                    "label": item.get("label") or item["id"],
                    "default": item["id"] == body.model,
                }
                for item in models
            ],
        }

    @router.post("/provider/test")
    def test_provider(body: TestModelIn, request: Request) -> dict[str, Any]:
        """Two-step probe: (1) basic chat completion + (2) streaming tool-call probe reusing production parser."""
        state, store = ctx(request)
        current = state.llm.config
        saved = store.get_provider(body.provider_id) if body.provider_id else None
        base_url = endpoint_url(body.base_url or (saved or {}).get("base_url") or current.base_url)
        model = (body.model or (saved or {}).get("default_model") or current.model).strip()
        if not model:
            raise HTTPException(
                status_code=422,
                detail={"code": "NO_MODEL", "message": "请先填写要测试的模型名称。"},
            )
        fixed = getattr(state, "a3provider_fixed", False)
        if fixed and (base_url != current.base_url or model != current.model):
            raise HTTPException(
                status_code=409,
                detail={"code": "FIXED_PROVIDER", "message": "Test the configured model and endpoint only."},
            )
        if fixed:
            key = current.api_key
            verify_tls = current.verify_tls
            timeout_s = min(current.timeout_s, 30.0)
            extra_headers = dict(current.extra_headers)
            thinking_mode = current.thinking_mode
            thinking_protocol = current.thinking_protocol
            ctx_window = current.context_window
            max_out = current.max_output_tokens
        else:
            key = (
                ""
                if body.clear_api_key
                else (body.api_key or "").strip()
                or (
                    _key_for(base_url, saved["base_url"], saved["api_key"])
                    if saved
                    else _key_for(base_url, current.base_url, current.api_key)
                )
            )
            verify_tls = (
                bool(body.verify_tls)
                if body.verify_tls is not None
                else bool((saved or {}).get("verify_tls", current.verify_tls))
            )
            raw_timeout = body.timeout_s or (saved or {}).get("timeout_s") or current.timeout_s
            timeout_s = min(float(raw_timeout), 30.0)
            extra_headers = (
                sanitize_headers(body.extra_headers)
                if body.extra_headers is not None
                else parse_headers_json((saved or {}).get("extra_headers_json"))
            )
            thinking_mode = body.thinking_mode or (saved or {}).get("thinking_mode") or "auto"
            thinking_protocol = normalize_thinking_protocol(
                body.thinking_protocol or (saved or {}).get("thinking_protocol") or "auto"
            )
            saved_models = parse_models_json((saved or {}).get("models_json"), thinking_protocol=thinking_protocol)
            meta = next((m for m in saved_models if m["id"] == model), None)
            ctx_window = meta["context_window"] if meta else DEFAULT_CONTEXT_WINDOW
            max_out = meta.get("max_output_tokens") if meta else None

        draft_cfg = LLMConfig(
            base_url=base_url,
            api_key=key,
            model=model,
            session=current.session,
            timeout_s=timeout_s,
            verify_tls=verify_tls,
            extra_headers=tuple(sorted(extra_headers.items())),
            allow_empty_key=True,
            thinking_mode=thinking_mode,
            thinking_protocol=thinking_protocol,
            context_window=ctx_window,
            max_output_tokens=max_out,
        )
        draft = ChatClient(draft_cfg)
        effort = body.reasoning_effort or "default"
        started = time.perf_counter()
        via_proxy = bool(proxy_for(httpx.URL(base_url).host))

        # Step 1: basic chat connectivity & auth verification
        try:
            chat_res = draft.chat(
                [{"role": "user", "content": body.prompt}],
                max_tokens=64 if effort in {"default", "off", "none"} else 512,
                reasoning_effort=effort,
            )
            if not (str(chat_res.get("content") or "").strip() or str(chat_res.get("reasoning") or "").strip()):
                raise LLMError(
                    "模型返回了空回复。",
                    failure=ProviderFailure("PROVIDER_EMPTY_RESPONSE", "模型返回了空回复。"),
                )
        except Exception as error:
            failure = (
                error.failure if isinstance(error, LLMError) else None
            ) or ProviderFailure(
                "PROVIDER_TEST_FAILED",
                "无法连接模型服务。",
            )
            raise HTTPException(
                status_code=502,
                detail={**failure.public(), "status": "chat_error"},
            ) from None

        chat_latency_ms = round((time.perf_counter() - started) * 1000)

        # Step 2: streaming tool-call probe reusing production streaming parser
        stream_res = probe_streaming_tool_call(
            draft_cfg,
            reasoning_effort=effort,
            timeout_s=min(timeout_s, 20.0),
        )
        return {
            "ok": bool(stream_res["ok"]),
            "status": stream_res["status"],
            "chat_ok": True,
            "tools_ok": bool(stream_res["tools_ok"]),
            "latency_ms": chat_latency_ms,
            "reasoning_effort": effort,
            "via_proxy": via_proxy,
            "model": model,
            "error_code": stream_res.get("error_code"),
            "detail": stream_res.get("detail") or "",
            "supported_reasoning_efforts": supported_reasoning_efforts(model, thinking_protocol),
        }

    @router.post("/provider/switch")
    def switch_provider(body: ModelSwitchIn, request: Request) -> dict[str, Any]:
        """Compatibility: switch the global default model and persist it with current settings."""
        state, store = ctx(request)
        if getattr(state, "a3provider_fixed", False):
            raise _fixed()
        current = state.llm.config
        model = (body.model or current.model).strip()
        base_url = endpoint_url(body.base_url or current.base_url)
        key = (body.api_key or "").strip() or _key_for(base_url, current.base_url, current.api_key)
        saved = store.provider_settings() or {"models": [], "retry": "default"}
        active_row = (
            store.get_provider(saved["active_provider_id"])
            if saved.get("active_provider_id")
            else None
        )
        if active_row and same_origin_url(base_url, active_row["base_url"]):
            existing_models = parse_models_json(
                active_row.get("models_json"),
                thinking_protocol=active_row.get("thinking_protocol") or "auto",
            )
        else:
            existing_models = [
                {
                    "id": item.get("id") or item["model_id"],
                    "label": item.get("label") or item.get("model_id") or item["id"],
                }
                for item in saved["models"]
            ]
        existing = next((item for item in existing_models if item["id"] == model), None)
        models = [item for item in existing_models if item["id"] != model]
        models.insert(0, existing if existing else {"id": model, "label": model})
        updated = replace(current, base_url=base_url, api_key=key, model=model, allow_empty_key=True)
        with state.a3provider_lock:
            _persist_compat(state, store, updated, saved["retry"], models)
        return state.llm.config.public()

    return router
