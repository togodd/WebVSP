---
name: openvsp-native-modeling
description: Builds native geometry, controls, mass and solver settings.
version: 6.9.0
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

Use `workspace(action="freeze_blank")` without a `model_ref`, then `vsp_python` with its `base_ref` as `snapshot_ref`. Adapt the illustrative dimensions, mass allocation and flow to the task; do not report them as sourced facts. Use `vk.add_wing`, `vk.add_fuselage`, `vk.add_control_surface` and `vk.set_mass_props` rather than raw parameter loops.

```python
import openvsp as vsp
import vspkit as vk

wing = vk.add_wing("Wing", span=4.0, area=2.2, taper=0.6, x=0.8, dihedral_deg=0.0)["geom_id"]
tail = vk.add_wing("Tail", span=1.5, area=0.45, x=2.8)["geom_id"]
fin = vk.add_wing("Fin", span=0.65, area=0.26, x=2.7, rotate_x=90, sym="none")["geom_id"]
body = vk.add_fuselage("Body", length=3.3, max_width=0.25, max_height=0.30)["geom_id"]
vk.add_control_surface(tail, "Elevator", mode="pitch")
vk.add_control_surface(fin, "Rudder", mode="yaw")
lifting = vk.geometry_set("Lifting surfaces", (wing, tail, fin))
for geom, mass in ((wing, 3.0), (tail, 0.7), (fin, 0.3), (body, 8.0)):
    vk.set_mass_props(geom, mass_kg=mass)
# Native AdvLink, VarPreset and Mode helpers (all verify readback):
tail_x = vsp.FindParm(tail, "X_Rel_Location", "XForm")
body_p = vsp.FindParm(body, "Length", "Design")
vk.add_adv_link("TailArmLink", {"L": body_p}, {"x": tail_x}, "x = 0.85 * L;")
preset = vk.add_var_preset("Variants", {"baseline": {body_p: 3.3}, "long": {body_p: 3.6}})
mode = vk.add_mode("CruiseMode", -1, lifting, {preset["id"]: preset["settings"][0]["id"]})
vk.bind_vspaero_mode(mode["id"])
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
- **Orthographic visual self-check**: after building a new topology or major geometric revision, call `vsp_inspect(action="render", snapshot_ref=..., annotations={"length_unit": "m"})` to inspect top/side/front/iso geometry proportions and clearance before solving.
- Wrap multi-wing/multi-section/mass/VSPAERO setup inside `with vk.batch():` to collapse Pyodide↔WASM cross-thread roundtrips into C++ `liveApiBatch` calls (degrades transparently to direct native calls on Native Sidecar / desktop OpenVSP).
- Pass `kulfan_parameters` from `design_ledger(action="airfoil")` directly to `vk.set_airfoil(geom, kulfan_parameters)` or wing `airfoil=kulfan_parameters`. If editing `XS_CST_AIRFOIL` with low-level `vsp` APIs, always set `ContLERad=0` via `vsp.GetXSecParm(xsec_id, "ContLERad")` before `SetUpperCST`/`SetLowerCST` so OpenVSP `CheckLERad()` does not overwrite asymmetric lower leading-edge weights.
- Structural wing parameters (`Sym_Planar_Flag` before `SetDriverGroup`) require `vsp.SetParmValUpdate` (`SetFromDevice`) rather than bare `SetParmVal`.
- Native SWIG `openvsp` does not expose `GetVSPAEROSettingsID()`; always use `vk.vspaero_settings()` / `vk.configure_vspaero()` or `vsp.FindContainer("VSPAEROSettings", 0)`.
- For multi-modality analysis on the resulting snapshot, call `vsp_analyze(snapshot_ref=..., analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"], options=..., batch_options=...)` in ONE parallel call (ParasiteDrag SI: `LengthUnit=2, VelocityUnit=1, AltLengthUnit=1, FreestreamPropChoice=0`).

References: parameters.md, geometry-patterns.md, component-primitives.md, recipes.md.
