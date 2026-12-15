"""Clean single-layer atomic toolset (v5): 8 orthogonal primitives, zero dual-layer facades.

Tools:
  1. run_python   — Execute Python (`openvsp`/`vspkit` on Native/WASM OR `aerolib` multi-physics+ledger on backend)
  2. vsp_analyze  — Parallel multi-modal native OpenVSP solver across all 16 NativeAnalysisName modalities
  3. vsp_render   — Native orthographic/detail/xray/section/custom PNG views + deterministic mesh audits
  4. fs_read      — Paginated line-numbered reads & directory listing over /work, /skills, /priors, /docs/api
  5. fs_write     — Workspace CRUD, deterministic line-range edits, candidate save, model open & live apply
  6. ask_user     — Unconstrained human clarification when requirements are ambiguous
  7. inspect_live — Native read without a model snapshot
  8. vsp_inspect — Read the exact frozen candidate
"""
from __future__ import annotations

import ast
import copy
import re
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.agent3.design.analysis_options import AnalyzeInput, FlowSpec, ReferenceSpec
from app.agent3.design.analysis_tool import execute as run_native_analysis
from app.agent3.design.common import Number, ScopeError, _failure
from app.agent3.design.limits import _BASE_TYPE
from app.agent3.design.inspection import model_unit_evidence
from app.agent3.design.request_schemas import InspectCandidate
from app.agent3.design.operation_schemas import Snapshot
from app.agent3.design.python_tool import PythonInput
from app.agent3.design.python_tool import execute as run_vsp_python
from app.agent3.design.render_tool import RenderInput
from app.agent3.design.render_tool import execute as run_vsp_render
from app.agent3.design.tools import DesignTools
from app.agent3.design.visual_delivery import (
    check_revision_budget,
    needs_outline,
    record_blank_probe,
    record_comparison,
)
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
    geometry: str | None = Field(default=None, min_length=1, max_length=512)
    parameter_names: list[str] | None = Field(default=None, max_length=48)
    version: str | None = None


class RunPythonInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, min_length=1, max_length=64_000, description="Inline Python code to execute.")
    script_path: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        description="Workspace '/work/.../*.py' script path to execute (preferred for iterative multi-step modeling).",
    )
    runtime: Literal["auto", "vsp", "engineering"] = Field(
        default="auto",
        description=(
            "'auto' routes `openvsp`/`vspkit` scripts (or explicit non-blank `snapshot_ref`) to Native/WASM OpenVSP, "
            "and `aerolib`/numpy/scipy/pure-Python scripts to fast backend engineering Python."
        ),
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

    @model_validator(mode="after")
    def _exactly_one_source(self) -> RunPythonInput:
        if bool(self.code) == bool(self.script_path):
            raise ValueError("Provide either `code` OR `script_path` (not both, not neither).")
        if self.script_path is not None:
            _normalize_rel_work(self.script_path, allow_root=False)
        return self


class AnalyzeV5Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_ref: str = Field(
        min_length=1,
        max_length=4096,
        description="Frozen snapshot/candidate ref, '/work/<file>.vsp3' to analyze exact workspace bytes, or 'live' to freeze the current model.",
    )
    analyses: list[NativeAnalysisName] | None = Field(
        default=None,
        min_length=1,
        max_length=6,
        description="One or more native OpenVSP analyses to run in parallel on one frozen snapshot.",
    )
    flow: FlowSpec | None = Field(
        default=None,
        description="Shared flight condition. Use a single alpha_deg, uniformly spaced alpha_deg list, or a start/end/points grid.",
    )
    reference: ReferenceSpec | None = Field(
        default=None,
        description="Shared reference dimensions, CG and integer geometry sets.",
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
        description="CAD export format (e.g. 'step', 'stl', 'iges'); automatically implies analyses=['export_cad'] if omitted.",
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


def _budget_advice(code: str, stdout: str) -> str:
    """Flag likely lost whole units without silently rounding the user's inputs."""
    if '//' not in code and 'flexible_kw' not in code and 'whole_units' not in code:
        return ''
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return ''
    floor_division = any(isinstance(node, ast.FloorDiv) for node in ast.walk(tree))
    decimal_inputs = any(isinstance(node, ast.Constant) and isinstance(node.value, float) for node in ast.walk(tree))
    # In particular a float difference just below an exact fit can survive
    # serialization to an exact-decimal helper. Do not add an epsilon to it.
    noisy_output = re.search(r'\.\d{0,7}(?:9{10}|0{10}\d{0,5}[1-9])', stdout[:8000])
    if not (floor_division and decimal_inputs or noisy_output):
        return ''
    return ('Check decimal boundaries before quoting a count or time. Float // or pre-subtraction can lose a unit. '
            'Recompute from the original amounts with al.whole_units(gross, per_unit, deductions=[...]) or '
            'al.energy_schedule(gross, legs, deductions_kwh=[...], reserve_kwh=..., flexible_kw=...). '
            'Do not round up a real shortfall. Verify that the next whole unit exceeds the budget.')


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
                "The named file was not available at this path. Report it as missing and continue with independent inputs. "
                "Only list the workspace if the user asked to locate an alternative or the path is ambiguous. "
                "Retry after the file is uploaded or a corrected path is provided.",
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

            work_dir = server_work_root(runtime.state, project_id)
            allow_write, ws_mode = workspace_write_access(
                runtime.store, project_id, str(getattr(runtime, "_thread_id", "") or "")
            )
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
            if advice := _budget_advice(code, out.get("stdout") or ""):
                out["precision_review"] = advice
                summary += f". {advice}"
            if out.get("ledger_updated"):
                summary += f" (ledger v{out.get('ledger_version')})"
            return ToolResult(call_id="", ok=True, summary=summary, data=out)

        check_revision_budget(runtime)
        derived_label = args.label
        if not derived_label and rel_script:
            derived_label = rel_script.rsplit("/", 1)[-1][:120] or "script.py"
        try:
            resolved_snap = _resolve_snapshot_ref(design_ctx, runtime, project_id, args.snapshot_ref, allow_blank=True)
            vsp_args = PythonInput(
                snapshot_ref=resolved_snap,
                code=code,
                render=args.render or ('ortho_4view' if needs_outline(getattr(runtime, '_request_text', '')) else None),
                render_options=args.render_options,
                label=derived_label,
                decision_note=args.decision_note,
                max_solver_launches=args.max_solver_launches,
            )
            res = run_vsp_python(design_ctx, vsp_args)
            if args.snapshot_ref == 'blank':
                record_blank_probe(res, runtime)
            record_comparison(res, runtime)
            if (rel_script or needs_outline(getattr(runtime, '_request_text', ''))) and isinstance(res.data, dict):
                res.data.pop("patch_tip", None)
            return res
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
            result = run_vsp_render(design_ctx, parsed)
            record_comparison(result, runtime)
            return result
        except ValidationError as err:
            return _format_validation_error(err)
        except ScopeError as err:
            return _failure(err)

    def handle_fs_read(raw_args: dict[str, Any]) -> ToolResult:
        return execute_fs_read(runtime, project_id, raw_args)

    def handle_fs_write(raw_args: dict[str, Any]) -> ToolResult:
        return execute_fs_write(runtime, project_id, raw_args, design_tools=design_ctx)

    def handle_ask_user(raw_args: dict[str, Any]) -> ToolResult:
        parsed = AskUserInput.model_validate(raw_args)
        return ToolResult(call_id="", ok=True, summary="Asked user for clarification", data=parsed.model_dump(mode="json"))

    def inspect_live(raw_args):
        return design_ctx.inspect_live(**LiveRead.model_validate(raw_args).model_dump())

    def inspect_candidate(raw_args):
        args = InspectCandidate.model_validate(raw_args)
        try:
            item = design_ctx.project_snapshot(args.candidate_ref)
            result = design_ctx.inspect(args)
            if result.ok and result.data:
                result.data["unit_evidence"] = model_unit_evidence(
                    design_ctx.state.artifacts.read_bytes(item.content_hash)
                )
            return result
        except ScopeError as err:
            return _failure(err)

    specs: list[tuple[ToolSpec, Any, Any]] = [
        (ToolSpec(name="vsp_inspect", family="compute", effect="read", approval="auto",
                  description="Read frozen candidate_ref and SHA-256, native geometry IDs/types/values and unit evidence. "
                  "Before planning a VLM solve, request include=['sets','summary'], limit=50 and include_analysis_settings=true "
                  "to see exact set members and stored reference quantities. OpenVSP has no global GetLengthUnit. "
                  "Saved native analysis and CAD export unit selectors can disagree or be defaults. "
                  "Use a supported scale with a cited source or clarify an uncertain scale.",
                  parameters=_clean_json_schema(InspectCandidate), timeout_s=60), inspect_candidate, InspectCandidate.model_validate),
        (ToolSpec(name="inspect_live", family="compute", effect="read", approval="auto",
                  description="Read the current live native model without writes or snapshots: geometries, sets, modes, AdvLink names/count. Pass geometry (unique name or ID) and parameter_names for native parameter values. Pin version across reads of the same open model in this turn. After a reopen or stale version, omit version to read the current model.",
                  parameters=_clean_json_schema(LiveRead), timeout_s=60), inspect_live, LiveRead.model_validate),
        (
            ToolSpec(
                name="run_python",
                family="compute",
                description=(
                    "Execute Python code or a '/work/.../*.py' script. "
                    "Use `import openvsp as vsp; import vspkit as vk` for 3D CAD geometry modeling, "
                    "or `import aerolib as aero` for 2D NeuralFoil airfoils, constraint screening, IPOPT Pareto, "
                    "Class II weights/V-n, 4-DOF dynamics, performance, native buildup, ledger updates, and reading analysis artifacts."
                ),
                parameters=_clean_json_schema(RunPythonInput),
                effect="artifact",
                approval="auto",
                timeout_s=300,
            ),
            handle_run_python,
            RunPythonInput.model_validate,
        ),
        (
            ToolSpec(
                name="vsp_analyze",
                family="analysis",
                description=(
                    "Run one or more native OpenVSP analyses in parallel on a frozen snapshot "
                    "(comp_mass, parasite_drag, vspaero_sweep, vspaero_stability, wave_drag, blade_element, export_cad, etc.). "
                    "Use vsp_inspect first on the frozen candidate to check the model scale and actual set membership. "
                    "For thin-only VLM select a wing/tail-only user set. If needed add a new set with "
                    "vk.geometry_set(name, wing_ids) in run_python on the candidate, preserving existing sets. "
                    "Freeze the final edited candidate before running a single batch on it. "
                    "Flow uses SI and reference dimensions use the declared native length unit. "
                    "Use the returned metrics (results_by_analysis for a batch) and evidence artifact_refs in your report. "
                    "Read the full artifact via aero.artifacts.read_json(ref) only for required details absent from the receipt."
                ),
                parameters=_clean_json_schema(AnalyzeV5Input),
                effect="artifact",
                approval="auto",
                timeout_s=300,
            ),
            handle_vsp_analyze,
            AnalyzeV5Input.model_validate,
        ),
        (
            ToolSpec(
                name="vsp_render",
                family="render",
                description=(
                    "Render native orthographic/detail/xray/section/custom PNG views and deterministic geometry/interference audits "
                    "for a frozen snapshot."
                ),
                parameters=_clean_json_schema(RenderV5Input),
                effect="artifact",
                approval="auto",
                timeout_s=180,
            ),
            handle_vsp_render,
            RenderV5Input.model_validate,
        ),
        (
            ToolSpec(
                name="fs_read",
                family="workspace",
                description=(
                    "Read line-numbered paginated slices or list/search across '/work' (project files & content grep), "
                    "'/knowledge' (project Knowledge Base documents & hybrid RAG search), "
                    "'/skills' (domain skills & references), '/priors' (aerospace prior cards), and '/docs/api' (aerolib & vspkit signatures)."
                ),
                parameters=_clean_json_schema(FsReadInput),
                effect="read",
                approval="auto",
            ),
            handle_fs_read,
            FsReadInput.model_validate,
        ),
        (
            ToolSpec(
                name="fs_write",
                family="workspace",
                description=(
                    "Create/overwrite or line-range/exact-substring edit '/work' files (auto-checks Python syntax), create folders, "
                    "rename or delete files/folders, save frozen candidate_ref '.vsp3' files, open a '/work' model, or apply a candidate to the live viewport."
                ),
                parameters=_clean_json_schema(FsWriteInput),
                effect="write",
                approval="auto",
            ),
            handle_fs_write,
            FsWriteInput.model_validate,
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
            AskUserInput.model_validate,
        ),
    ]
    for spec, handler, _validator in specs:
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
