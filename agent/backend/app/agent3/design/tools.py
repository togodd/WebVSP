"""Compose design tool handlers around one run context."""

from __future__ import annotations


from typing import Any, Callable


from pydantic import BaseModel, ValidationError

from app.agent3.engineering_tools import (
    ScopeError,
    _failure,
)


from app.agent3.models import ToolResult, ToolSpec


from app.agent3.tools import Registry


from app.agent3.design.contracts import (
    Snapshot,
    CreateCandidate,
    EditComponent,
    ListCandidates,
    CompareCandidates,
    CandidateRef,
    InspectCandidate,
    NewBase,
)

from .context import ContextTools
from .operations import OperationsTools
from .comparison import ComparisonTools
from .inspection import InspectionTools


class DesignTools(ContextTools, OperationsTools, ComparisonTools, InspectionTools):
    def __init__(self, registry, runtime, project_id, browser_call=None):
        self.registry = registry
        self.runtime = runtime
        self.project_id = project_id
        self.state = runtime.state
        self.browser_call = browser_call

    def register(
        self,
        name: str,
        schema: type[BaseModel],
        handler: Callable,
        description: str,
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
            if schema is CreateCandidate:
                ref = raw.get("base_ref")
                if isinstance(ref, str) and ref.strip().startswith("model_"):
                    return _failure(
                        ScopeError(
                            "BASE_REF_REQUIRED",
                            "A live model_ref is not a frozen base_ref.",
                            "Call vsp_base(action='live', model_ref=...), then pass its returned base_ref to vsp_design(action='create').",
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
                if name in {'vsp_analyze', 'vsp_trim', 'vsp_study'} or (
                        name == 'vsp_python' and validated.max_solver_launches > 0):
                    from app.agent3.vision_gate import require_visual_ready
                    source = self.project_snapshot(validated.snapshot_ref)
                    require_visual_ready(self.runtime, self.project_id, source.content_hash)
                return handler(validated)
            except ScopeError as error:
                return _failure(error)

        parameters = schema.model_json_schema()
        self.registry.register(
            ToolSpec(
                name=name,
                family="design",
                description=description,
                parameters=parameters,
                **kwargs,
            ),
            run, validator=schema.model_validate,
        )

    def register_all(self):
        from .multidisciplinary import NativeModesInput, modes
        self.register("vsp_dynamic_modes", NativeModesInput, lambda a: modes(self,a),
            "Compute local rigid-body 6-DOF modes from project-owned, identical-snapshot native MassProps and VSPAERO -stab evidence. Requires SI interpretation, actual mass CG equal to moment reference, all perturbations converged and force/moment trim. Returns state matrix and modal participation; refuses untrimmed/ambiguous data. No flight-control/aeroelastic or certification claim.",
            effect="artifact", approval="auto")
        from .study_tool import StudyInput, TrimInput, execute as study
        self.register("vsp_study", StudyInput, lambda a: study(self, a),
            "Study frozen native parameters. Grid requires objective and variables[].points; set points to the requested grid size. VLM: geom_set=-1, thin_geom_set=named lifting set; inherit valid frozen settings. Use native parameter IDs. Metrics: cl/cd/cmy/ld, two-alpha static_margin, or TotalArea/TotalSpan with metric_geometry_id (no solves). Returns samples, residuals and selected candidate without applying live.",
            host="page", effect="artifact", approval="auto", timeout_s=300)
        self.register("vsp_trim", TrimInput, lambda a: study(self, a),
            "Solve CL=required_cl and CMy=0 by bounded alpha and native pitch-group deflection. Inherit valid frozen flow and sets. Use requested max_evaluations and max_log10_residual. When wake is unspecified, try wake_iterations=24 for trim. Return independent residuals and preserve failures. Avoid identical reruns.",
            host="page", effect="artifact", approval="auto", timeout_s=180)
        from .render_tool import RenderInput, execute as render_views
        self.register("vsp_render", RenderInput, lambda a: render_views(self, a),
            "Render a frozen snapshot as native top/side/front/isometric orthographic PNG with a dimension grid. Explicit length units required. Optional CG/NP are supplied native coordinates, not inferred physics. Returns an image artifact for human review; does not edit the live model.",
            host="page", effect="artifact", approval="auto", timeout_s=180)
        from .analysis_tool import AnalyzeInput, execute as analyze_native
        self.register("vsp_analyze", AnalyzeInput, lambda a: analyze_native(self, a),
            "Analyze frozen snapshot. Use options.analysis alone for one modality. Batch comp_mass + vspaero_sweep with options.mass and conditions. Sweep conditions={alpha_start_deg,alpha_end_deg,alpha_points}; MachStart/BetaStart go in settings. Stability defaults to alpha=0, up to five points. Explicit Sref/bref/cref imply RefFlag=0. comp_mass needs mass (stored: length_unit='m', mass_mode='stored', stored_mass_unit='kg'; effective_solid: density per geometry ID). Keep parasite_drag settings separate (SI: LengthUnit=2, VelocityUnit=1, AltLengthUnit=1, FreestreamPropChoice=0, Vinf/Altitude/Sref). For wave_drag use only inputs.Mach={type:'double',values:[Mach]} unless other native inputs are requested. Planar_slice/projection can use defaults. Do not invent unit setters or Sref for these. Blade_element uses inputs.PropID={type:'string',values:[geom_id]}. Each CAD export uses export_format. Read verified products and digests; identical flow solves reuse.",
            host="page", effect="artifact", approval="auto", timeout_s=300)
        from .python_tool import PythonInput, execute
        self.register("vsp_python", PythonInput, lambda a: execute(self, a),
            "Run openvsp/numpy/scipy on frozen snapshot_ref in isolation. Returns compact stdout/readback and a new candidate; full evidence is an artifact. Use typed inspect/design/compare for native reads and small edits. vk is preimported; load openvsp-native-modeling for signatures. Only the .vsp3 persists between calls. Globals and temporary files are fresh; network/storage are blocked. Native solver dispatches count toward the task budget.",
            host="page", effect="artifact", approval="auto", timeout_s=300)

        self.register(
            "design_snapshot",
            Snapshot,
            self.snapshot,
            "Freeze the model currently open in the tab (even when empty) without changing it. Use this only when the user wants to modify or analyse that open model; for a brand-new design from requirements use vsp_base(action='blank') instead. Pass model_ref from vsp_inspect(action='live').",
            host="page",
            effect="artifact",
        )

        self.register(
            "design_new_base",
            NewBase,
            self.new_base,
            "Start a brand-new design from an EMPTY isolated vehicle. Use this for forward design from requirements so the currently open tab model is neither read nor treated as the baseline; then create candidates from the returned base_ref and promote one with workspace(action='apply_live').",
            host="page",
            effect="artifact",
        )

        self.register(
            "design_candidate_create",
            CreateCandidate,
            self.create,
            "Build an isolated .vsp3 variant using ordered native operations. No live model edit or solver; displays the candidate and attempts an intermediate workspace archive. Read back the exact requested part, station, parameter, previous and actual value before saving. A recomputed value can differ from the request; an archive is not delivery to the user's path.",
            host="page",
            effect="artifact",
        )

        self.register(
            "design_component_edit",
            EditComponent,
            self.edit,
            "Edit an existing candidate in place and get a NEW version: batch up to 32 set_parameter / set_airfoil / "
            "add_section / delete_section operations "
            "against the geometries that already exist, in one isolated build with per-value readback. Use vsp_inspect(action='candidate') "
            "first to read the exact parameter names, groups, active flags and limits; a failure names the offending parameter and "
            "its native limits. The result keeps lineage (derived_from) and is archived to the workspace.",
            host="page",
            effect="artifact",
        )


        self.register(
            "design_candidate_list",
            ListCandidates,
            self.list_candidates,
            "List stored candidates in the current project; candidates have no implicit scores.",
            effect="read",
        )

        self.register(
            "design_candidate_compare",
            CompareCandidates,
            self.compare,
            "Diff frozen models numerically by geometry identity and hierarchy path. geometry_seen/complete report coverage. Pair evidence_a/b for native comp_mass, sweep, stability or native-coupled mission receipts; legacy sweeps use run_a/b. Coefficient deltas require matching solver builds, flow, references and convergence; incompatible evidence returns values and a reason without deltas.",
            effect="read",
        )

        self.register(
            "design_candidate_inspect",
            InspectCandidate,
            self.inspect,
            "Read a frozen candidate or base snapshot's native geometry tree, cross-section indices and numeric parameter catalogue. To learn what a geometry type accepts, call this ONCE with parameter_names listing the 6–16 names you need (for a wing: TotalSpan, TotalArea, Root_Chord, Tip_Chord, Taper, Sweep, X_Rel_Location, Z_Rel_Location) instead of probing them one by one; a name that does not exist is reported in unmatched_parameter_names, and a name shared by several panels returns every match plus ambiguous_parameter_names. Use section or parameter_ref to disambiguate. Request 1-16 exact parameter_names together to reduce round trips, or use parameter_query for substring search. After creating a default shape, inspect it before editing. When rebuilding new geometry from the original base, use discovered names/groups with local refs rather than prior candidate IDs.",
            host="page",
            effect="read",
        )



        self.register(
            "design_candidate_apply",
            CandidateRef,
            self.apply,
            "Apply the exact stored candidate to the live model only after approval and only if its original live base still matches. Replaces the live model as an unsaved edit; does not write a workspace file.",
            host="page",
            effect="write",
            approval="once",
        )


def register_design_tools(registry: Registry, runtime: Any, project_id: str) -> None:
    DesignTools(registry, runtime, project_id).register_all()
