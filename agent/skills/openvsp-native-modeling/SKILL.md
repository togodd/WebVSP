---
name: openvsp-native-modeling
description: Builds native geometry, detailed external OML, controls, mass and solver settings.
version: 8.0.0
allowed-tools: []
---

# Native modeling

## Visual exterior only (概念外形)

Start with a minimal call for each part. Leave optional fields out rather than copying every keyword in a signature. Never combine `position` with `x/y/z`. For a shaped body, use `vk.add_fuselage` with local `sections` instead of trying to force complex shoulders into a uniform preset. When a multi-panel constructor fails twice, fall back to simple surfaces and inspect their visible outline before refining. Do not vary unrelated symmetry, rotation or tessellation settings to debug an API error.

For an appearance brief use the isolated inline `run_python(runtime="vsp", code=..., snapshot_ref="blank", render="detail_4view")` path instead of the file-based workflow below. Read only the needed signatures. Model the visible flight configuration, with no internal proxies or ground equipment unless requested. Use `sym="xz"` on a single positive-Y component for mirrored pairs; translations alone do not reflect tilted surfaces. Inspect the unfiltered view and `visual_check`. Correct flagged geometry in isolation before the final `save_candidate`. Reuse the checked view and mark performance unverified. Only write a script to `/work` when requested.

Check the front view against the stated layout. `dihedral_deg` is measured from horizontal, not vertical. For an upright or downward single panel, keep local dihedral zero and use `rotate_x=90` or `-90` on the whole geometry. At ±90° local dihedral, native root thickness correction can divide by a near-zero cosine. Verify all three extents before trusting a contact graph. A V-tail joined on the centerline and two separate outward-leaning fins are different shapes. Verify the actual root offsets, inclination and copy count before describing the result. After a Python failure, use the last traceback line and the exact documented function signature; do not repeat unchanged code.

For a visually blended wing/body (翼身融合), inspect the top outline and oblique shoulder together. A narrow tube intersecting a flat wing can pass attachment and symmetry checks without any visible transition. Shape a broad, gradually changing centerbody and a tapered root transition into the outer wing. Check that the transition is exposed, not buried. Describe intersecting surfaces as a visual approximation; do not claim tangent continuity from a render.

Use `geometry_audit.top_surface` on full ortho sheets: `projected` counts samples covered by each part alone, `visible` counts unique highest hits, `left/right` split at Y=0. Zero projected samples mean unresolved. Compare `p90_slope_change_deg` only for the same adjacent patches and axis across revisions. `jumps` counts neighboring heights differing by more than one grid pitch. Sparse sampling misses small features; inspect the oblique view too. `visual_progress.screened_candidate` preserves a checked alternative within the run. If the latest candidate loses a requested feature, compare against that alternative and use its original ref and matching image if still suitable. A `best_draft` is unresolved, never a delivery recommendation.

## Zero-to-one Component-Library Build & File-Based Iteration (Preferred)

Before composing a new aircraft, inspect reusable native components and airfoil presets via `fs_read(path="/docs/api/components", pattern=...)` (or `fs_read(path="/docs/api/components/<component_id>")` for exact `params`, `mount` contract, and a ready-to-adapt `vk.insert_component(...)` example). Inspect `vspkit` function signatures via `fs_read(path="/docs/api/vspkit", pattern=...)`. Saved project/global `.vsp3` components can be inserted with `vk.insert_vsp3_component("project://<component_id>")` or `"global://<component_id>"`.

On any from-scratch design, write a clean parametric script to `/work/build.py` via `fs_write(action="write", path="/work/build.py", text=...)` and run it with `run_python(script_path="/work/build.py", snapshot_ref="blank", render="detail_4view")`. Structure the script in 3 blocks:
1. **`PARAMS = {...}`** top-level design-variable dictionary (dimensions, positions, airfoil codes, component masses).
2. **`with vk.batch():`** composing native aerospace components from `vspkit`:
   - Prefer `vk.insert_component(component_id, name=..., parent=..., anchor=..., **params)` for catalog-backed fuselages, wings, empennage, propulsion, landing gear, payload, cabin, fairings, and winglets.
   - `vk.add_fuselage(name, length, max_width, max_height, preset="ga_cabin"|"uav_slender"|"evtol_cabin"|"transport"|"supersonic")` (auto flat-caps non-point ends) or `vk.add_loft_body` (chined/blended bodies, canopies, chin intakes; section `x` is **component-local `0..length`**).
   - `vk.add_wing` / `vk.add_wing_panels` / `vk.add_multi_wing`: each panel uses **`semi_span` (per-side span, recommended for `sym="xz"`)** or `span` (full span both sides), `root_chord`, `tip_chord`, `sweep_le_deg`, `dihedral_deg`, `twist_deg`, `airfoil` (`"2412"`, `"64A204"`, `"biconvex"`, or CST dict). Position wingtip pods/rails from returned `wing["tip_le_xyz"]`.
   - `vk.add_tail_assembly(kind, x, z, h_span=..., h_area=..., v_span=..., v_area=..., controls=True, mass_kg=...)`: `kind` in `"conventional"`, `"t_tail"`, `"v_tail"`, `"h_tail"`, `"canard"`.
   - `vk.add_prop_unit(name, diameter, x, y, z, kind="tractor"|"pusher"|"tilt_rotor", blades=..., sym=..., mass_kg=...)`: anchors propulsion mass on nacelle/spinner (NEVER `PointMass` on `PROP`); for `"tilt_rotor"`, returns `hinge_parm_id` so all tilting rotors share ONE unified `vk.add_var_preset("FlightMode", {"Cruise": {...}, "Hover": {...}})`.
   - For side-mounted pods a short symmetric wing-like support must run **laterally**, from inside the local fuselage to inside the pod. A second longitudinal pod in the gap is not a strut. For a flight exterior omit ground hardware unless requested; native GEAR models tires/bogies but not legs. Inspect the actual connection graph before claiming attachment. If `assembly_count` is missing on a multi-part model, request a full detailed render.
   - Plan an attachment path from each outboard assembly to the airframe. For an offset nacelle, span the gap with a mirrored pylon reaching inside both local sections; keep it clear of the rotor disk. Mirroring, parenting and bounding-box overlap do not create a joint. Check `seam_audit.assembly_groups` and the full views; one sampled group does not prove structural continuity.
   - `vk.add_packaging_bay(name, length, width, height, x, y, z, kind="battery"|"fuel"|"payload", parent=fus["geom_id"], mass_kg=...)`: closed internal volume auto-added to `"Packaging"` set with AABB containment check.
3. **`vk.finalize_aircraft(oml_geoms=..., lifting_geoms=..., packaging_geoms=..., ref_wing=..., length_unit="m")`**: wires `External_OML`, `Lifting`, `Packaging` sets, reads native Wing `MAC` (never `TotalChord`), rolls up stored mass & world CG without calling `ExecAnalysis("MassProp")`, configures `VSPAERO`, and syncs SI units on `ParasiteDrag`/CAD exports.

On any runtime error or sizing/CG/stability iteration, inspect line numbers with `fs_read(path="/work/build.py")`, patch only the changed lines with `fs_write(action="edit", path="/work/build.py", line_start=..., line_end=..., text=...)`, and rerun `run_python(script_path="/work/build.py", snapshot_ref="blank", render="detail_4view")` — never resend the full script.

```python
import openvsp as vsp
import vspkit as vk

PARAMS = {
    "fuse_l": 3.8, "fuse_w": 0.42, "fuse_h": 0.46,
    "wing_x": 0.95, "wing_z": 0.20, "wing_span": 6.4, "wing_area": 3.6,
    "tail_x": 3.25, "tail_z": 0.16, "prop_d": 0.75, "prop_x": 3.86,
}

with vk.batch():
    body = vk.add_fuselage("Fuselage", PARAMS["fuse_l"], PARAMS["fuse_w"], PARAMS["fuse_h"], preset="uav_slender")
    vk.set_mass_props(body["geom_id"], mass_kg=18.0, cg=[1.5, 0.0, 0.0])
    wing = vk.add_wing("MainWing", span=PARAMS["wing_span"], area=PARAMS["wing_area"], taper=0.55,
                       sweep_le_deg=1.5, dihedral_deg=2.0, airfoil="2412", x=PARAMS["wing_x"], z=PARAMS["wing_z"])
    vk.set_mass_props(wing["geom_id"], mass_kg=14.0, cg=[0.25, 0.0, 0.0])
    vk.add_control_surface(wing["geom_id"], "Aileron", u_start=0.55, u_end=0.92, chord_frac=0.25, mode="roll")
    tail = vk.add_tail_assembly("t_tail", x=PARAMS["tail_x"], z=PARAMS["tail_z"],
                                h_span=2.3, h_area=0.62, v_span=0.78, v_area=0.50, controls=True, mass_kg=4.5)
    prop = vk.add_prop_unit("PusherProp", diameter=PARAMS["prop_d"], x=PARAMS["prop_x"], z=0.04,
                            kind="pusher", blades=3, mass_kg=8.5)
    batt = vk.add_packaging_bay("PayloadBay", length=1.1, width=0.30, height=0.28, x=0.85, z=-0.02,
                                kind="payload", parent=body["geom_id"], mass_kg=40.0)
fin = vk.finalize_aircraft(
    oml_geoms=[body["geom_id"], wing["geom_id"], *tail["geom_ids"], *prop["geom_ids"]],
    lifting_geoms=[wing["geom_id"], *tail["geom_ids"]],
    packaging_geoms=[batt["geom_id"]],
    ref_wing=wing["geom_id"],
    length_unit="m",
)
print(fin)
```

- **Visual-refinement discipline (Dual-Track)**:
  - **Fast Conceptual Mode**: pass `render="detail_4view"` on `run_python`, visually inspect the returned PNG + `geometry_audit`/`anomalies` — explicitly verify that internal `Packaging` bays do NOT protrude through tapered nose/tail fuselage walls, that propulsion `kind` (`tractor` at nose vs `pusher` at tail) matches its X position and name, and that wings/tails/booms join cleanly with zero floating parts — then patch `PARAMS` via `fs_write(action="edit", old_text=..., text=...)` and run 1-call `vsp_analyze`.
  - **Professional Detailed OML Mode** (Inside-Out Packaging OR Calibrated 3-View Blueprint Alignment): read `/skills/openvsp-native-modeling/references/detailed-oml-modeling.md` (and `blueprint-alignment.md` for calibrated blueprints) via `fs_read`. Inspect `xray` (`highlight_geoms=["Packaging"]`), `section_sheet` (`area_ruling_ref="sears_haack"`, `exclude_geoms=["Packaging"]`), and `detail_4view` (`style="shaded_wireframe"`, `audit_level="detailed"`).

## Existing complex `.vsp3` retrofit (fast path)

1. Run ONE read-only inspection script via `run_python(snapshot_ref="/work/..." or "live", code=...)` using `vk.model_summary()` + `vsp.FindGeoms()` to get exact geometry IDs, sets, and key parameters (do not waste extra calls probing `artifacts.read_json` — print concise structured lines directly).
2. Perform targeted in-place parameter updates in ONE `run_python(snapshot_ref=..., ...)` script inside `with vk.batch():` using existing geom IDs (`vsp.SetParmValUpdate` / `vk.set_airfoil(gid, ...)` / `vk.set_mass_props(gid, ...)`). If you must replace a component with `vk.add_wing`/`vk.add_tail_assembly`, ALWAYS call `vsp.DeleteGeom(old_gid)` first — NEVER add a new `MainWing`/`HTail`/`VTail` on top of existing ones! Respect any `<pinned_parms>` and `<manual_model_edits>` in `<workspace_state>`.
3. Save with `fs_write(action="save_candidate", candidate_ref=..., path="/work/<name>.vsp3")`, visually verify with `vsp_render`, and run ONE batched DAG `vsp_analyze(...)` call.

## Native readback, CST airfoils, and candidate comparisons

- Thin-only VLM uses `GeomSet=-1`, `ThinGeomSet=<lifting-only set>`, `RefFlag=0` with explicit positive `Sref/bref/cref`; omit `AlphaStart` from `vk.configure_vspaero` (pass alpha in `vsp_analyze`).
- `vk.set_mass_props(geom_id, mass_kg=..., cg=[dx_local, dy_local, dz_local])`: `cg` is **component-local** offset from `X_Rel_Location/Y/Z` (`mass_kg` auto-divides across symmetry copies). Never put `PointMass` on a `PROP` or call `vsp.ExecAnalysis("MassProp")` in build scripts.
- A supplied platform mass is a budget, not the fuselage mass. For a new point-mass concept, split it into positive allocations for the body, wing, tail and other platform parts. Use a residual for the body (`body = platform - wing - tail - other`) and keep separately specified payload outside this sum. Label estimated allocations and stations. Never use `mass_kg=0`, dummy positive masses, or leave default density on unbudgeted solids. Check `finalize_aircraft` for `unmassed_default_density_geoms` and `stored_mass_kg`; verify the final all-component `comp_mass` before saving. Equal totals alone do not validate the CG or inertia.
- Pass `kulfan_parameters` dict from `al.airfoil(...)` directly as a Python dict literal inside `/work/build.py` to `vk.add_wing(..., airfoil=kulfan_dict)` or `vk.set_airfoil(geom, kulfan_dict)` — NEVER `open('/work/...')` inside a `vsp` script (the OpenVSP worker sandbox does not mount `/work`), and NEVER pass UIUC names like `'e214'`, `'sd7062'`, `'biconvex_04'` as bare strings! For native strings, use NACA 4-series (`'2412'`, `'0004'`, `'0003'`) or NACA 6-series; never call nonexistent `vsp.SetVSPAERODefaults`, `vsp.SetLengthUnit`, or `vsp.SET_THIN` (use `vk.finalize_aircraft` integer set indices `oml_set=4, lifting_set=5, mass_set=0`). With low-level `vsp` CST edits, set `ContLERad=0` before `SetUpperCST`/`SetLowerCST`.
- Structural wing parameters (`Sym_Planar_Flag` before `SetDriverGroup`) require `vsp.SetParmValUpdate`; `SYM_XZ=2` (left-right), never `Sym_Planar_Flag=1`.
- For fair A/B comparison, build A and B independently on `"blank"`, save distinct paths, run `vsp_analyze` with identical `flow` & `reference`, and compare their `aero.artifacts.read_json(ref)` metrics directly in `run_python`.

References: detailed-oml-modeling.md, blueprint-alignment.md, component-primitives.md, parameters.md.
