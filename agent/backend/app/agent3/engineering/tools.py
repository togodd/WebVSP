"""Compose engineering tool handlers around one run context."""

from __future__ import annotations


from collections.abc import Callable
import re

from typing import Any


from pydantic import BaseModel, ValidationError


from app.agent3.models import ToolResult, ToolSpec


from app.agent3.tools import Registry, ToolError
from app.agent3.design.limits import _BASE_TYPE, _CANDIDATE_TYPE


from app.agent3.engineering.contracts import (
    ModelOpen,
    ModelInspect,
    GeometryInspect,
    RunList,
    RunGet,
    EvidenceVerify,
    ReportBuild,
    ArtifactGet,
    ScopeError,
    _failure,
)

from .inspection import InspectionTools
from .analysis import AnalysisTools
from .reports import ReportsTools


class EngineeringTools(InspectionTools, AnalysisTools, ReportsTools):
    def __init__(self, registry, runtime, project_id, browser_call=None):
        self.registry = registry
        self.runtime = runtime
        self.project_id = project_id
        self.state = runtime.state
        self.browser_call = browser_call

    def register(
        self,
        name: str,
        description: str,
        family: str,
        schema: type[BaseModel],
        handler: Callable,
        *,
        effect: str = "read",
        host: str = "backend",
        approval: str = "default",
        cost: str = "cheap",
        max_per_run: int | None = None,
        validator: Callable | None = None,
    ) -> None:
        def run(raw: dict[str, Any]) -> ToolResult:
            if not self.project_id:
                return _failure(
                    ScopeError(
                        "PROJECT_REQUIRED",
                        "The tool needs a bound project.",
                        "Open a project in WebVSP.",
                    )
                )
            try:
                parsed = schema.model_validate(raw)
            except ValidationError as error:
                detail = [
                    f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
                    for item in error.errors(include_input=False, include_url=False)[:4]
                ]
                return _failure(
                    ScopeError(
                        "INVALID_ARGUMENT",
                        "; ".join(detail),
                        "Correct the inputs using the tool schema.",
                    )
                )
            try:
                return handler(parsed)
            except ScopeError as error:
                return _failure(error)

        self.registry.register(
            ToolSpec(
                name=name,
                description=description,
                family=family,
                effect=effect,
                host=host,
                approval=approval,
                cost=cost,
                max_per_run=max_per_run,
                parameters=schema.model_json_schema(),
            ),
            run, validator=validator or schema.model_validate,
        )

    def validate_live_geometry(self, raw):
        ref = GeometryInspect.model_validate(raw).model_ref
        if not ref:
            return
        item = self.state.database.get_artifact(ref)
        if item and item.project_id != self.project_id:
            raise ToolError("That model reference is not available in this project.", code="DESIGN_NOT_FOUND")
        if ((item and item.type in {_BASE_TYPE, _CANDIDATE_TYPE})
                or re.fullmatch(r"(?:base_|candidate_).+|[0-9a-f]{32}", ref)):
            raise ToolError(
                'Frozen refs require vsp_inspect(action="candidate", candidate_ref=...).',
                code="FROZEN_SNAPSHOT", effect_state="no_change",
                next_action="Pass the frozen ID as candidate_ref, keeping geometry_id or parameter_names as needed.",
            )

    def register_all(self):
        self.register(
            "model_open",
            "Load a .vsp3 from the workspace into the live model. Requires approval and replaces unsaved edits; list the workspace first and never guess a path.",
            "model",
            ModelOpen,
            self.open_model,
            effect="write",
            host="page",
            approval="once",
        )

        self.register(
            "model_inspect",
            "Inspect the connected project's current model, hierarchy and selection; use the returned model_ref for geometry.",
            "model",
            ModelInspect,
            self.inspect_model,
            host="page",
        )

        self.register(
            "geometry_inspect",
            "Read live geometry or a specific native station without changing the model. Use parameter_names for exact values; without a section, repeated station names return every match plus ambiguous_parameter_names. Use parameter_query for bounded substring discovery, and discover station IDs before editing. Length units and driver choices are not inferred.",
            "model",
            GeometryInspect,
            self.inspect_geometry,
            host="page",
            validator=self.validate_live_geometry,
        )


        self.register(
            "analysis_get_run",
            "Read one project-owned sweep by run_id, or a native-analysis receipt by artifact id. Returns design_binding, coefficient samples, reference values and metrics.pitch_slope directly.",
            "analysis",
            RunGet,
            self.get_run,
        )

        self.register(
            "analysis_list",
            "Find reusable sweeps and native-analysis receipts. For the current model pass model_ref. For dCm/dalpha pass required_metric=pitch_slope. Native rows point to an artifact_ref for vsp_inspect(action='artifact'). If none match, submit a new sweep.",
            "analysis",
            RunList,
            self.list_runs,
        )


        self.register(
            "evidence_verify",
            "Check explicit geometry parameter readback or a specific sweep record; report insufficient evidence when provenance or units are unknown.",
            "verifier",
            EvidenceVerify,
            self.verify,
        )

        self.register(
            "artifact_build_report",
            "Build HTML from explicitly selected completed sweep artifact references only; missing and unverified evidence stays marked.",
            "report",
            ReportBuild,
            self.build_report,
            effect="artifact",
        )

        self.register(
            "artifact_get",
            "Read a project-owned artifact with an optional bounded Unicode-character range; JSON artifacts also accept a dotted query such as data.stability[0].fields.CL_Total. Some binary types only provide metadata.",
            "report",
            ArtifactGet,
            self.open_artifact,
        )


def register_engineering_tools(
    registry: Registry, runtime: Any, project_id: str, browser_call: Callable
) -> None:
    EngineeringTools(registry, runtime, project_id, browser_call).register_all()
