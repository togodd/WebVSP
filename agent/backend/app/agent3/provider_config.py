"""Single source of truth for intranet provider/model metadata, budgets, and config resolution."""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from typing import Any

from app.config import context_window_limit, llm_timeout_s_env
from app.models.capabilities import infer_model_capabilities
from app.models.client import (
    LLMConfig,
    normalize_thinking_protocol,
    supported_reasoning_efforts,
)
from app.models.reasoning import configured_output_token_limit

DEFAULT_CONTEXT_WINDOW = 131_072
MIN_CONTEXT_WINDOW = 8_192
MAX_CONTEXT_WINDOW = 2_097_152
MIN_INPUT_HEADROOM = 2_048
MIN_OUTPUT_LIMIT = 512
IMPORTED_PROVIDER_SENTINEL = "__imported__"
DELETED_PROVIDER_SENTINEL = "__deleted__"
ENV_PROVIDER_ID = "env_gateway"
FIXED_PROVIDER_ID = "fixed_env"
VALID_CAPABILITIES = frozenset({"chat", "tools", "vision", "reasoning", "embedding"})
VALID_VISION_MODES = frozenset({"auto", "on", "off"})


def env_connection_uid(base_url: str) -> str:
    """Deterministic connection identity for env/fixed endpoints (changes when base_url changes)."""
    norm = (base_url or "").strip().rstrip("/")
    if not norm:
        return ""
    return f"env:{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]}"


class ModelBindingError(RuntimeError):
    """Raised when a thread or paused run references a missing, disabled, or changed gateway."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ContextBudget:
    context_window: int
    output_limit: int | None
    output_reserve: int
    effective_input_budget: int
    level1_fold_threshold: int
    level2_compact_threshold: int
    force_compact_threshold: int


def clamp_context_window(value: Any, *, fallback: int | None = None) -> int:
    default_val = fallback if fallback is not None else DEFAULT_CONTEXT_WINDOW
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default_val
    return max(MIN_CONTEXT_WINDOW, min(MAX_CONTEXT_WINDOW, parsed))


def parse_optional_positive_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def resolve_context_budget(
    context_window: int | None,
    max_output_tokens: int | None = None,
) -> ContextBudget:
    """Guarantee `final_estimated_input + actual_request_output_limit <= context_window`."""
    fallback = context_window_limit()
    window = clamp_context_window(context_window if context_window else fallback, fallback=fallback)
    env_output_limit, _ = configured_output_token_limit()
    explicit_out = parse_optional_positive_int(max_output_tokens)
    if explicit_out is None:
        explicit_out = env_output_limit

    if explicit_out is not None:
        max_allowed_output = max(MIN_OUTPUT_LIMIT, window - MIN_INPUT_HEADROOM)
        clamped_out = min(explicit_out, max_allowed_output)
        output_limit: int | None = clamped_out
        output_reserve = clamped_out
        effective_input = max(MIN_INPUT_HEADROOM, window - clamped_out)
    else:
        output_limit = None
        output_reserve = min(4_096, max(1_024, window // 4))
        effective_input = max(MIN_INPUT_HEADROOM, window - output_reserve)

    return ContextBudget(
        context_window=window,
        output_limit=output_limit,
        output_reserve=output_reserve,
        effective_input_budget=effective_input,
        level1_fold_threshold=max(1_024, int(effective_input * 0.55)),
        level2_compact_threshold=max(1_536, int(effective_input * 0.65)),
        force_compact_threshold=max(1_792, int(effective_input * 0.75)),
    )


def parse_headers_json(raw: Any) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


def normalize_model_entry(raw: dict[str, Any], *, thinking_protocol: str = "auto") -> dict[str, Any]:
    model_id = str(raw.get("id") or raw.get("model_id") or "").strip()
    label = str(raw.get("label") or model_id).strip() or model_id
    ctx = clamp_context_window(raw.get("context_window"), fallback=DEFAULT_CONTEXT_WINDOW)
    max_out = parse_optional_positive_int(raw.get("max_output_tokens"))
    raw_caps = raw.get("capabilities")
    if isinstance(raw_caps, list) and raw_caps:
        caps = [str(c) for c in raw_caps if str(c) in VALID_CAPABILITIES]
    else:
        caps = infer_model_capabilities(model_id)
    if not caps:
        caps = infer_model_capabilities(model_id)
    vision = str(raw.get("vision") or "auto").strip().lower()
    if vision not in VALID_VISION_MODES:
        vision = "auto"
    enabled = bool(raw.get("enabled", True))
    manual = bool(raw.get("context_window_manual", False))
    return {
        "id": model_id,
        "label": label,
        "context_window": ctx,
        "max_output_tokens": max_out,
        "capabilities": caps,
        "vision": vision,
        "enabled": enabled,
        "context_window_manual": manual,
        "supported_reasoning_efforts": supported_reasoning_efforts(model_id, thinking_protocol),
    }


def parse_models_json(raw: Any, *, thinking_protocol: str = "auto") -> list[dict[str, Any]]:
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            items = loaded if isinstance(loaded, list) else []
        except ValueError:
            items = []
    else:
        items = []
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        norm = normalize_model_entry(entry, thinking_protocol=thinking_protocol)
        if not norm["id"] or norm["id"] in seen:
            continue
        seen.add(norm["id"])
        out.append(norm)
    return out


def extract_fetched_context_window(item: dict[str, Any]) -> int | None:
    """Parse context length advertised by vLLM / SGLang / LiteLLM / OpenAI-compatible /models."""
    for key in ("max_model_len", "context_length", "context_window", "max_position_embeddings", "n_ctx"):
        val = item.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= MIN_CONTEXT_WINDOW:
            return clamp_context_window(int(val))
    meta = item.get("meta") or item.get("metadata") or item.get("model_info")
    if isinstance(meta, dict):
        for key in ("max_model_len", "context_length", "context_window", "max_input_tokens"):
            val = meta.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= MIN_CONTEXT_WINDOW:
                return clamp_context_window(int(val))
    return None


def merge_fetched_models(
    existing: list[dict[str, Any]],
    fetched: list[dict[str, Any]],
    *,
    thinking_protocol: str = "auto",
) -> list[dict[str, Any]]:
    """Merge newly fetched /models entries while preserving every user-edited field."""
    existing_by_id = {
        m["id"]: normalize_model_entry(m, thinking_protocol=thinking_protocol)
        for m in existing
        if isinstance(m, dict) and str(m.get("id") or "").strip()
    }
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()

    for raw in fetched:
        mid = str(raw.get("id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        fetched_ctx = parse_optional_positive_int(raw.get("context_window"))
        prev = existing_by_id.get(mid)
        if prev is not None:
            ctx = prev["context_window"]
            if not prev.get("context_window_manual") and fetched_ctx is not None and ctx == DEFAULT_CONTEXT_WINDOW:
                ctx = clamp_context_window(fetched_ctx)
            merged.append(
                normalize_model_entry(
                    {
                        **prev,
                        "context_window": ctx,
                    },
                    thinking_protocol=thinking_protocol,
                )
            )
        else:
            merged.append(
                normalize_model_entry(
                    {
                        "id": mid,
                        "label": raw.get("label") or mid,
                        "context_window": fetched_ctx if fetched_ctx is not None else DEFAULT_CONTEXT_WINDOW,
                        "max_output_tokens": None,
                        "capabilities": raw.get("capabilities") or infer_model_capabilities(mid),
                        "vision": "auto",
                        "enabled": True,
                        "context_window_manual": False,
                    },
                    thinking_protocol=thinking_protocol,
                )
            )

    # Preserve manually added models that weren't returned by /models.
    for mid, prev in existing_by_id.items():
        if mid not in seen:
            merged.append(prev)
    return merged


def _find_model_meta(row: dict[str, Any], model_id: str) -> dict[str, Any] | None:
    proto = normalize_thinking_protocol(row.get("thinking_protocol"))
    for item in parse_models_json(row.get("models_json"), thinking_protocol=proto):
        if item["id"] == model_id:
            return item
    return None


def llm_config_from_provider_row(
    row: dict[str, Any],
    *,
    model_id: str | None = None,
    session: str = "",
    default_timeout_s: float | None = None,
) -> LLMConfig:
    chosen_model = (model_id or row.get("default_model") or "").strip()
    proto = normalize_thinking_protocol(row.get("thinking_protocol"))
    meta = _find_model_meta(row, chosen_model) if chosen_model else None
    ctx = (
        clamp_context_window(meta["context_window"])
        if meta is not None
        else DEFAULT_CONTEXT_WINDOW
    )
    max_out = meta.get("max_output_tokens") if meta is not None else None
    vision = meta.get("vision", "auto") if meta is not None else "auto"
    headers = tuple(sorted(parse_headers_json(row.get("extra_headers_json")).items()))
    raw_timeout = row.get("timeout_s")
    timeout_val = (
        float(raw_timeout)
        if raw_timeout is not None
        else (default_timeout_s if default_timeout_s is not None else llm_timeout_s_env())
    )
    return LLMConfig(
        base_url=str(row.get("base_url") or "").rstrip("/"),
        api_key=str(row.get("api_key") or ""),
        model=chosen_model,
        session=session or f"webvsp-{uuid.uuid4().hex[:12]}",
        timeout_s=timeout_val,
        verify_tls=bool(row.get("verify_tls", 1)),
        extra_headers=headers,
        allow_empty_key=True,
        thinking_mode=str(row.get("thinking_mode") or "auto"),
        thinking_protocol=proto,
        context_window=ctx,
        max_output_tokens=max_out,
        vision=vision,
        provider_id=str(row.get("id") or "") or None,
        connection_uid=str(row.get("connection_uid") or ""),
    )


def validate_provider_model(
    row: dict[str, Any] | None,
    model_id: str,
    *,
    subject: str = "当前会话",
) -> tuple[str | None, str | None]:
    """Single source of truth checking whether `(provider_row, model_id)` is enabled and still exists."""
    target_model = (model_id or "").strip()
    if row is None or not bool(row.get("enabled", 1)) or not str(row.get("base_url") or "").strip():
        return (
            "MODEL_BINDING_UNAVAILABLE",
            f"{subject}绑定的内网网关已被删除或停用，请先停止旧任务或在底栏重新选择模型。",
        )
    if not target_model:
        return (
            "MODEL_BINDING_UNAVAILABLE",
            f"{subject}未指定可用模型，请在底栏重新选择模型。",
        )
    proto = normalize_thinking_protocol(row.get("thinking_protocol"))
    models = parse_models_json(row.get("models_json"), thinking_protocol=proto)
    meta = next((m for m in models if m["id"] == target_model), None)
    if meta is not None:
        if not meta.get("enabled", True):
            return (
                "MODEL_BINDING_UNAVAILABLE",
                f"模型 {target_model} 已被停用，请在底栏重新选择模型。",
            )
        return None, None
    # Model is absent from `models_json`: reject whenever the gateway has an explicit model list
    # or its `default_model` does not match (covers both partial and last-model deletion).
    if models or str(row.get("default_model") or "").strip() != target_model:
        return (
            "MODEL_BINDING_UNAVAILABLE",
            f"模型 {target_model} 已从网关中移除，请在底栏重新选择模型。",
        )
    return None, None


def resolve_active_default_config(
    store: Any,
    env_config: LLMConfig,
    *,
    fixed: bool = False,
) -> tuple[LLMConfig, str | None, str]:
    """Unified startup & default resolver reading live `a3_providers` as SSOT.

    - In fixed deployment mode (`fixed=True`), returns `env_config` with canonical
      `FIXED_PROVIDER_ID` and deterministic `env_connection_uid(base_url)`.
    - In non-fixed mode, if the DB is empty (`a3_providers` and `a3_provider` empty)
      and `env_config` is configured, materializes `ENV_PROVIDER_ID` into `a3_providers`
      so threads, PATCH, and settings all share one persistent identity.

    Returns `(config, active_provider_id, retry_policy)`.
    """
    unconfigured = replace(
        env_config,
        base_url="",
        api_key="",
        model="",
        allow_empty_key=False,
        provider_id=None,
        connection_uid="",
    )

    if fixed:
        if not env_config.configured:
            return unconfigured, None, "default"
        pid = env_config.provider_id or FIXED_PROVIDER_ID
        uid = env_config.connection_uid or env_connection_uid(env_config.base_url)
        return replace(env_config, provider_id=pid, connection_uid=uid), pid, "default"

    pointer = store.provider_settings()
    if pointer:
        retry = str(pointer.get("retry") or "default")
        active_pid = pointer.get("active_provider_id")
        if active_pid:
            row = store.get_provider(active_pid)
            chosen_model = (pointer.get("model") or (row.get("default_model") if row else "") or "").strip()
            err_code, _ = validate_provider_model(row, chosen_model, subject="全局默认")
            if err_code is None and row is not None:
                cfg = llm_config_from_provider_row(
                    row,
                    model_id=chosen_model,
                    session=env_config.session,
                    default_timeout_s=env_config.timeout_s,
                )
                return cfg, active_pid, retry
            # Active pointer references a deleted/disabled gateway or deleted/disabled model:
            # NEVER fall back to stale a3_provider columns.
            return unconfigured, None, retry
        # Legacy DB with only a3_provider (no active_provider_id): materialize once into a3_providers.
        if pointer.get("base_url") and pointer.get("model"):
            legacy_id = "legacy_gateway"
            legacy_models = [
                {"id": item["model_id"], "label": item["label"]}
                for item in pointer.get("models", [])
            ] or [{"id": pointer["model"], "label": pointer["model"]}]
            row = store.save_named_provider(
                legacy_id,
                "已保存网关",
                "openai_compat",
                str(pointer["base_url"]).rstrip("/"),
                str(pointer.get("api_key") or ""),
                str(pointer["model"]),
                True,
                legacy_models,
                activate_retry=retry,
                verify_tls=bool(pointer.get("verify_tls", True)),
                timeout_s=pointer.get("timeout_s"),
                extra_headers=pointer.get("extra_headers") or {},
                thinking_mode=str(pointer.get("thinking_mode") or "auto"),
                thinking_protocol=normalize_thinking_protocol(pointer.get("thinking_protocol")),
            )
            cfg = llm_config_from_provider_row(
                row,
                model_id=str(pointer["model"]),
                session=env_config.session,
                default_timeout_s=env_config.timeout_s,
            )
            return cfg, legacy_id, retry

    # No active pointer in DB: only bootstrap from env vars when DB has zero gateways.
    if not store.list_providers() and env_config.configured:
        env_id = env_config.provider_id or ENV_PROVIDER_ID
        row = store.save_named_provider(
            env_id,
            "环境变量网关",
            "openai_compat",
            env_config.base_url.rstrip("/"),
            env_config.api_key,
            env_config.model,
            True,
            [
                {
                    "id": env_config.model,
                    "label": env_config.model,
                    "context_window": env_config.context_window,
                    "max_output_tokens": env_config.max_output_tokens,
                    "vision": env_config.vision,
                    "enabled": True,
                }
            ],
            activate_retry="default",
            verify_tls=env_config.verify_tls,
            timeout_s=env_config.timeout_s,
            extra_headers=dict(env_config.extra_headers),
            thinking_mode=env_config.thinking_mode,
            thinking_protocol=normalize_thinking_protocol(env_config.thinking_protocol),
        )
        cfg = llm_config_from_provider_row(
            row,
            model_id=env_config.model,
            session=env_config.session,
            default_timeout_s=env_config.timeout_s,
        )
        return cfg, env_id, "default"

    return unconfigured, None, "default"


def resolve_thread_binding(
    state: Any,
    store: Any,
    thread: Any,
    *,
    provider_lookup: Any = None,
    active_default_lookup: Any = None,
) -> tuple[LLMConfig | None, str | None, str | None]:
    """Resolve `(config, error_code, error_message)` for a thread without silent fallback.

    Rules:
    - Cross-environment imported threads (`provider_id == '__imported__'`) ALWAYS require
      explicit local confirmation, including in fixed deployment mode.
    - Fixed deployment uses `state.llm.config` with canonical `FIXED_PROVIDER_ID`.
    - Deleted-gateway threads (`provider_id == '__deleted__'`) stay invalidated even if a new gateway reuses an ID.
    - Threads with explicit `(provider_id, model_id)` resolve strictly via `validate_provider_model`.
    - Unbound threads (`provider_id is None and model_id is None`) resolve global default (and are latched on first turn).
    """
    t_pid = getattr(thread, "provider_id", None) if thread is not None else None
    t_mid = getattr(thread, "model_id", None) if thread is not None else None
    fixed = getattr(state, "a3provider_fixed", False)

    if t_pid == IMPORTED_PROVIDER_SENTINEL:
        msg = (
            "该会话来自跨环境导入，请先确认使用当前部署的固定模型后再继续。"
            if fixed
            else "该会话来自跨环境导入，请先在底栏选择本机模型后再继续。"
        )
        return None, "MODEL_BINDING_IMPORTED", msg

    if fixed:
        cfg = state.llm.config
        if not cfg.configured:
            return None, "NO_MODEL_CONFIGURED", "尚未配置可用模型，请先在设置中新增内网模型网关。"
        pid = cfg.provider_id or FIXED_PROVIDER_ID
        uid = cfg.connection_uid or env_connection_uid(cfg.base_url)
        if cfg.provider_id != pid or cfg.connection_uid != uid:
            cfg = replace(cfg, provider_id=pid, connection_uid=uid)
        return cfg, None, None

    if t_pid == DELETED_PROVIDER_SENTINEL:
        return None, "MODEL_BINDING_UNAVAILABLE", "当前会话原绑定的内网网关已被删除，请在底栏重新选择模型。"

    if t_pid or t_mid:
        if not t_pid or not t_mid:
            return None, "MODEL_BINDING_UNAVAILABLE", "当前会话的模型绑定不完整，请在底栏重新选择模型。"
        row = provider_lookup(t_pid) if provider_lookup is not None else store.get_provider(t_pid)
        err_code, err_msg = validate_provider_model(row, t_mid, subject="当前会话")
        if err_code is not None:
            return None, err_code, err_msg
        assert row is not None
        cfg = llm_config_from_provider_row(
            row,
            model_id=t_mid,
            session=state.llm.config.session,
            default_timeout_s=state.llm.config.timeout_s,
        )
        return cfg, None, None

    # Unbound (legacy pre-migration thread or empty thread created before any model was configured):
    # Resolve the live global active default from SQLite (using the caller's transaction lookup
    # when inside `BEGIN IMMEDIATE`) so a concurrent DELETE/edit can NEVER leak a stale in-memory
    # `state.llm.config` into a thread binding.
    pointer = (
        active_default_lookup()
        if active_default_lookup is not None
        else store.provider_settings()
    )
    active_pid = str((pointer or {}).get("active_provider_id") or "").strip() if pointer else ""
    if active_pid:
        row = provider_lookup(active_pid) if provider_lookup is not None else store.get_provider(active_pid)
        chosen_model = str(
            (pointer or {}).get("model") or (row.get("default_model") if row else "") or ""
        ).strip()
        err_code, _ = validate_provider_model(row, chosen_model, subject="全局默认")
        if err_code is None and row is not None:
            cfg = llm_config_from_provider_row(
                row,
                model_id=chosen_model,
                session=state.llm.config.session,
                default_timeout_s=state.llm.config.timeout_s,
            )
            return cfg, None, None
    return None, "NO_MODEL_CONFIGURED", "尚未配置内网模型，请先打开「设置 → 模型」添加网关并选择模型。"


def build_run_llm_snapshot(config: LLMConfig, *, reasoning_effort: str = "default") -> dict[str, Any]:
    """Serialize frozen non-secret execution config for `a3_runs.llm_snapshot_json`.

    NEVER stores `api_key` or `extra_headers`.
    """
    return {
        "provider_id": config.provider_id,
        "connection_uid": config.connection_uid,
        "base_url": config.base_url,
        "model": config.model,
        "context_window": config.context_window,
        "max_output_tokens": config.max_output_tokens,
        "vision": config.vision,
        "reasoning_effort": reasoning_effort or "default",
        "thinking_protocol": config.thinking_protocol,
        "thinking_mode": config.thinking_mode,
        "timeout_s": config.timeout_s,
        "verify_tls": config.verify_tls,
    }


def sanitize_run_snapshot_for_export(raw_snapshot: Any) -> str | None:
    """Strip environment-specific endpoints/IDs before exporting a `.webvsp` project bundle."""
    if not raw_snapshot:
        return None
    if isinstance(raw_snapshot, str):
        try:
            data = json.loads(raw_snapshot)
        except ValueError:
            return None
    elif isinstance(raw_snapshot, dict):
        data = raw_snapshot
    else:
        return None
    if not isinstance(data, dict):
        return None
    return json.dumps(
        {
            "model": data.get("model") or "",
            "context_window": data.get("context_window") or DEFAULT_CONTEXT_WINDOW,
            "reasoning_effort": data.get("reasoning_effort") or "default",
        },
        ensure_ascii=False,
    )


def resolve_run_llm_config(
    state: Any,
    store: Any,
    run: Any,
    thread: Any,
) -> tuple[LLMConfig | None, str, str | None, str | None]:
    """Resolve frozen Run config for execution, approval/question resume, and memory extraction.

    Returns `(config, reasoning_effort, error_code, error_message)`.
    Validates `connection_uid` before reading live credentials so a changed endpoint
    cannot pair an old base_url with rotated credentials.
    """
    raw_snap = getattr(run, "llm_snapshot", None) if run is not None else None
    if isinstance(raw_snap, str) and raw_snap.strip():
        try:
            snap = json.loads(raw_snap)
        except ValueError:
            snap = None
    elif isinstance(raw_snap, dict):
        snap = raw_snap
    else:
        snap = None

    if not snap or not isinstance(snap, dict) or not snap.get("base_url"):
        # Legacy waiting run created before snapshots existed: fall back once to thread binding.
        cfg, err_code, err_msg = resolve_thread_binding(state, store, thread)
        effort = (getattr(thread, "reasoning_effort", None) or "default") if thread is not None else "default"
        return cfg, effort, err_code, err_msg

    snap_pid = snap.get("provider_id")
    snap_uid = str(snap.get("connection_uid") or "")
    snap_url = str(snap.get("base_url") or "").rstrip("/")
    snap_model = str(snap.get("model") or "").strip()
    snap_effort = str(snap.get("reasoning_effort") or "default")

    if getattr(state, "a3provider_fixed", False):
        cur = state.llm.config
        if not cur.configured:
            return None, snap_effort, "NO_MODEL_CONFIGURED", "尚未配置可用模型。"
        cur_url = cur.base_url.rstrip("/")
        cur_uid = cur.connection_uid or env_connection_uid(cur_url)
        cur_model = cur.model.strip()
        if (snap_url and cur_url != snap_url) or (snap_uid and cur_uid and snap_uid != cur_uid):
            return (
                None,
                snap_effort,
                "MODEL_BINDING_CHANGED",
                "当前部署的固定网关地址已变更，为避免凭据错配已中止恢复；请停止旧任务后重新发起。",
            )
        if snap_model and cur_model != snap_model:
            return (
                None,
                snap_effort,
                "MODEL_BINDING_CHANGED",
                f"当前部署的固定模型已变更为 {cur_model}（原任务为 {snap_model}），请停止旧任务后重新发起。",
            )
        cfg = LLMConfig(
            base_url=cur_url,
            api_key=cur.api_key,
            model=cur_model,
            session=cur.session,
            timeout_s=float(snap.get("timeout_s") or cur.timeout_s),
            verify_tls=bool(snap.get("verify_tls", cur.verify_tls)),
            extra_headers=cur.extra_headers,
            allow_empty_key=cur.allow_empty_key,
            thinking_mode=str(snap.get("thinking_mode") or cur.thinking_mode),
            thinking_protocol=normalize_thinking_protocol(snap.get("thinking_protocol") or cur.thinking_protocol),
            context_window=clamp_context_window(snap.get("context_window") or cur.context_window),
            max_output_tokens=parse_optional_positive_int(snap.get("max_output_tokens")),
            vision=str(snap.get("vision") or cur.vision),
            provider_id=cur.provider_id or FIXED_PROVIDER_ID,
            connection_uid=cur_uid,
        )
        return cfg, snap_effort, None, None

    api_key = ""
    extra_headers: tuple[tuple[str, str], ...] = ()
    if snap_pid:
        row = store.get_provider(snap_pid)
        if row is None or not bool(row.get("enabled", 1)):
            return (
                None,
                snap_effort,
                "MODEL_BINDING_UNAVAILABLE",
                "本次任务绑定的网关已被删除或停用，请先停止旧任务并重新选择模型。",
            )
        row_uid = str(row.get("connection_uid") or "")
        row_url = str(row.get("base_url") or "").rstrip("/")
        if (snap_uid and row_uid and snap_uid != row_uid) or row_url != snap_url:
            return (
                None,
                snap_effort,
                "MODEL_BINDING_CHANGED",
                "本次任务绑定的网关地址已变更，为避免凭据错配已中止恢复；请停止旧任务后重新发起。",
            )
        err_code, err_msg = validate_provider_model(row, snap_model, subject="本次任务")
        if err_code is not None:
            return None, snap_effort, err_code, err_msg
        api_key = str(row.get("api_key") or "")
        extra_headers = tuple(sorted(parse_headers_json(row.get("extra_headers_json")).items()))
    else:
        cur = state.llm.config
        if cur.base_url.rstrip("/") == snap_url:
            api_key = cur.api_key
            extra_headers = cur.extra_headers

    cfg = LLMConfig(
        base_url=snap_url,
        api_key=api_key,
        model=snap_model,
        session=state.llm.config.session,
        timeout_s=float(snap.get("timeout_s") or state.llm.config.timeout_s),
        verify_tls=bool(snap.get("verify_tls", True)),
        extra_headers=extra_headers,
        allow_empty_key=True,
        thinking_mode=str(snap.get("thinking_mode") or "auto"),
        thinking_protocol=normalize_thinking_protocol(snap.get("thinking_protocol")),
        context_window=clamp_context_window(snap.get("context_window")),
        max_output_tokens=parse_optional_positive_int(snap.get("max_output_tokens")),
        vision=str(snap.get("vision") or "auto"),
        provider_id=snap_pid,
        connection_uid=snap_uid,
    )
    return cfg, snap_effort, None, None
