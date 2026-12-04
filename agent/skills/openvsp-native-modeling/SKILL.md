---
name: openvsp-native-modeling
description: Builds native geometry, controls, mass and solver settings.
version: 6.8.0
allowed-tools: []
---

# Native modeling

`vk` is pre-imported; use user units on a blank/frozen base (no unit setter). Prefer
`vk.*` primitives. Readback must match the declared parentage, sets, controls and dimensions.
Never hand-loop `vsp.AddGeom("WING")`, guess XSec parameters, or
`import degen_geom`. Preserve parentage, symmetry, controls and native readback; save
only with `workspace(action="save_candidate")`. Do not call `vk.help()` during builds.

For a local change to the open model, use `vsp_inspect(action="live")`, capture it with
`vsp_base(action="live")`, and pass that `base_ref` as `candidate_ref` to
`vsp_design(action="edit")`. The patch retains the exact live baseline. Ask the user to
review and apply it. If the live base has changed, use the workbench's rebase preview
or save a copy. For a full model, save a copy or use an explicitly approved replacement
with `workspace(action="apply_live", replacement_base_ref=...)`.

```python
vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, aspect=None)
vk.add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0, nose_type="point", tail_type="point", sections=None, sym="none")
vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch", group_name=None, cs_group=None)
vk.add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0, normal=(1,0,0), rpm=None, ct=None, cp=None)
vk.set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None, shell=False, inertia=None)
vk.set_airfoil(geom_id, spec, stations=None)
vk.configure_vspaero(mode=None, **values)
```

## Build a conventional civil concept in one script

Use `vsp_base(action="blank")` without a `model_ref`, then `vsp_python` with its `base_ref` as `snapshot_ref`. Adapt the illustrative dimensions, mass allocation and flow to the task; do not report them as sourced facts. Use `vk.add_wing`, `vk.add_fuselage`, `vk.add_control_surface` and `vk.set_mass_props` rather than raw parameter loops.

```python
import openvsp as vsp
wing = vk.add_wing("Wing", span=4.0, area=2.2, taper=0.6, x=0.8, dihedral_deg=0.0)["geom_id"]
tail = vk.add_wing("Tail", span=1.5, area=0.45, x=2.8)["geom_id"]
fin = vk.add_wing("Fin", span=0.65, area=0.26, x=2.7, rotate_x=90, sym="none")["geom_id"]
body = vk.add_fuselage("Body", length=3.3, max_width=0.25, max_height=0.30)["geom_id"]
vk.add_control_surface(tail, "Elevator", mode="pitch")
vk.add_control_surface(fin, "Rudder", mode="yaw")
vsp.SetSetName(3, "Lifting surfaces")
for geom in (wing, tail, fin):
    vsp.SetSetFlag(geom, 3, True)
for geom, mass in ((wing, 3.0), (tail, 0.7), (fin, 0.3), (body, 8.0)):
    vk.set_mass_props(geom, mass_kg=mass)
vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=3, Sref=2.2, bref=4.0, cref=0.6,
                     Xcg=1.0, MachStart=0.1, ReCref=1e6, Vinf=30, Rho=1.225, RefFlag=0)
```

`add_wing(span=...)` verifies `TotalSpan`, **not** `TotalProjectedSpan`. When projected span is a hard requirement and dihedral is unspecified, explicitly keep `dihedral_deg=0.0`. Before saving, read `vsp.GetParmVal(wing, "TotalProjectedSpan", "WingGeom")` and `TotalArea`; compare both to the requested values, not just to the script inputs. When nonzero dihedral is required, use the documented aggregate-rescale recipe in `references/parameters.md` and reread both values. Never substitute solver `bref` for geometric span.

For readback in the build, use the exact projected-span/area queries above and `vsp.GetSetFlag(geom, 3)` for each receipt ID. Do not call `GetGeomSetVector` or query a guessed `Mass_Props/Mass` parameter; use native `comp_mass` after saving. Avoid redundant per-part probes when the candidate receipt already has the requested evidence. If a readback probe fails, do not repeat it with a guessed API; keep the valid build receipt and continue with the documented analysis tool.

Save once with `workspace(action="save_candidate")`; the returned path, status and durable SHA are the save evidence. Do not call `workspace(action="receipt")` with candidate/path fields; only use that action with its returned `operation_ref` if a write is genuinely uncertain. Run every requested analysis against the saved candidate snapshot, not the blank base or live model.

## Compare two candidates

1. Confirm unresolved hard mission requirements before modeling. Freeze one blank base. Run the full script once on that base for A; run it independently again on the same base for B with the intended design changes. Do not continue building on A's result or reuse its geometry IDs for B.
2. Call `workspace(action="save_candidate")` separately for each new candidate, with distinct user-requested paths. Keep both durable receipts and snapshot hashes.
3. Run `vsp_analyze` with `analysis="vspaero_sweep"` on each saved candidate, using the same flow, alpha conditions, reference dimensions and thin-only geometry policy. Call `vsp_compare(action="candidates", candidate_a=..., candidate_b=..., evidence_a=..., evidence_b=...)` with both candidate refs and the corresponding sweep artifact refs. Choose only one target (`alpha` or `required_cl`, or omit both). Report measured differences with residuals and limitations.

## Native readback and solver guardrails

Use receipt IDs with `GetGeomName`/`GetGeomTypeName`; never call `vsp.GetGeom`. Resolve by name after reopen. Thin-only VLM uses `GeomSet=-1`, `ThinGeomSet=3` (lifting surfaces only), and `RefFlag=0` with explicit positive `Sref/bref/cref`. Never add the thick fuselage to `GeomSet` for this sweep. When reference dimensions are prescribed, pass them in `options.settings` with `RefFlag=0`. Set alpha only through `vsp_analyze` conditions (`alpha_start_deg`, `alpha_end_deg`, `alpha_points`); omit `AlphaStart` from `vk.configure_vspaero`. Routine sweeps use `WakeNumIter=16..32`; the bounded WASM contract caps it at 64. For non-finite `CLtot`, reject the result and check the effective sets, manual reference flag and positive reference values before a corrected rerun. Never resubmit identical inputs.

Use `mode="elevon"` for paired pitch/roll; fins use `rotate_x=90, sym="none"`, and vertical props use `normal=(0,0,1)`. The seven generic primitives are `add_loft_body`, `add_multi_wing`, `add_flow_duct`, `add_ducted_rotor`, `add_joint`, `add_conformal_bay`, and `audit_geometry`; signatures are in `references/component-primitives.md`. For `HINGE → BOR → PROP`, verify native parent, two poses, direction and clearance. If CSP rejects Python, use declarative `vsp_design` and report missing native evidence.

References: parameters.md, geometry-patterns.md, component-primitives.md, recipes.md.
