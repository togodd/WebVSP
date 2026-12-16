"""Agent HTTP request schemas and validation helpers."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from httpx import URL, InvalidURL
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.reasoning import ThreadReasoningEffort, TurnReasoningEffort

# A decision is acknowledged quickly; the graph turn continues on a worker.
_APPROVAL_WAIT_SECONDS = 2.0


class SafeSettingsRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request):
            try:
                return await handler(request)
            except RequestValidationError as error:
                return JSONResponse(status_code=422, content={"detail": [
                    {key: item[key] for key in ("loc", "type", "msg")} for item in error.errors()
                ]})

        return safe_handler


def endpoint_url(raw: str) -> str:
    try:
        url = URL(raw.strip())
        if (url.scheme in {"http", "https"} and url.host and not url.userinfo
                and not url.query and not url.fragment):
            return str(url).rstrip("/")
    except InvalidURL:
        pass
    raise HTTPException(status_code=422, detail={"code": "INVALID_BASE_URL", "message": "请输入 HTTP 或 HTTPS 服务地址。"})


class ThreadCreate(BaseModel):
    project_id: str = Field(min_length=1)
    title: str = "新会话"


def _key_hint(key: str) -> str:
    """Last four characters only, so a stored key can be recognised, not reused."""
    return f"…{key[-4:]}" if len(key) >= 8 else ""


class SelectionIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(max_length=160)
    type: str = Field(max_length=80)
    dimensions: dict[str, float] = Field(default_factory=dict, max_length=16)


class BrowserContextIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model_revision: int = Field(ge=0)
    model_epoch: str | None = Field(default=None, max_length=128)
    values_revision: int = Field(ge=0)
    last_action: str | None = Field(default=None, max_length=240)
    geometry_count: int = Field(default=0, ge=0, le=10_000)
    length_unit: str = Field(default='native', max_length=16)
    active_selection: list[SelectionIn] = Field(default_factory=list, max_length=16)


class UiSelectionIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(max_length=160)
    type: str = Field(max_length=80)
    dimensions: dict[str, Annotated[float, Field(strict=True, allow_inf_nan=False)]] | None = Field(default=None, max_length=16)


FiniteScalar = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class UiSetIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    index: int = Field(ge=3, le=999)
    name: str = Field(max_length=80)
    member_count: int = Field(ge=0)


class UiFlightPointIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    alpha: FiniteScalar
    beta: FiniteScalar
    mach: FiniteScalar
    ld: FiniteScalar | None = None


class UiResultsIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(max_length=160)
    current: UiFlightPointIn | None = None
    best: UiFlightPointIn | None = None


class ManualGeomChangeIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=64)
    type: str = Field(max_length=32)


class ManualParmChangeIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    geom_id: str = Field(max_length=64)
    geom_name: str = Field(max_length=64)
    group: str = Field(max_length=48)
    parm: str = Field(min_length=1, max_length=64)
    old: FiniteScalar
    val: FiniteScalar


class ManualEditDiffIn(BaseModel):
    """Compact (< 500 B) incremental delta of manual FLTK / 3D viewport edits since the last turn."""
    model_config = ConfigDict(extra='forbid')
    from_rev: int = Field(ge=0)
    to_rev: int = Field(ge=0)
    added_geoms: list[ManualGeomChangeIn] | None = Field(default=None, max_length=6)
    removed_geoms: list[ManualGeomChangeIn] | None = Field(default=None, max_length=6)
    changed_parms: list[ManualParmChangeIn] | None = Field(default=None, max_length=12)
    truncated: int | None = Field(default=None, ge=1)

    @model_validator(mode='after')
    def bounded_diff_size(self):
        if len(self.model_dump_json(exclude_none=True).encode('utf-8')) > 500:
            raise ValueError('manual_edit_diff must be <= 500 UTF-8 bytes')
        return self


class PinnedParmIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    geom_id: str = Field(min_length=1, max_length=64)
    geom_name: str = Field(min_length=1, max_length=80)
    group: str = Field(default='', max_length=80)
    parm: str = Field(min_length=1, max_length=80)
    parm_id: str | None = Field(default=None, max_length=64)
    value: FiniteScalar
    unit: str | None = Field(default=None, max_length=24)


class UiActiveViewIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=24)
    ortho: bool
    dir: tuple[FiniteScalar, FiniteScalar, FiniteScalar]
    target: tuple[FiniteScalar, FiniteScalar, FiniteScalar]


class UiBlueprintsIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    active: bool
    views: list[str] = Field(default_factory=list, max_length=4)
    length_unit: Literal['m', 'ft', 'native'] | None = None
    consistency_ok: bool | None = None


class UiInstalledComponentIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    component_id: str = Field(max_length=64)
    geom_id: str = Field(max_length=64)
    geom_name: str = Field(max_length=64)
    parent_name: str | None = Field(default=None, max_length=64)
    airfoil: str | None = Field(default=None, max_length=48)
    summary: str | None = Field(default=None, max_length=120)


class UiContextIn(BaseModel):
    """Bounded, advisory context captured from the live workbench."""
    model_config = ConfigDict(extra='forbid')
    file_name: str | None = Field(default=None, max_length=160)
    selected_geometries: list[UiSelectionIn] = Field(default_factory=list, max_length=8)
    active_candidate_ref: str | None = Field(default=None, max_length=160)
    workspace_path: str | None = Field(default=None, min_length=7, max_length=512, pattern=r'^/work/')
    dirty: bool | None = None
    named_sets: list[UiSetIn] | None = Field(default=None, max_length=16)
    active_results: UiResultsIn | None = None
    manual_edit_diff: ManualEditDiffIn | None = None
    pinned_parms: list[PinnedParmIn] | None = Field(default=None, max_length=24)
    installed_components: list[UiInstalledComponentIn] | None = Field(default=None, max_length=12)
    active_view: UiActiveViewIn | None = None
    blueprints: UiBlueprintsIn | None = None

    @model_validator(mode='after')
    def serialized_size(self):
        encoded = self.model_dump_json(exclude_none=True).encode('utf-8')
        if self.workspace_path and ('\\' in self.workspace_path or '\0' in self.workspace_path or any(
            part in {'', '.', '..'} for part in self.workspace_path[6:].split('/')
        )):
            raise ValueError('workspace_path must be a canonical /work file path')
        if len(encoded) > 8192:
            raise ValueError('ui_context exceeds 8192 UTF-8 bytes')
        return self


class BrowserTargetIn(BaseModel):
    browser_session_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    ui_context: UiContextIn | None = None


class TurnIn(BrowserTargetIn):
    text: str = Field(min_length=1)
    client_message_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    attachment_ids: list[str] = Field(default_factory=list, max_length=8)
    browser_context: BrowserContextIn | None = None
    reasoning_effort: TurnReasoningEffort | None = None


class TaskBudgetIn(BaseModel):
    expected_version: int = Field(ge=1)
    analysis_limit: int = Field(ge=0, le=120)
    model_limit: int = Field(ge=0, le=500)
    python_limit: int | None = Field(default=None, ge=0, le=240)


class QuestionAnswerIn(BrowserTargetIn):
    selected: list[str] = Field(default_factory=list, max_length=8)
    custom: str | None = Field(default=None, max_length=4000)


class ApprovalIn(BaseModel):
    approved: bool
    scope: str = "once"  # once | thread | project
    reason: str | None = Field(default=None, max_length=1000)
    text: str | None = Field(default=None, min_length=1, max_length=1000)
    kind: Literal['preference', 'decision', 'assumption', 'fact'] | None = None
    ui_context: UiContextIn | None = None


class IngestIn(BaseModel):
    project_id: str
    collection: str = "default"
    path: str


class SearchIn(BaseModel):
    collection: str | None = None
    project_id: str
    query: str = Field(min_length=1)
    limit: int = 6


class SkillInstallIn(BaseModel):
    project_id: str
    path: str
    enable: bool = False


class ThreadUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    provider_id: str | None = Field(default=None, max_length=80)
    model_id: str | None = Field(default=None, max_length=120)
    reasoning_effort: ThreadReasoningEffort | None = None

    @model_validator(mode="after")
    def require_any_field(self):
        if (
            self.title is None
            and self.provider_id is None
            and self.model_id is None
            and self.reasoning_effort is None
        ):
            raise ValueError("At least one thread field must be updated")
        return self


class SkillActionIn(BaseModel):
    project_id: str
    name: str


class SkillCreateIn(BaseModel):
    project_id: str
    name: str = Field(min_length=2, max_length=64)
    description: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=512_000)
    auto_enable: bool = True


class SkillToggleIn(BaseModel):
    project_id: str
    enabled: bool


class AssetIn(BaseModel):
    project_id: str
    name: str
    artifact_id: str
    revision: int = 1
    parent_revision: int | None = None
    units: str = "m"


class AssetFromProjectIn(BaseModel):
    project_id: str
    name: str = ""


class ModelSwitchIn(BaseModel):
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None


def sanitize_headers(raw: dict[str, str] | None) -> dict[str, str]:
    if not raw:
        return {}
    if len(raw) > 16:
        raise HTTPException(
            status_code=422,
            detail={"code": "TOO_MANY_HEADERS", "message": "自定义请求头最多支持 16 条。"},
        )
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip()
        val = str(value).strip()
        if not name or any(ch in name for ch in "\r\n: \t") or any(ch in val for ch in "\r\n"):
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_HEADER", "message": f"无效的自定义请求头: {name!r}"},
            )
        if len(name) > 80 or len(val) > 1024:
            raise HTTPException(
                status_code=422,
                detail={"code": "HEADER_TOO_LONG", "message": f"自定义请求头超长: {name}"},
            )
        cleaned[name] = val
    return cleaned


ThinkingMode = Literal["auto", "disabled", "enabled"]
ThinkingProtocol = Literal["auto", "openai", "deepseek", "qwen"]
VisionMode = Literal["auto", "on", "off"]


class TestModelIn(BaseModel):
    reasoning_effort: TurnReasoningEffort | None = None
    prompt: str = "Reply with exactly: pong"
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    provider_id: str | None = Field(default=None, max_length=80)
    verify_tls: bool | None = None
    timeout_s: float | None = Field(default=None, ge=5.0, le=600.0)
    extra_headers: dict[str, str] | None = None
    thinking_mode: ThinkingMode | None = None
    thinking_protocol: ThinkingProtocol | None = None


class ProviderModelIn(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    label: str = Field(default="", max_length=120)
    context_window: int | None = Field(default=None, ge=8192, le=2_097_152)
    max_output_tokens: int | None = Field(default=None, ge=64, le=524_288)
    capabilities: list[Literal['chat', 'vision', 'reasoning', 'embedding', 'tools']] = Field(default_factory=list)
    vision: VisionMode | None = None
    enabled: bool = True
    context_window_manual: bool = False


class ProviderIn(BaseModel):
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=120)
    api_key: str | None = None
    clear_api_key: bool = False
    retry: str = "default"
    verify_tls: bool = True
    timeout_s: float | None = Field(default=None, ge=5.0, le=600.0)
    extra_headers: dict[str, str] = Field(default_factory=dict)
    thinking_mode: ThinkingMode = "auto"
    thinking_protocol: ThinkingProtocol = "auto"
    models: list[ProviderModelIn] = Field(default_factory=list)


class ProviderSelectIn(BaseModel):
    provider_id: str = Field(min_length=1, max_length=80)
    model_id: str = Field(min_length=1, max_length=120)


class MemoryIn(BaseModel):
    project_id: str
    kind: Literal["preference", "decision", "assumption", "rejected", "fact"] = "preference"
    text: str = Field(min_length=1, max_length=1000)
    auto_approve: bool = False


class NamedProviderIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    kind: Literal['openai_compat', 'ollama'] | None = None
    base_url: str = Field(min_length=1, max_length=500)
    api_key: str | None = Field(default=None, max_length=4096)
    clear_api_key: bool = False
    default_model: str = Field(default='', max_length=120)
    enabled: bool = True
    verify_tls: bool | None = None
    timeout_s: float | None = Field(default=None, ge=5.0, le=600.0)
    extra_headers: dict[str, str] | None = None
    thinking_mode: ThinkingMode | None = None
    thinking_protocol: ThinkingProtocol | None = None
    models: list[ProviderModelIn] | None = Field(default=None, max_length=4000)
    activate: bool = False


class FetchModelsIn(BaseModel):
    provider_id: str | None = Field(default=None, max_length=80)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=4096)
    clear_api_key: bool = False
    verify_tls: bool | None = None
    extra_headers: dict[str, str] | None = None


class EmbedderIn(BaseModel):
    mode: Literal['openai_compat', 'ollama', 'lexical']
    base_url: str = Field(default='', max_length=500)
    api_key: str | None = Field(default=None, max_length=4096)
    reuse_provider_id: str | None = Field(default=None, max_length=80)
    model: str = Field(default='', max_length=120)
    dim: int | None = Field(default=None, ge=1, le=16384)


class PermissionPolicyIn(BaseModel):
    project_id: str = Field(min_length=1)
    readonly_compute: Literal['allow', 'ask', 'deny'] = 'allow'
    isolated_modeling: Literal['allow', 'ask'] = 'allow'
    workspace_write: Literal['allow', 'ask', 'deny'] = 'ask'
    live_model_edit: Literal['allow', 'ask', 'deny'] = 'ask'
