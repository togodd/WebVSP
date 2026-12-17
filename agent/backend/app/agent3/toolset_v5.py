"""Clean single-layer atomic toolset (v5): 8 orthogonal primitives, zero dual-layer facades.

Tools:
  1. vsp_inspect  — Read a frozen candidate snapshot (geometries, sets, parameters, unit evidence)
  2. inspect_live — Read the live native model without creating a snapshot
  3. run_python   — Execute Python (`openvsp`/`vspkit` on Native/WASM OR `aerolib` physics+ledger on backend)
  4. vsp_analyze  — Parallel multi-modal native OpenVSP solver across all NativeAnalysisName modalities
  5. vsp_render   — Native orthographic/detail/xray/section/custom PNG views + deterministic mesh audits
  6. fs_read      — Paginated line-numbered reads & directory listing over /work, /knowledge, /skills, /docs/api
  7. fs_write     — Workspace CRUD, deterministic edits, candidate save, model open & live apply
  8. ask_user     — Human clarification when critical requirements are ambiguous
"""
from __future__ import annotations

import copy
import json
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.agent3.design.analysis_options import AnalyzeInput, FlowSpec, ReferenceSpec
from app.agent3.design.analysis_tool import execute as run_native_analysis
from app.agent3.design.common import Number, ScopeError, _failure
from app.agent3.design.inspection import model_unit_evidence
from app.agent3.design.limits import _BASE_TYPE
from app.agent3.design.operation_schemas import Snapshot
from app.agent3.design.python_tool import PythonInput
from app.agent3.design.python_tool import execute as run_vsp_python
from app.agent3.design.render_tool import RenderInput
from app.agent3.design.render_tool import execute as run_vsp_render
from app.agent3.design.request_schemas import InspectCandidate
from app.agent3.design.tools import DesignTools
from app.agent3.engineering_python import detect_python_runtime, run_engineering_python
from app.agent3.fs_tools import (
    FsReadInput,
    FsWriteInput,
    _normalize_rel_work,
    _resolve_server_path,
    execute_fs_read,
    execute_fs_write,
    read_work_text,
    server_work_root,
)
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError
from app.primitives import CadExportFormat, NativeAnalysisName


class LiveRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    geometry: str | None = Field(default=None, min_length=1, max_length=512, description="Optional unique geometry name or ID to inspect parameters for.")
    parameter_names: list[str] | None = Field(default=None, max_length=48, description="Optional parameter names to filter when geometry is specified.")
    version: str | None = Field(default=None, description="Optional optimistic-concurrency token returned by a prior inspect_live call; omit on the first read.")


class RunPythonInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, min_length=1, max_length=64_000, description="Inline Python code to execute.")
    script_path: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        description="Workspace '/work/.../*.py' script path to execute.",
    )
    runtime: Literal["auto", "vsp", "engineering"] = Field(
        default="auto",
        description="'auto' routes openvsp/vspkit scripts to Native/WASM OpenVSP, and aerolib/numerical scripts to backend Python.",
    )
    snapshot_ref: str = Field(
        default="blank",
        min_length=1,
        max_length=4096,
        description="For vsp runtime: 'blank', 'live', '/work/<file>.vsp3', or an existing snapshot/candidate ref.",
    )
    render: Literal["ortho_4view", "detail_4view", "xray", "section_sheet", "blueprint_overlay"] | None = Field(
        default=None,
        description="Optional immediate post-build render preset (vsp runtime only).",
    )
    render_options: dict[str, Any] | None = Field(
        default=None,
        description="Optional extra vsp_render options (style, exclude_geoms, highlight_geoms, area_ruling_ref, audit_level, show_xsecs, show_feature_lines, tile).",
    )
    label: str | None = Field(default=None, min_length=1, max_length=120)
    decision_note: str | None = Field(default=None, max_length=400)
    max_solver_launches: int = Field(default=0, ge=0, le=40)
    params_path: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        description="Optional read-only '/work/.../*.json' sizing file injected as `PARAMS` dict (vsp runtime).",
    )

    @model_validator(mode="after")
    def _exactly_one_source(self) -> RunPythonInput:
        if bool(self.code) == bool(self.script_path):
            raise ValueError("Provide either `code` OR `script_path` (not both, not neither).")
        if self.script_path is not None:
            _normalize_rel_work(self.script_path, allow_root=False)
        if self.params_path is not None:
            _normalize_rel_work(self.params_path, allow_root=False)
        return self


class AnalyzeV5Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_ref: str = Field(
        min_length=1,
        max_length=4096,
        description="Frozen snapshot/candidate ref, '/work/<file>.vsp3', or 'live' to freeze the current model.",
    )
    analyses: list[NativeAnalysisName] | None = Field(
        default=None,
        min_length=1,
        max_length=6,
        description="One or more native OpenVSP analyses to run in parallel on one frozen snapshot.",
    )
    flow: FlowSpec | None = Field(
        default=None,
        description="Shared flight condition (SI units).",
    )
    reference: ReferenceSpec | None = Field(
        default=None,
        description="Shared reference dimensions, CG, and integer geometry sets.",
    )
    options: dict[str, Any] | None = Field(
        default=None,
        description="Optional NativeOptions overrides (settings, inputs, trim, cp_slices, flight_grid, stability_mode, fea_structure_id, export_format, etc.).",
    )
    batch_options: dict[str, dict[str, Any]] | None = Field(
        default=None,
        max_length=6,
        description="Optional per-analysis NativeOptions overrides keyed by analysis name.",
    )
    export_format: CadExportFormat | None = Field(
        default=None,
        description="CAD export format (e.g. 'step', 'stl', 'iges'); implies analyses=['export_cad'] if omitted.",
    )
    polar_path: str | None = Field(default=None, max_length=1024, description="Optional '/work/.../*.polar' file to import.")

    @model_validator(mode="after")
    def _has_work(self) -> AnalyzeV5Input:
        opt_analysis = (self.options or {}).get("analysis") if isinstance(self.options, dict) else None
        if self.export_format:
            if not self.analyses and not opt_analysis:
                self.analyses = ["export_cad"]
            elif self.analyses and "export_cad" not in self.analyses:
                if len(self.analyses) >= 6:
                    raise ValueError("Cannot add 'export_cad' for export_format when 6 analyses are already specified.")
                self.analyses = [*self.analyses, "export_cad"]
        if not self.analyses and not self.options and not self.polar_path:
            raise ValueError("Provide at least one of `analyses`, `export_format`, `options`, or `polar_path`.")
        return self


class RenderV5Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_ref: str = Field(
        min_length=1,
        max_length=4096,
        description="Frozen snapshot/candidate ref, '/work/<file>.vsp3', or 'live' to freeze current model.",
    )
    view_preset: Literal["ortho_4view", "detail_4view", "xray", "section_sheet", "blueprint_overlay"] = Field(
        default="ortho_4view",
    )
    style: Literal["shaded", "shaded_wireframe", "xray", "silhouette"] | None = None
    silhouette_view: Literal["top_ortho", "side_ortho", "front_ortho"] | None = None
    camera: dict[str, Number] | None = Field(
        default=None,
        description="Optional custom camera angles: {azimuth_deg, elevation_deg, roll_deg?}.",
    )
    highlight_geoms: list[str] | None = Field(default=None, max_length=16)
    exclude_geoms: list[str] | None = Field(default=None, max_length=16)
    focus_geoms: list[str] | None = Field(default=None, max_length=12)
    audit_level: Literal["fast", "detailed"] | None = None
    length_unit: Literal["m", "ft", "native"] = "m"
    cg: list[Number] | None = Field(default=None, min_length=3, max_length=3, description="Optional [x, y, z] CG marker.")
    neutral_point: list[Number] | None = Field(default=None, min_length=3, max_length=3, description="Optional [x, y, z] NP marker.")
    area_ruling_ref: Literal["none", "sears_haack"] | None = None
    blueprint_ref: str | None = Field(default=None, max_length=64)
    highlight_diff: bool | None = None
    show_feature_lines: bool | None = None
    show_xsecs: bool | None = None
    tile: Literal[512, 768, 1024] | None = None

    @model_validator(mode="after")
    def _valid_view_combo(self) -> RenderV5Input:
        if self.camera is not None and self.view_preset in ("section_sheet", "blueprint_overlay"):
            raise ValueError(f"custom camera cannot be combined with view_preset={self.view_preset!r}")
        if self.silhouette_view is not None and self.camera is not None:
            raise ValueError("silhouette_view and custom camera cannot be combined")
        if self.silhouette_view is not None and self.view_preset != "ortho_4view":
            raise ValueError(f"silhouette_view cannot be combined with view_preset={self.view_preset!r}")
        return self


class AskUserOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=240)
    recommended: bool = False


class AskUserInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000, description="Clear, concise engineering clarification question.")
    options: list[AskUserOption] = Field(default_factory=list, max_length=8, description="Optional suggested choices.")
    multi_select: bool = False
    allow_custom: bool = True
    unit: str | None = Field(default=None, max_length=32)


def _clean_json_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """Produce a compact, OpenAI-compatible JSON Schema with `$defs` inlined and `title` stripped."""
    raw = model_cls.model_json_schema()
    defs = raw.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node and isinstance(node["$ref"], str) and node["$ref"].startswith("#/$defs/"):
                key = node["$ref"].split("/")[-1]
                if key in defs:
                    merged = copy.deepcopy(defs[key])
                    for k, v in node.items():
                        if k != "$ref":
                            merged[k] = v
                    return resolve(merged)
            return {k: resolve(v) for k, v in node.items() if k not in {"title"}}
        if isinstance(node, list):
            return [resolve(x) for x in node]
        return node

    return resolve(raw)


def _format_validation_error(error: ValidationError) -> ToolResult:
    detail = "; ".join(
        f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)[:4]
    )
    return _failure(
        ScopeError(
            "INVALID_ARGUMENT",
            detail,
            "Correct the arguments using the tool schema.",
            stage="preflight",
        )
    )


def _resolve_snapshot_ref(
    design_ctx: DesignTools,
    runtime: Any,
    project_id: str,
    raw_ref: str,
    *,
    allow_blank: bool = False,
) -> str:
    """Resolve `'live'` or `'/work/<file>.vsp3'` into a frozen project snapshot artifact_ref."""
    ref = str(raw_ref or "").strip()
    if allow_blank and ref == "blank":
        return "blank"
    if ref == "live":
        has_live = runtime.has_live_browser() if hasattr(runtime, "has_live_browser") else False
        if not has_live:
            raise ScopeError(
                "BROWSER_UNAVAILABLE",
                "No live WebVSP browser tab is bound for snapshot_ref='live'.",
                "Pass an existing frozen snapshot/candidate ref or a '/work/<file>.vsp3' path.",
            )
        snap_res = design_ctx.snapshot(Snapshot(name="live-freeze"))
        base_id = (snap_res.data or {}).get("base_ref") if getattr(snap_res, "data", None) else None
        if not base_id:
            raise ScopeError(
                "BROWSER_UNAVAILABLE",
                getattr(snap_res, "error", None) or "Could not freeze live tab.",
                "Retry with a frozen candidate_ref or '/work/<file>.vsp3'.",
            )
        return str(base_id)
    if ref.lower().endswith(".vsp3") and (ref.startswith("/work/") or ref.startswith("work/")):
        rel = _normalize_rel_work(ref, allow_root=False)
        root = server_work_root(runtime.state, project_id)
        target = _resolve_server_path(root, rel)
        if not target.is_file():
            raise ScopeError(
                "NOT_FOUND",
                f"Workspace model not found: /work/{rel}",
                "Verify the file path in `/work` and retry.",
                stage="preflight",
                path=f"/work/{rel}",
            )
        raw_bytes = target.read_bytes()
        if len(raw_bytes) > 32 * 1024 * 1024:
            raise ScopeError("MODEL_TOO_LARGE", f"/work/{rel} exceeds 32 MiB snapshot limit.", "Use a smaller .vsp3 model.")
        art = runtime.state.artifacts.create(
            artifact_id="wsnap_" + uuid4().hex,
            project_id=project_id,
            artifact_type=_BASE_TYPE,
            data=raw_bytes,
            metadata={
                "model_name": target.name,
                "workspace_path": f"/work/{rel}",
                "label": target.name,
                "source": "workspace_vsp3",
            },
        )
        runtime.state.database.save_artifact(art)
        return art.id
    return ref


def build_v5_registry(runtime: Any, project_id: str) -> Registry:
    """Register the clean single-layer atomic primitives directly onto Registry."""
    from .governance import authorize_dispatch

    def authorize(call, thread_id, approval):
        authorize_dispatch(runtime, project_id, thread_id, call, approval)

    registry = Registry(authorize)
    design_ctx = DesignTools(registry, runtime, project_id)

    def handle_run_python(raw_args: dict[str, Any]) -> ToolResult:
        try:
            args = RunPythonInput.model_validate(raw_args)
        except ValidationError as err:
            return _format_validation_error(err)

        code = args.code
        rel_script: str | None = None
        if args.script_path:
            rel_script = _normalize_rel_work(args.script_path, allow_root=False)
            code = read_work_text(runtime, project_id, rel_script)
        assert code is not None
        if not code.strip():
            label = f"Script '/work/{rel_script}'" if rel_script else "Inline code"
            raise ToolError(f"{label} is empty.", code="INVALID_ARGUMENT")
        if len(code) > 64_000:
            raise ToolError(f"Script exceeds 64,000 char limit ({len(code)} chars).", code="INVALID_ARGUMENT")

        try:
            target_rt = (
                detect_python_runtime(code, has_explicit_snapshot=(args.snapshot_ref != "blank"))
                if args.runtime == "auto"
                else args.runtime
            )
        except ValueError as err:
            raise ToolError(str(err), code="MIXED_RUNTIME_IMPORTS") from err

        if target_rt == "engineering":
            from app.agent3.governance import workspace_write_access

            tid = str(getattr(runtime, "_thread_id", "") or "")
            work_dir = server_work_root(runtime.state, project_id)
            allow_write, ws_mode = workspace_write_access(runtime.store, project_id, tid)
            out = run_engineering_python(
                code,
                runtime=runtime,
                project_id=project_id,
                work_dir=work_dir,
                allow_work_write=allow_write,
                workspace_write_mode=ws_mode,
            )
            if not out["ok"]:
                hint = f" {out['hint']}" if out.get("hint") else ""
                raise ToolError(
                    f"{out['error']}{hint}\n{out.get('traceback', '')}".strip(),
                    code="ENGINEERING_PYTHON_ERROR",
                    stdout=out.get("stdout", ""),
                    hint=out.get("hint"),
                )
            summary = f"Executed engineering Python in {out['elapsed_ms']:.0f} ms"
            if out.get("ledger_updated"):
                summary += f" (ledger v{out.get('ledger_version')})"
            return ToolResult(call_id="", ok=True, summary=summary, data=out)

        derived_label = args.label
        if not derived_label and rel_script:
            derived_label = rel_script.rsplit("/", 1)[-1][:120] or "script.py"
        injected_params: dict[str, Any] | None = None
        if args.params_path:
            rel_params = _normalize_rel_work(args.params_path, allow_root=False)
            raw_params = read_work_text(runtime, project_id, rel_params)
            if len(raw_params.encode("utf-8")) > 1_048_576:
                raise ToolError(
                    f"params_path '/work/{rel_params}' exceeds 1 MiB limit.",
                    code="INVALID_ARGUMENT",
                )
            try:
                parsed_params = json.loads(raw_params)
            except json.JSONDecodeError as exc:
                raise ToolError(
                    f"params_path '/work/{rel_params}' is not valid JSON: {exc}",
                    code="INVALID_ARGUMENT",
                ) from exc
            if not isinstance(parsed_params, dict):
                raise ToolError(
                    f"params_path '/work/{rel_params}' must contain a JSON object (dict), got {type(parsed_params).__name__}.",
                    code="INVALID_ARGUMENT",
                )
            injected_params = parsed_params
        try:
            resolved_snap = _resolve_snapshot_ref(design_ctx, runtime, project_id, args.snapshot_ref, allow_blank=True)
            vsp_args = PythonInput(
                snapshot_ref=resolved_snap,
                code=code,
                render=args.render,
                render_options=args.render_options,
                label=derived_label,
                decision_note=args.decision_note,
                max_solver_launches=args.max_solver_launches,
                script_path=(f"/work/{rel_script}" if rel_script else None),
                params=injected_params,
            )
            return run_vsp_python(design_ctx, vsp_args)
        except ValidationError as err:
            return _format_validation_error(err)
        except ScopeError as err:
            return _failure(err)

    def handle_vsp_analyze(raw_args: dict[str, Any]) -> ToolResult:
        try:
            args = AnalyzeV5Input.model_validate(raw_args)
        except ValidationError as err:
            return _format_validation_error(err)

        payload = args.model_dump(exclude_unset=True, exclude_none=True)
        export_fmt = payload.pop("export_format", None)
        if export_fmt:
            analyses = payload.get("analyses") or []
            if len(analyses) > 1:
                bopts = dict(payload.get("batch_options") or {})
                cad_entry = dict(bopts.get("export_cad") or {})
                cad_entry.setdefault("export_format", export_fmt)
                bopts["export_cad"] = cad_entry
                payload["batch_options"] = bopts
            else:
                opts = dict(payload.get("options") or {})
                if not opts.get("analysis") and analyses:
                    opts["analysis"] = analyses[0]
                opts.setdefault("export_format", export_fmt)
                payload["options"] = opts

        try:
            parsed = AnalyzeInput.model_validate(payload)
            resolved_ref = _resolve_snapshot_ref(design_ctx, runtime, project_id, parsed.snapshot_ref)
            return run_native_analysis(design_ctx, parsed.model_copy(update={"snapshot_ref": resolved_ref}))
        except ValidationError as err:
            return _format_validation_error(err)
        except ScopeError as err:
            return _failure(err)

    def handle_vsp_render(raw_args: dict[str, Any]) -> ToolResult:
        try:
            args = RenderV5Input.model_validate(raw_args)
            payload = args.model_dump(exclude_none=True)
            raw_snap = str(payload.pop("snapshot_ref"))
            snap = _resolve_snapshot_ref(design_ctx, runtime, project_id, raw_snap, allow_blank=False)
            parsed = RenderInput.model_validate({"snapshot_ref": snap, "annotations": payload})
            return run_vsp_render(design_ctx, parsed)
        except ValidationError as err:
            return _format_validation_error(err)
        except ScopeError as err:
            return _failure(err)

    def handle_fs_read(raw_args: dict[str, Any]) -> ToolResult:
        try:
            return execute_fs_read(runtime, project_id, raw_args)
        except ValidationError as err:
            return _format_validation_error(err)

    def handle_fs_write(raw_args: dict[str, Any]) -> ToolResult:
        try:
            return execute_fs_write(runtime, project_id, raw_args, design_tools=design_ctx)
        except ValidationError as err:
            return _format_validation_error(err)

    def handle_ask_user(raw_args: dict[str, Any]) -> ToolResult:
        try:
            parsed = AskUserInput.model_validate(raw_args)
        except ValidationError as err:
            return _format_validation_error(err)
        return ToolResult(call_id="", ok=True, summary="Asked user for clarification", data=parsed.model_dump(mode="json"))

    def inspect_live(raw_args: dict[str, Any]) -> ToolResult:
        try:
            parsed = LiveRead.model_validate(raw_args)
            return design_ctx.inspect_live(**parsed.model_dump())
        except ValidationError as err:
            return _format_validation_error(err)
        except ScopeError as err:
            return _failure(err)

    def inspect_candidate(raw_args: dict[str, Any]) -> ToolResult:
        try:
            args = InspectCandidate.model_validate(raw_args)
        except ValidationError as err:
            return _format_validation_error(err)
        try:
            froze_live = str(args.candidate_ref or "").strip() == "live"
            ref = _resolve_snapshot_ref(design_ctx, runtime, project_id, args.candidate_ref)
            if ref != args.candidate_ref:
                args = args.model_copy(update={"candidate_ref": ref})
            item = design_ctx.project_snapshot(args.candidate_ref)
            result = design_ctx.inspect(args)
            if result.ok and result.data:
                result.data["unit_evidence"] = model_unit_evidence(
                    design_ctx.state.artifacts.read_bytes(item.content_hash)
                )
                if froze_live:
                    result.data["reuse_hint"] = (
                        f"Frozen live snapshot as candidate_ref={ref!r}. Reuse this candidate_ref across "
                        "subsequent vsp_render, vsp_analyze, and run_python calls instead of passing 'live' again."
                    )
            return result
        except ScopeError as err:
            return _failure(err)

    specs: list[tuple[ToolSpec, Any]] = [
        (
            ToolSpec(
                name="vsp_inspect",
                family="compute",
                effect="read",
                approval="auto",
                description=(
                    "Inspect a frozen snapshot or candidate: omitting geometry_id returns paginated top-level parts "
                    "(up to limit, default 50 per page; follow next_offset until null if more parts remain) with each part's "
                    "origin, full-symmetry world bbox, dimensions, wing panels & sections (XSec_0 root airfoil vs XSec_1..N panels), "
                    "fuselage station widths/heights, stored mass/copies, named sets, VSPAERO config, and unit evidence. "
                    "Pass candidate_ref='live' once to freeze a reusable candidate_ref for vsp_render/vsp_analyze/run_python."
                ),
                parameters=_clean_json_schema(InspectCandidate),
                timeout_s=60,
            ),
            inspect_candidate,
        ),
        (
            ToolSpec(
                name="inspect_live",
                family="compute",
                effect="read",
                approval="auto",
                description=(
                    "Read the current live OpenVSP model without creating a snapshot: geometries, sets, modes, "
                    "AdvLinks, or specific geometry parameter values."
                ),
                parameters=_clean_json_schema(LiveRead),
                timeout_s=60,
            ),
            inspect_live,
        ),
        (
            ToolSpec(
                name="run_python",
                family="compute",
                description=(
                    "Execute Python code or a '/work/.../*.py' script. Use `openvsp`/`vspkit` for 3D CAD geometry "
                    "modeling on a frozen snapshot, or `aerolib` for physics, sizing, dynamics, performance, and ledger work."
                ),
                parameters=_clean_json_schema(RunPythonInput),
                effect="artifact",
                approval="auto",
                timeout_s=300,
            ),
            handle_run_python,
        ),
        (
            ToolSpec(
                name="vsp_analyze",
                family="analysis",
                description=(
                    "Run 1-6 native OpenVSP analyses in parallel on a frozen snapshot "
                    "(comp_mass, parasite_drag, vspaero_sweep, vspaero_stability, surface_intersection, wave_drag, "
                    "blade_element, export_cad; note: use vsp_render for automatic mesh seam/detachment audits, as "
                    "geometry_check requires pre-configured OpenVSP GeometryAnalysis cases). Put wake_iter inside flow."
                ),
                parameters=_clean_json_schema(AnalyzeV5Input),
                effect="artifact",
                approval="auto",
                timeout_s=300,
            ),
            handle_vsp_analyze,
        ),
        (
            ToolSpec(
                name="vsp_render",
                family="render",
                description=(
                    "Render native orthographic, detail, xray, section-sheet, blueprint-overlay, or custom-camera "
                    "PNG views and geometry/interference audits for a frozen snapshot."
                ),
                parameters=_clean_json_schema(RenderV5Input),
                effect="artifact",
                approval="auto",
                timeout_s=180,
            ),
            handle_vsp_render,
        ),
        (
            ToolSpec(
                name="fs_read",
                family="workspace",
                description=(
                    "Read paginated line-numbered slices or list/search '/work' (project files), "
                    "'/knowledge' (Knowledge Base & hybrid search), '/skills' (domain skills), "
                    "and '/docs/api' (aerolib, vspkit, components)."
                ),
                parameters=_clean_json_schema(FsReadInput),
                effect="read",
                approval="auto",
            ),
            handle_fs_read,
        ),
        (
            ToolSpec(
                name="fs_write",
                family="workspace",
                description=(
                    "Write or edit '/work' files (with Python syntax checking), mkdir/rename/delete, "
                    "save a frozen candidate_ref '.vsp3', open a '/work' model, or apply a candidate to the live viewport."
                ),
                parameters=_clean_json_schema(FsWriteInput),
                effect="write",
                approval="auto",
            ),
            handle_fs_write,
        ),
        (
            ToolSpec(
                name="ask_user",
                family="interaction",
                description="Ask the engineer a concise clarification question when critical mission targets or trade-offs are ambiguous.",
                parameters=_clean_json_schema(AskUserInput),
                effect="read",
                approval="auto",
            ),
            handle_ask_user,
        ),
    ]
    for spec, handler in specs:
        registry.register(spec, handler)
    return registry


def openai_tool_schemas(registry: Registry) -> list[dict[str, Any]]:
    """Convert Registry specs directly to OpenAI-compatible function tool definitions (byte-stable for KV cache)."""
    return [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            },
        }
        for spec in registry.specs()
    ]
