---
name: aero-stability-analysis
description: Select and validate native VSPAERO, drag, section/projection, propeller and stability analyses, bounded trim/studies, and evidence coupled flight dynamics.
version: 6.5.2
allowed-tools: []
---

# Aerodynamics and stability

Use after a frozen snapshot exists and a flow, reference or stability question is explicit.
Use Ambiance in Python for atmospheric conditions and keep screening assumptions separate from native evidence.

For an existing `.vsp3`, inspect the saved VSPAERO geometry sets, reference and operating
conditions first. Omit `conditions` to use the saved alpha grid and pass only requested
overrides in `settings` or `flight_grid`. Report inherited and overridden values from
the native receipt. Mode-based geometry or CG selection requires switching the model to
sets before this workflow. In fixed-wake mode leave `WakeNumIter` unset.

For a thin-only VLM, use `GeomSet=-1` and `ThinGeomSet=<lifting-only set>` with explicit
`Sref/bref/cref` and `RefFlag=0`. Never put a thick fuselage/body into `GeomSet` for a
thin VLM sweep. When an existing model has no lifting-only set (e.g. `ThinGeomSet=1` "Shown"
contains a fuselage), create user set `set_index=3` (`name="LiftingThin"`, user sets start at 3)
on wings/tails ONLY using `vsp_edit(operations=[{kind:"set_geom_set", target:{geometry_id:...},
set_index:3, name:"LiftingThin", enabled:true}])` or `vk.geometry_set("LiftingThin", [...])`,
and pass the **NEW returned `candidate_ref`** as `snapshot_ref` to `vsp_analyze` with
`GeomSet=-1, ThinGeomSet=3`. Set alpha in `vsp_analyze` conditions; omit `AlphaStart` from the
native configuration. For `vspaero_stability` (max 5 AoA points), prefer single-point trim
stability (`alpha_points=1`, `alpha_start_deg == alpha_end_deg`, e.g. `2°`, `WakeNumIter=16`) —
it runs 10–30× faster with tighter convergence than 5-point sweeps — and ALWAYS pass
`settings.Xcg/Ycg/Zcg` from `comp_mass` (or read `mass_cg_reconciliation.static_margin_at_mass_cg`
from the receipt; never leave `Xcg=0` or hand-subtract `Xnp - Xcg`). Batch compatible
`comp_mass` + `vspaero_sweep` with `analyses` and
put mass options under `options.mass`, or run separately if a solver failure might
hide the mass receipt. For stored masses declare `length_unit="m"`,
`mass_mode="stored"`, and `stored_mass_unit="kg"` when those are the model units.

If `CLtot` is non-finite, the returned coefficients are unusable. Inspect the frozen
model and confirm `GeomSet=-1`, `ThinGeomSet=3` (or the actual lifting-only set),
`RefFlag=0` and positive `Sref`, `bref`, `cref`; remove thick bodies from the sweep.
If those are already correct, inspect intersections and geometry before a new solve.
Do not retry identical inputs or relax the residual gate.

For routine VLM sweeps use `WakeNumIter=16..32` (`24` for trim); values above 64 are rejected by the bounded WASM analysis contract rather than allowed to consume minutes of solver time. For candidate comparison, choose one explicit reference tuple (`Sref`, `bref`, `cref`, `Xcg`, `Ycg`, `Zcg`) for both candidates; do not recompute it separately from each wing. Use identical Mach, beta, Reynolds, speed, density and alpha conditions. When the user has not fixed sweep settings, start with a narrow grid around the intended operating point and `WakeNumIter=32`, `NumWakeNodes=16`; check every residual. Keep any user-specified grid and wake settings. If a point fails, do not compare its coefficients: inspect and rerun with a justified setting change only if the task allows it.

Use `vsp_analyze` for native derivatives and `vsp_python` with `vk.trim` or `vk.study` for bounded control and parameter studies on frozen models. Verify the selected result independently.
`log10(MaxResidual) <= -2` for every solve; exploratory thresholds remain exploratory. On extreme-sweep LERX/delta or closely-coupled configurations where wake roll-up limits VLM residual even over a clean attached alpha grid (-2..6 deg, WakeNumIter=24), run at most ONE diagnostic retry without rebuilding geometry; if finite physical coefficients remain exploratory, record the residual grade candidly in the report and proceed rather than looping.
Keep WaveDrag, ParasiteDrag, BEM, PlanarSlice and Projection distinct. WaveDrag does not
prove transonic performance; potential flow does not prove stall or closed-loop safety.
For `WaveDrag`, pass BOTH `Mach` and reference wing area `Sref` (e.g. `inputs={"Mach":{"type":"double","values":[1.6]},"Sref":{"type":"double","values":[27.87]}}`) so OpenVSP normalizes `CDWave` by your aircraft `Sref` rather than default `100.0`. For `ParasiteDrag` in SI ISA mode (`LengthUnit=2, AltLengthUnit=1, FreestreamPropChoice=0`), ALWAYS pass explicit `Altitude` in meters plus `Sref` and `RefFlag=0`, and pass either `VelocityUnit=1` + `Vinf` (m/s, required for `design_ledger` SI `buildup`) OR `Mach` alone without `VelocityUnit=1` (sets `VelocityUnit=6`, never pass both `Vinf` and `Mach`). BladeElement uses
`inputs.PropID={type:"string",values:[prop_id]}` and its BEM receipt describes geometry
only. Reuse only matching snapshot/flow/reference receipts and retain failures.

Native `MassProp` returns the full 6-component inertia tensor (`Ixx..Iyz`) and component breakdown; `vspaero_sweep` returns `VSPAERO_Load` spanwise/rotor distributions, `root_bending_moment_coeff`, `actuator_disks`, plus optional inline `cp_slices: {x?, y?, z?}` (via `vsploads -slice`) and native 2-DOF adjoint `trim: {cl_required, tolerance?, max_iterations?}` (requires 1 active pitch control group & 1 flight case); `vspaero_stability` (`stability_mode="6dof"`) returns static, damping (`Cl_p, Cm_q, Cn_r, Cl_r, Cn_p`), and control surface group derivatives (`CL_d, CD_d, CMm_d, CMl_d, CMn_d`). Additional native analyses available through `vsp_analyze`: `eminton_lord` (`X_vec`, `Area_vec` supersonic area-rule integral), `planar_slice` / `projection` with `vec3d` `Norm` / `Direction` (and `mode_id` on `projection`), `geometry_check` (all 20 OpenVSP `GeometryAnalysis` modes summarized structurally), and `fea_mesh` with same-process `fea_export_formats` (`calculix`, `nastran`, `gmsh`, `stl`, `mass`, `step`, `iges`). Feed aero/mass receipts into `design_ledger(action="buildup")` and `design_ledger(action="dynamics")` for MIL-F-8785C 4-DOF modal eigenvalues and full-envelope trim—never substitute fabricated inertia or damping values.

References: recipes.md, contract-and-fidelity.md, vspaero-audit.md, airfoils-and-drag.md, trim-and-signs.md, dynamic-modes.md.
