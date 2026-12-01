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
    AnalyzeCandidate,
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
                    )
                )
            if schema is CreateCandidate:
                ref = raw.get("base_ref")
                if isinstance(ref, str) and ref.strip().startswith("model_"):
                    return _failure(
                        ScopeError(
                            "BASE_REF_REQUIRED",
                            "A live model_ref is not a frozen base_ref.",
                            "Call design_snapshot(model_ref), then pass its returned base_ref to design_candidate_create.",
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
                        solver_launches=0,
                        solver_usage_verified=True,
                    )
                )
            try:
                return handler(validated)
            except ScopeError as error:
                return _failure(error)

        parameters = schema.model_json_schema()
        if schema in (CreateCandidate, EditComponent):
            from .model_schema import compact_design_schema
            parameters = compact_design_schema(parameters, edit=schema is EditComponent)
        self.registry.register(
            ToolSpec(
                name=name,
                family="design",
                description=description,
                parameters=parameters,
                **kwargs,
            ),
            run,
        )

    def register_all(self):
        from .multidisciplinary import NativeModesInput, modes
        self.register("vsp_dynamic_modes", NativeModesInput, lambda a: modes(self,a),
            "Compute local rigid-body 6-DOF modes from project-owned, identical-snapshot native MassProps and VSPAERO -stab evidence. Requires SI interpretation, actual mass CG equal to moment reference, all perturbations converged and force/moment trim. Returns state matrix and modal participation; refuses untrimmed/ambiguous data. No flight-control/aeroelastic or certification claim.",
            effect="artifact", approval="auto")
        from .study_tool import StudyInput, TrimInput, execute as study
        self.register("vsp_design_study", StudyInput, lambda a: study(self, a),
            "Run one bounded native parameter study: grid or constrained min/max (up to two variables), or one-variable bracketed target. Metrics: cl/cd/cmy/ld, two-alpha static_margin, or native TotalArea/TotalSpan with metric_geometry_id. Geometry-only objectives skip the solver; aerodynamic samples require convergence and reuse geometry for alpha-only changes. Frozen-source parameters always read back. Returns actual samples and selected candidate, never applies live.",
            host="page", effect="artifact", approval="auto", timeout_s=300)
        self.register("vsp_trim_solve", TrimInput, lambda a: study(self, a),
            "Solve CL=required_cl and CMy=0 with bounded Newton-Secant updates of alpha and one active native control group. Inherits frozen GeomSet/ThinGeomSet unless explicitly overridden; wake_iterations defaults to 8. Returns the best verified trim candidate, residuals, Jacobian and control margin; never claims trim without tolerance.",
            host="page", effect="artifact", approval="auto", timeout_s=180)
        from .render_tool import RenderInput, execute as render_views
        self.register("vsp_render_views", RenderInput, lambda a: render_views(self, a),
            "Render a frozen snapshot as native top/side/front/isometric orthographic PNG with a dimension grid. Explicit length units required. Optional CG/NP are supplied native coordinates, not inferred physics. Returns an image artifact for human review; does not edit the live model.",
            host="page", effect="artifact", approval="auto", timeout_s=180)
        from .analysis_tool import AnalyzeInput, execute as analyze_native
        self.register("vsp_analyze", AnalyzeInput, lambda a: analyze_native(self, a),
            "Analyze frozen snapshot. options.analysis: VSPAERO sweep/stability, mass, parasite/wave drag, blade_element, surface_intersection, FEA or CAD export. analyses batches modalities using shared options; keep parasite settings separate from VSPAERO. sweep conditions={alpha_start_deg,alpha_end_deg,alpha_points}; MachStart/BetaStart go in settings, not conditions; stability defaults to alpha=0 and accepts up to five alpha points, comp_mass needs explicit mass (after set_mass_props use length_unit='m', mass_mode='stored', stored_mass_unit='kg'; effective_solid requires densities keyed by every geom ID, no default wildcard), and explicit Sref/bref/cref imply RefFlag=0. parasite_drag accepts native settings (SI: LengthUnit=2, VelocityUnit=1, AltLengthUnit=1, FreestreamPropChoice=0, Vinf/Altitude/Sref; omit Mach/Re_L since atmosphere derives them); other non-VSPAERO settings require typed inputs. blade_element needs inputs.PropID as one native geom-ID string. export_cad verifies non-empty products directly. Use digests and artifact metadata; identical solves reuse. Raw results do not certify flight.",
            host="page", effect="artifact", approval="auto", timeout_s=300)
        from .python_tool import PythonInput, execute
        self.register("vsp_python", PythonInput, lambda a: execute(self, a),
            "Run openvsp/numpy/scipy Python on frozen snapshot_ref in an isolated engine; use vk.translate_geometry once and trust its receipt. Returns compact stdout/readback, candidate_ref and full python_evidence artifact; no live model/workspace. vk is pre-imported: "
            "vk.add_wing(name,span,area,taper=1,sweep_le_deg=0,dihedral_deg=0,twist_tip_deg=0,airfoil='2412',sym='xz',x=0,y=0,z=0,rotate_x=0)->dict; "
            "vk.add_wing_panels(name,[{span,root_chord,tip_chord,...}],sym)->dict; "
            "vk.add_fuselage(name,length,max_width=None,max_height=None,x=0,y=0,z=0,nose_type='point',tail_type='point',sections=None,sym='none')->dict; optional sections=[{x,width,height,shape}],2..64; "
            "vk.add_prop(name,diameter,blades,x,y,z,normal,rpm,ct,cp); "
            "vk.add_control_surface(geom_id,name,u_start,u_end,chord_frac,mode,group_name); "
            "vk.write_naca4_dat(path,code='0012',points=81)->dict; "
            "vk.set_airfoil(geom_id,spec='/work/a.dat'|{'file':...}|'0012',stations=None); vk.set_mass_props(geom_id,mass_kg=,density=,mass_area=,cg=,shell=); "
            "vk.vspaero_settings(); vk.configure_vspaero(mode='vlm|hybrid|panel',**settings); vk.model_summary(); vk.airfoil_profile(geom_id,station,include_points); vk.translate_geometry(geom_id,dx,dy,dz); vk.find_api(k); "
            "Prefer VLM + ParasiteDrag for concept wing/body models. Hybrid is for explicitly requested thick/thin coupling. Concept sweep: 4-5 alpha points, WakeNumIter=5-8; use exact requested alphas. Trim inherits frozen geometry sets. Use documented signatures, not dir/getsource probes. add_* returns dict: gid=vk.add_wing(...)['geom_id']; pass gid strings to set_airfoil/add_control_surface. XZ-mirrored native pitch gains are [+1,-1], roll [+1,+1] due to copy orientation. Every write is read back. Only the .vsp3 snapshot persists across calls; temporary /work files are fresh, so create and consume a .dat in the same script. Globals are fresh; packages persist. Network/storage blocked.",
            host="page", effect="artifact", approval="auto", timeout_s=300)
        from .comp_mass import CompMassInput, calculate
        self.register("geometry_comp_mass", CompMassInput, lambda a: calculate(self, a),
            "Compute native CompGeom area/volume and optional MassProps on a frozen model. For mass, use stored mode with explicit m/ft and kg/lbm model units to preserve shell/solid/point masses, or effective_solid with explicit kg/m3 densities for every nonblank geometry. No equipment/fuel/payload mass is inferred. Returns native approximation and assumptions.",
            host="page", effect="read", approval="auto", timeout_s=180)

        self.register(
            "design_snapshot",
            Snapshot,
            self.snapshot,
            "Freeze the model currently open in the tab (even when empty) without changing it. Use this only when the user wants to modify or analyse that open model; for a brand-new design from requirements use design_new_base instead. Pass model_ref from model_inspect.",
            host="page",
            effect="artifact",
        )

        self.register(
            "design_new_base",
            NewBase,
            self.new_base,
            "Start a brand-new design from an EMPTY isolated vehicle. Use this for forward design from requirements so the currently open tab model is neither read nor treated as the baseline; then create candidates from the returned base_ref and promote one with design_candidate_apply.",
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
            "against the geometries that already exist, in one isolated build with per-value readback. Use design_candidate_inspect "
            "first to read the exact parameter names, groups, active flags and limits; a failure names the offending parameter and "
            "its native limits. The result keeps lineage (derived_from) and is archived to the workspace.",
            host="page",
            effect="artifact",
        )

        for alias, target in (
            ("design_candidate_edit", "design_component_edit"),
            ("design_candidate_build", "design_candidate_create"),
            ("design_edit", "design_component_edit"),
            ("design_candidate_inspect_geometry", "design_candidate_inspect"),
        ):
            self.registry.alias(alias, target)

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
            "design_candidate_analyze",
            AnalyzeCandidate,
            self.analyze,
            "Run an isolated VSPAERO alpha sweep on a built candidate or a frozen base snapshot (use base_ref for the true baseline), optionally with explicit native solver settings. Wait for any earlier sweep to complete, then read actual evidence using analysis_get_run. Does not derive speed from Mach or vice versa, or edit either stored or live geometry.",
            host="page",
            effect="execute",
            approval="auto",
            cost="expensive",
        )

        self.register(
            "design_candidate_preview",
            CandidateRef,
            self.preview,
            "Show a read-only 3D view of the exact stored candidate in the connected browser. No solver or live model edit. Use when the user wants to see the candidate before deciding whether to apply it.",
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
