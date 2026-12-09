"""Single authoritative registration of design, live inspection, and artifact handlers."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError

from .common import ScopeError, _failure
from .comparison import ComparisonTools
from .context import ContextTools
from .inspection import InspectionTools
from .limits import _BASE_TYPE, _CANDIDATE_TYPE
from .live_contracts import ArtifactGet, GeometryInspect, ModelInspect, ModelOpen
from .live_inspection import LiveInspectionTools
from .operation_schemas import Snapshot
from .operations import OperationsTools
from .reports import ReportsTools
from .request_schemas import (
    ApplyCandidate,
    CompareCandidates,
    EditComponent,
    InspectCandidate,
    ListCandidates,
    NewBase,
)


class DesignTools(
    ContextTools,
    OperationsTools,
    ComparisonTools,
    InspectionTools,
    LiveInspectionTools,
    ReportsTools,
):
    def __init__(self, registry, runtime, project_id, browser_call=None):
        self.registry = registry
        self.runtime = runtime
        self.project_id = project_id
        self.state = runtime.state
        self.browser_call = browser_call or getattr(runtime, "browser_call", None)

    def register(
        self,
        name: str,
        schema: type[BaseModel],
        handler: Callable,
        description: str,
        *,
        family: str = "design",
        validator: Callable | None = None,
        **kwargs,
    ):
        def run(raw: dict[str, Any]) -> ToolResult:
            if not self.project_id:
                return _failure(
                    ScopeError(
                        "PROJECT_REQUIRED",
                        "No project is bound.",
                        "Open a project in WebVSP.",
                        stage="preflight",
                    )
                )
            try:
                validated = schema.model_validate(raw)
            except ValidationError as error:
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
                        solver_launches=0,
                        solver_usage_verified=True,
                        analysis_launches=0,
                        analysis_usage_verified=True,
                        python_executions=0,
                        python_usage_verified=True,
                    )
                )
            try:
                vision_warnings: list[dict[str, str]] = []
                if (name == "vsp_analyze" and validated.polar_path is None) or (
                    name == "vsp_python"
                    and validated.max_solver_launches > 0
                    and validated.snapshot_ref not in {"blank", "live"}
                ):
                    from app.agent3.vision_gate import require_visual_ready

                    source = self.project_snapshot(validated.snapshot_ref)
                    vision_warnings = require_visual_ready(self.runtime, self.project_id, source.content_hash) or []
                result = handler(validated)
                if vision_warnings and isinstance(result.data, dict):
                    result.data = {
                        **result.data,
                        "vision_warnings": vision_warnings,
                        "visual_alignment_status": "warning",
                    }
                return result
            except ScopeError as error:
                return _failure(error)

        self.registry.register(
            ToolSpec(
                name=name,
                family=family,
                description=description,
                parameters=schema.model_json_schema(),
                **kwargs,
            ),
            run,
            validator=validator or schema.model_validate,
        )

    def validate_live_geometry(self, raw):
        ref = GeometryInspect.model_validate(raw).model_ref
        if not ref:
            return
        item = self.state.database.get_artifact(ref)
        if item and item.project_id != self.project_id:
            raise ToolError("That model reference is not available in this project.", code="DESIGN_NOT_FOUND")
        if (item and item.type in {_BASE_TYPE, _CANDIDATE_TYPE}) or re.fullmatch(
            r"(?:base_|candidate_).+|[0-9a-f]{32}", ref
        ):
            raise ToolError(
                'Frozen refs require vsp_inspect(action="candidate", candidate_ref=...).',
                code="FROZEN_SNAPSHOT",
                effect_state="no_change",
                next_action="Pass the frozen ID as candidate_ref, keeping geometry_id or parameter_names as needed.",
            )

    def register_all(self, *, include_live_browser: bool = True):
        from .analysis_options import AnalyzeInput
        from .analysis_tool import execute as analyze_native
        from .python_tool import PythonInput
        from .python_tool import execute as run_python
        from .render_tool import RenderInput
        from .render_tool import execute as render_views

        if include_live_browser:
            self.register(
                "model_open", ModelOpen, self.open_model,
                "Load a workspace .vsp3 into the live model.",
                family="model", effect="write", host="page", approval="once",
            )
            self.register(
                "model_inspect", ModelInspect, self.inspect_model,
                "Inspect live model hierarchy, selection, and sets.",
                family="model", effect="read", host="page",
            )
            self.register(
                "geometry_inspect", GeometryInspect, self.inspect_geometry,
                "Read live geometry sections and parameters.",
                family="model", effect="read", host="page",
                validator=self.validate_live_geometry,
            )
        self.register(
            "artifact_get", ArtifactGet, self.open_artifact,
            "Read a project artifact by range or dotted JSON path.",
            family="report", effect="read", host="backend",
        )
        self.register(
            "vsp_render", RenderInput, lambda a: render_views(self, a),
            "Render a frozen snapshot as native orthographic PNG views.",
            host="page", effect="artifact", approval="auto", timeout_s=180,
        )
        self.register(
            "vsp_analyze", AnalyzeInput, lambda a: analyze_native(self, a),
            "Run single or parallel multi-modality native analyses on a frozen snapshot, or import FLTK .polar.",
            host="page", effect="artifact", approval="auto", timeout_s=300,
        )
        self.register(
            "vsp_python", PythonInput, lambda a: run_python(self, a),
            "Run openvsp/vspkit/numpy/scipy on a frozen snapshot in isolation; supports incremental script_ref + edits patching.",
            host="page", effect="artifact", approval="auto", timeout_s=300,
        )
        if include_live_browser:
            self.register(
                "design_snapshot", Snapshot, self.snapshot,
                "Freeze the current open model into an immutable base.",
                host="page", effect="artifact",
            )
        self.register(
            "design_new_base", NewBase, self.new_base,
            "Create an empty frozen vehicle base for a new design.",
            host="page", effect="artifact",
        )
        self.register(
            "vsp_edit", EditComponent, self.edit,
            "Apply rebaseable atomic edits to a frozen model with native readback.",
            host="page", effect="artifact",
        )
        self.register(
            "design_candidate_list", ListCandidates, self.list_candidates,
            "List stored candidates in the current project.",
            effect="read",
        )
        self.register(
            "design_candidate_compare", CompareCandidates, self.compare,
            "Diff two frozen candidates and paired native analysis receipts.",
            effect="read",
        )
        self.register(
            "design_candidate_inspect", InspectCandidate, self.inspect,
            "Read a frozen candidate geometry tree, sections, and parameters.",
            host="page", effect="read",
        )
        if include_live_browser:
            self.register(
                "design_candidate_apply", ApplyCandidate, self.apply,
                "Apply an approved candidate to the live model.",
                host="page", effect="write", approval="once",
            )


def register_design_tools(
    registry: Registry,
    runtime: Any,
    project_id: str,
    browser_call: Callable | None = None,
    *,
    include_live_browser: bool = True,
) -> None:
    DesignTools(registry, runtime, project_id, browser_call).register_all(
        include_live_browser=include_live_browser
    )
