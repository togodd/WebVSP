"""Agent provider endpoints."""

from __future__ import annotations
from typing import Any
from fastapi import APIRouter, HTTPException, Request

from app.agent3.routes.schemas import ModelSwitchIn, TestModelIn, ProviderIn, _key_hint
from app.agent3.routes.context import ctx
from app.models.reasoning import configured_reasoning_effort


def build_router() -> APIRouter:
    router = APIRouter()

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
        key = (body.api_key or "").strip() or current.api_key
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
        from app.models.client import ChatClient, LLMConfig

        updated = LLMConfig(
            base_url=body.base_url.rstrip("/"),
            api_key=key,
            model=body.model,
            session=current.session,
            timeout_s=current.timeout_s,
        )
        store.save_provider(updated.base_url, key, body.model, body.retry, models)
        state.llm.config = updated  # type: ignore[misc]
        state.llm = ChatClient(updated, recorder=state._record_model_call)
        state.a3retry = body.retry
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
        state, _ = ctx(request)
        import time

        import httpx

        from app.models.client import ChatClient, LLMConfig, LLMError, _proxy_for
        from app.models.provider_failure import ProviderFailure

        current = state.llm.config
        base_url = (body.base_url or current.base_url).rstrip("/")
        model = body.model or current.model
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
            else (body.api_key or "").strip() or current.api_key
        )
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
            via_proxy = bool(_proxy_for(httpx.URL(base_url).host))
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
            raise HTTPException(status_code=502, detail=failure.public()) from error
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
        base_url = (body.base_url or current.base_url).rstrip("/")
        key = body.api_key or current.api_key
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
        store.save_provider(base_url, key, model, saved["retry"], models)
        from app.models.client import ChatClient, LLMConfig

        updated = LLMConfig(
            base_url=base_url,
            api_key=key,
            model=model,
            session=current.session,
            timeout_s=current.timeout_s,
        )
        state.llm.config = updated  # type: ignore[misc]
        state.llm = ChatClient(updated, recorder=state._record_model_call)
        return state.llm.config.public()

    return router
