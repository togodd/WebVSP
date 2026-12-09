---
name: openvsp-native-modeling
description: Builds native geometry, detailed external OML, controls, mass and solver settings.
version: 7.0.0
allowed-tools: []
---

# Native modeling

## Existing complex `.vsp3` retrofit (fast path)

1. Call `workspace(action="freeze_live")` directly (omit `model_ref` to auto-bind the open model).
2. Call `vsp_inspect(action="candidate", candidate_ref=base_ref, include=["sets"])` once — the native receipt already returns `geometries` (with headline dimensions & drivers), `sets`, `vehicle_summary.control_groups`, `vspaero_brief`, `adv_links`, `var_presets`, and `modes`. Do **not** probe `vsp_inspect(action="live")` repeatedly or run `vsp_python` just to inspect links/presets/modes.
3. For localized parameter changes, call `vsp_edit(candidate_ref=base_ref, ...)` — its receipt automatically returns `adv_link_readback` (every post-update `AdvLink` output value) and `configuration_counts` (`geoms`, `adv_links`, `var_preset_groups`, `modes`). For new sets/modes/controls/parts, do all additions in **one** `vsp_python` script inside `with vk.batch():`. Note exact OpenVSP 3.55.0 SWIG idioms: `vsp.FindGeoms()` lists all geom IDs (not `GetGeomVec`/`GetGeomCount`), `vsp.FindGeom(name, 0)` takes index `0`, and `vsp.GetXSecSurfIDVec(gid)` / `vsp.GetNumXSec(surf_id)` are module functions on `vsp` (IDs are strings, never objects).
4. Save once with `workspace(action="save_candidate", ...)`. When `design_ledger(action="buildup")` is requested, run `vsp_analyze(snapshot_ref=..., analyses=["comp_mass","parasite_drag"])` first (~1s) to read exact native `CG` and ISA `(Mach, Rho, Re_L*cref)`, then run `vsp_analyze(snapshot_ref=..., analyses=["vspaero_sweep","vspaero_stability"])` with that exact `Xcg/Ycg/Zcg` and flow (and `vspaero_stability` at `alpha_points=1` on the target cruise alpha!) so `design_ledger(buildup)` closes on the first call with zero reruns. Otherwise run all requested analyses in one parallel `vsp_analyze` call.

Use `workspace(action="freeze_live")` and `vsp_edit(candidate_ref=base_ref)`
for localized changes on an open model. Review the native readback and apply in the
workbench. When the live model changes, rebase edits that have verifiable previous
values. Rebase checks both endpoint values and the native dependency graph before replaying a parameter link. Use isolated Python for topology changes.

Use `vsp_python` with the shared `vspkit` for new topology and complex additions to a
frozen model. Start from a blank base for new designs. Include explicit imports so
the delivered script can run in the traditional Python console. Open the script from
the deliverable or save it in `/work`. Save a native model with
`workspace(action="save_candidate")`, and use the resulting snapshot for analyses.

Query `vsp_inspect(action="python_api", module="vspkit", query="add_wing")` only
for helpers not already listed in `multiphysics-quickref.md` or when a call raises
`TypeError`. Use `module="openvsp"` to check available names. On a
frozen model use `vsp_inspect(action="candidate", candidate_ref=..., geometry_id=...,
parameter_query=...)` or use `container_name` instead of `geometry_id`. Inspect
native links with `include=["links"]`, and inspect geometry sets with `include=["sets"]`.

## Build a conventional civil concept in one script

Use `workspace(action="freeze_blank")` without a `model_ref`, then **one** comprehensive `vsp_python` script inside `with vk.batch():` (do NOT call `python_api` for helpers listed below — if needed, query multiple comma-separated names in 1 call like `query="add_pod,add_wing_panels"` — never call non-existent `vsp.SetVSPAERODefaults`, and never re-run identical scripts; read full `stdout` via `vsp_inspect(action="artifact", artifact_ref=..., query="stdout", range={"start": 0, "length": 4000})`). Key high-fidelity `vspkit` builders & return keys:
- `vk.add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0, sections=None, sym="none", parent="")` → `{geom_id, length, bbox}`. **IMPORTANT**: `sections` `x` MUST be **component-local `0..length`** (starting at `0.0`, ending at `length`), while `x=, y=, z=` place the body in world/parent coords! Shapes: `point | circle | ellipse | super_ellipse | rounded_rect`; optional `y`/`z` shift station centerlines in meters. Prefer `vk.add_fuselage(..., sections=...)` over `vk.add_pod` for elliptical canopies (`canopy_width < local_fuselage_width`) and chin intakes.
- `vk.add_pod(name, length, max_width, x=0.0, y=0.0, z=0.0, sym="none", parent="")` → `{geom_id, copies, bbox}`. Pass **`sym="xz"`** for paired left/right wingtip rails, nacelles, or underwing pods so both sides exist and `Y_CG = 0`!
- `vk.add_wing_panels(name, panels, sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, parent="")` → `{geom_id, span, area, aspect_ratio, tip_le_xyz, tip_te_xyz, bbox, panel_parms}`. Each panel is `{"span": total_panel_span, "root_chord": ..., "tip_chord": ..., "sweep_le_deg": ..., "dihedral_deg": ..., "twist_deg": ..., "airfoil": "64A204"}` (adjacent `tip_chord == next root_chord`; `airfoil` accepts NACA 4/5/6-series strings like `"2412"`, `"0004"`, `"64A204"`, `"64A004"`, `"biconvex"`, or CST dicts). Position wingtip rails directly from returned `wing["tip_le_xyz"]` so rails align flush with zero manual trig!
- `vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, parent="", root_twist_deg=None, twist_location=None, cap_root=None, cap_tip=None, tess_u=None, tess_w=None, rot_n=None, rotate_y=0.0, rotate_z=0.0)` → `{geom_id, span, area, aspect_ratio, tip_le_xyz, tip_te_xyz, bbox}`. Single vertical fin: `rotate_x=90, sym="none"`; paired canted ventral fins: `rotate_x=-105, sym="xz"`; 4-way cruciform tailsitter vanes: `sym="rot_x", rot_n=4`.
- `vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch"|"roll"|"yaw"|"elevon"|"ruddervator", gains=None)` (`ruddervator` binds paired V-tail pitch+yaw groups; `gains=[...]` sets explicit per-copy gains for axial `copies > 2`) and `vk.geometry_set(name, members)` → `set_index` (user sets start at 3). `vk.configure_vspaero(mode="vlm")` keeps `PROP` actuator disks in `ThinGeomSet` alongside wings and supports `prop_blades_mode`, `ground_effect_toggle/ground_effect`, `stall_model`, `hover_ramp_flag/hover_ramp`, and unsteady timestep parameters.
- Multi-aircraft component helpers: `vk.add_flow_duct(..., airfoil="2412"|{"upper":...,"lower":...}, rotation=(rx,ry,rz))`, `vk.add_ducted_rotor(..., axial_fraction=..., axial_offset=..., hub_diameter=...)`, `vk.add_loft_body(..., rotation=..., sections=[..., {"shape":"edit_curve","edit_curve":{"curve_type":"pchip"}}])`, `vk.add_conformal_bay(..., v1_trim=..., v2_trim=..., trim_type="u"|"l"|"eta")`, and `vk.audit_geometry(pairs=[{..., mode:"external"|"packaging"|"swept_volume"}], checks=[{mode:"ground_clearance"|"tail_strike"|"tipback"|"tipover"|"risk_angle"|"visibility", ...}])`.
- `vk.set_mass_props(geom_id, mass_kg=..., cg=[dx_local, dy_local, dz_local])` → `{copies, total_point_mass, cg, cg_warning?}` (**component-local** offsets from `X_Rel_Location/Y/Z`, NEVER world coords; `mass_kg` is automatically divided across symmetry `copies`).
- **Visual-refinement discipline (Dual-Track)**:
  - **Fast Conceptual Mode** (1–2 rounds): for rapid parametric screening, call standalone `vsp_render(snapshot_ref=..., annotations={"length_unit": "m"})` once, inspect BOTH the 4-view PNG and `geometry_audit`, consolidate fixes in 1 rebuild, then solve.
  - **Professional Detailed OML Mode** (Pure Forward Zero-to-One Inside-Out Design OR Calibrated 3-View Blueprint Alignment): load `references/detailed-oml-modeling.md` (and `references/blueprint-alignment.md` when calibrated blueprints are active). Follow Stage 0–4 strictly:
    - **Stage 0**: Derive $S_{\text{ref}}, b, \bar{c}, V_{\text{fuel}}$ and propulsion duct areas ($A_0, A_{\text{th}}, A_{\text{hi}}/A_{\text{th}}\approx 1.15\text{–}1.25, A_e$) before writing geometry.
    - **Stage 1 (Dual-Set Inside-Out Skeleton)**: ALWAYS separate internal hard packaging envelopes (`pkg_set = vk.geometry_set("Packaging", [...])` for cockpit/human, radar, payload/weapons bay, fuel/battery, engine core, stowed landing gear) from external aerodynamic skin (`oml_set = vk.geometry_set("External_OML", [...])`).
    - **Stage 2 (Skinning / EditCurve / BlendWingSect Tight OML)**: Wrap fuselage tightly around packaging via `vk.add_loft_body(..., sections=[..., {"skinning": {...}}])` / `vk.set_xsec_skinning` / `vk.add_skin_spine` / `vk.convert_xsec_to_edit`; build blended wings, LERX, and blended winglets via `vk.add_multi_wing` + `vk.set_airfoil_modifiers`; verify zero protrusion using `vsp_render(snapshot_ref=..., annotations={"length_unit": "m", "view_preset": "detail_4view", "style": "xray", "highlight_geoms": ["Packaging"]})` + `vk.audit_geometry(pairs=[{"a": pkg, "b": fuselage, "mode": "packaging"}])`.
    - **Stage 3 (Flow-Through Propulsion, Surface Attachment & Area Ruling)**: Build flow-through inlets/nozzles with `vk.add_flow_duct` / `vk.add_stack_preset` + `vk.set_negative_volume` + `chevron`, attach pylons/nacelles/fairings cleanly via `vk.attach_to_surface` (inherits parent symmetry cleanly without overlapping duplicates), link master dimensions via `vk.add_adv_link` (and optional `vk.add_var_preset`), and inspect `vsp_render(snapshot_ref=..., annotations={"length_unit": "m", "view_preset": "section_sheet", "area_ruling_ref": "sears_haack", "exclude_geoms": ["Packaging"], "audit_level": "detailed"})` for transonic/supersonic area ruling.
    - **Stage 4 (Microscopic Visual Acceptance & Clean External OML Closure)**: Verify `vsp_render(snapshot_ref=..., annotations={"length_unit": "m", "view_preset": "detail_4view", "style": "shaded_wireframe", "exclude_geoms": ["Packaging"], "audit_level": "detailed"})` (`seam_audit`/`mesh_quality`/`slice_audit`, plus `blueprint_overlay` when calibrated). Pass `oml_set` explicitly to `comp_mass` (`mass.geom_set`), `parasite_drag` (`batch_options={"parasite_drag": {"settings": {"GeomSet": oml_set, ...}}}`), and `wave_drag` (`batch_options={"wave_drag": {"inputs": {"Set": {"type": "int", "values": [oml_set]}, ...}}}`); `vk.configure_vspaero` automatically excludes the `"Packaging"` Set and allocates `"WebVSP_External_OML"` in panel mode.

```python
import openvsp as vsp
import vspkit as vk

with vk.batch():
    wing = vk.add_wing("Wing", span=4.0, area=2.2, taper=0.6, x=0.8, dihedral_deg=0.0)["geom_id"]
    tail = vk.add_wing("Tail", span=1.5, area=0.45, x=2.8)["geom_id"]
    fin = vk.add_wing("Fin", span=0.65, area=0.26, x=2.7, rotate_x=90, sym="none")["geom_id"]
    body = vk.add_fuselage("Body", length=3.3, max_width=0.25, max_height=0.30)["geom_id"]
    vk.add_control_surface(tail, "Elevator", mode="pitch")
    vk.add_control_surface(fin, "Rudder", mode="yaw")
    lifting = vk.geometry_set("Lifting surfaces", (wing, tail, fin))
    for geom, mass in ((wing, 3.0), (tail, 0.7), (fin, 0.3), (body, 8.0)):
        vk.set_mass_props(geom, mass_kg=mass)
    # Only bind a Mode (`vk.add_mode` + `vk.bind_vspaero_mode`) for multi-configuration/eVTOL models;
    # when UseMode=1 is active, omit GeomSet/ThinGeomSet in vsp_analyze and pass mode_id instead!
    vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=lifting, Sref=2.2, bref=4.0, cref=0.6,
                         Xcg=1.0, MachStart=0.1, ReCref=1e6, Vinf=30, Rho=1.225, RefFlag=0)
```

Pass `projected_span` to `add_wing` when `TotalProjectedSpan` is specified. The
helper uses native projection and verifies the final projected span and area.
Use `sym="none"` and `rotate_x=90` for a one-sided vertical tail.
Use `parent` for a part attached in its parent's component frame. Set
`normal=(0,0,1)` for a vertical propeller in that frame. Pass `rpm/ct/cp` together
for a prescribed disk. A disk receipt records prescribed inputs.
Keep prescribed disks in the selected VSPAERO sets to preserve their RPM and
coefficients. Use explicit disjoint `GeomSet` and `ThinGeomSet` membership.

Save once with `workspace(action="save_candidate")`; the returned path, status and durable SHA are the save evidence. Do not call `workspace(action="receipt")` with candidate/path fields; only use that action with its returned `operation_ref` if a write is genuinely uncertain. Run every requested analysis against the saved candidate snapshot, not the blank base or live model.

## Compare two candidates

1. Confirm unresolved hard mission requirements before modeling. Freeze one blank base. Run the full script once on that base for A; run it independently again on the same base for B with the intended design changes. Do not continue building on A's result or reuse its geometry IDs for B.
2. Call `workspace(action="save_candidate")` separately for each new candidate, with distinct user-requested paths. Keep both durable receipts and snapshot hashes.
3. Run `vsp_analyze` with `analysis="vspaero_sweep"` on each saved candidate, using the same flow, alpha conditions, reference dimensions and thin-only geometry policy. Call `vsp_compare(action="candidates", candidate_a=..., candidate_b=..., evidence_a=..., evidence_b=...)` with both candidate refs and the corresponding sweep artifact refs. Choose only one target (`alpha` or `required_cl`, or omit both). Report measured differences with residuals and limitations.

## Native readback and solver guardrails

Use receipt IDs with `GetGeomName`/`GetGeomTypeName`; never call `vsp.GetGeom`. Resolve by name after reopen. Thin-only VLM uses `GeomSet=-1`, `ThinGeomSet=<lifting-only set>`, and `RefFlag=0` with explicit positive `Sref/bref/cref`. Never add the thick fuselage to `GeomSet` for this sweep. When reference dimensions are prescribed, pass them in `options.settings` with `RefFlag=0`. Set alpha only through `vsp_analyze` conditions (`alpha_start_deg`, `alpha_end_deg`, `alpha_points`); omit `AlphaStart` from `vk.configure_vspaero`. Routine sweeps use `WakeNumIter=16..32`; the bounded WASM contract caps it at 64. For non-finite `CLtot`, reject the result and check the effective sets, manual reference flag and positive reference values before a corrected rerun. Never resubmit identical inputs.

Use `mode="elevon"` for paired pitch/roll; fins use `rotate_x=90, sym="none"`, and vertical props use `normal=(0,0,1)`. For richer component modeling use `add_loft_body`, `add_multi_wing`, `add_flow_duct`, `add_ducted_rotor`, `add_joint`, `add_conformal_bay`, and `audit_geometry`; signatures are in `references/component-primitives.md`. For `HINGE → BOR → PROP`, verify native parent, two poses, direction and clearance. If CSP rejects Python, use a local `vsp_edit` and report missing native evidence.

## Batching, Programmatic Tool Calling, Kulfan CST airfoils, and visual self-check

- **Programmatic Tool Calling**: perform CST airfoil write + `with vk.batch():` full topology/controls/mass/`ModeMgr` construction + `vk.configure_vspaero(...)` (+ bounded `vk.trim(...)` when needed) in **one** `vsp_python` call instead of fragmented edits. Pass `decision_note` to record lineage rationale.
- **Orthographic visual self-check**: after building a new topology or major geometric revision, call standalone `vsp_render(snapshot_ref=..., annotations={"length_unit": "m"})` to inspect top/side/front/iso geometry proportions and its deterministic `geometry_audit` before solving.
- Wrap multi-wing/multi-section/mass/VSPAERO setup inside `with vk.batch():` to collapse Pyodide↔WASM cross-thread roundtrips into C++ `liveApiBatch` calls (degrades transparently to direct native calls on Native Sidecar / desktop OpenVSP).
- Pass `kulfan_parameters` from `design_ledger(action="airfoil")` directly to `vk.set_airfoil(geom, kulfan_parameters)` or wing `airfoil=kulfan_parameters`. If editing `XS_CST_AIRFOIL` with low-level `vsp` APIs, always set `ContLERad=0` via `vsp.GetXSecParm(xsec_id, "ContLERad")` before `SetUpperCST`/`SetLowerCST` so OpenVSP `CheckLERad()` does not overwrite asymmetric lower leading-edge weights.
- Structural wing parameters (`Sym_Planar_Flag` before `SetDriverGroup`) require `vsp.SetParmValUpdate` (`SetFromDevice`) rather than bare `SetParmVal`.
- Native SWIG `openvsp` does not expose `GetVSPAEROSettingsID()`; always use `vk.vspaero_settings()` / `vk.configure_vspaero()` or `vsp.FindContainer("VSPAEROSettings", 0)`.
- For multi-modality analysis on the resulting snapshot, call ONE parallel `vsp_analyze` using `options` + `batch_options`:
  `vsp_analyze(snapshot_ref=..., analyses=["comp_mass","parasite_drag","wave_drag"], options={"analysis":"parasite_drag","mass":{"length_unit":"m","mass_mode":"stored","stored_mass_unit":"kg"},"settings":{"LengthUnit":2,"VelocityUnit":1,"AltLengthUnit":1,"FreestreamPropChoice":0,"Altitude":11000,"Vinf":177.0,"Sref":27.87,"RefFlag":0}}, batch_options={"wave_drag":{"inputs":{"Mach":{"type":"double","values":[1.6]},"Sref":{"type":"double","values":[27.87]}}}})` (always include explicit `Altitude` in meters when `AltLengthUnit=1`, use `VelocityUnit=1` + `Vinf` in m/s for SI buildup or pass `Mach` WITHOUT `VelocityUnit=1` for Mach-unit standalone drag, and pass `Sref` to `wave_drag`!).

References: parameters.md, geometry-patterns.md, component-primitives.md, recipes.md, detailed-oml-modeling.md, blueprint-alignment.md.
