---
name: openvsp-native-modeling
description: Builds native geometry, detailed external OML, controls, mass and solver settings.
version: 7.1.0
allowed-tools: []
---

# Native modeling

## Zero-to-one Component-Library Build & Incremental Patching (Preferred)

On any from-scratch design, start directly with **one** `vsp_python(code=..., render="detail_4view")` call (`snapshot_ref` defaults to `"blank"` — never inspect or clone candidates from other threads). Structure the script in 3 blocks:
1. **`PARAMS = {...}`** top-level design-variable dictionary (dimensions, positions, airfoil codes, component masses).
2. **`with vk.batch():`** composing native aerospace components from `vspkit`:
   - `vk.add_fuselage(name, length, max_width, max_height, preset="ga_cabin"|"uav_slender"|"evtol_cabin"|"transport"|"supersonic")` (auto flat-caps non-point ends) or `vk.add_loft_body` (chined/blended bodies, canopies, chin intakes; section `x` is **component-local `0..length`**).
   - `vk.add_wing` / `vk.add_wing_panels` / `vk.add_multi_wing`: each panel uses **`semi_span` (per-side span, recommended for `sym="xz"`)** or `span` (full span both sides), `root_chord`, `tip_chord`, `sweep_le_deg`, `dihedral_deg`, `twist_deg`, `airfoil` (`"2412"`, `"64A204"`, `"biconvex"`, or CST dict). Position wingtip pods/rails from returned `wing["tip_le_xyz"]`.
   - `vk.add_tail_assembly(kind, x, z, h_span=..., h_area=..., v_span=..., v_area=..., controls=True, mass_kg=...)`: `kind` in `"conventional"`, `"t_tail"`, `"v_tail"`, `"h_tail"` (same-direction twin-fin yaw gains `[1, 1]`), `"canard"`.
   - `vk.add_prop_unit(name, diameter, x, y, z, kind="tractor"|"pusher"|"tilt_rotor", blades=..., sym=..., mass_kg=...)`: anchors propulsion mass on nacelle/spinner (NEVER `PointMass` on `PROP`); for `"tilt_rotor"`, returns `hinge_parm_id` so all tilting rotors share ONE unified `vk.add_var_preset("FlightMode", {"Cruise": {...}, "Hover": {...}})`.
   - `vk.add_packaging_bay(name, length, width, height, x, y, z, kind="battery"|"fuel"|"payload", parent=fus["geom_id"], mass_kg=...)`: closed internal volume auto-added to `"Packaging"` set with AABB containment check.
3. **`vk.finalize_aircraft(oml_geoms=..., lifting_geoms=..., packaging_geoms=..., ref_wing=..., length_unit="m")`**: wires `External_OML`, `Lifting`, `Packaging` sets, reads native Wing `MAC` (never `TotalChord`), rolls up stored mass & world CG without calling `ExecAnalysis("MassProp")`, configures `VSPAERO`, and syncs SI units on `ParasiteDrag`/CAD exports.

On any preflight/runtime error or sizing/CG/stability iteration, patch `PARAMS` or component args incrementally via `vsp_python(snapshot_ref=<ref>, script_ref=<script_ref>, edits=[{"old": ..., "new": ...}])` — never resend the full script.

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
  - **Fast Conceptual Mode**: pass `render="detail_4view"` on `vsp_python`, inspect the PNG + `geometry_audit`/`anomalies`, patch `PARAMS` once via `script_ref + edits`, then run 1-call `vsp_analyze`.
  - **Professional Detailed OML Mode** (Inside-Out Packaging OR Calibrated 3-View Blueprint Alignment): load `references/detailed-oml-modeling.md` (and `references/blueprint-alignment.md` for calibrated blueprints). Inspect `xray` (`highlight_geoms=["Packaging"]`), `section_sheet` (`area_ruling_ref="sears_haack"`, `exclude_geoms=["Packaging"]`), and `detail_4view` (`style="shaded_wireframe"`, `audit_level="detailed"`).

## Existing complex `.vsp3` retrofit (fast path)

1. Call `workspace(action="freeze_live")` (or pass `snapshot_ref="live"` directly to `vsp_python`).
2. Call `vsp_inspect(action="model", snapshot_ref=base_ref, include=["sets"])` once — returns `geometries`, `sets`, `vehicle_summary.control_groups`, `vspaero_brief`, `adv_links`, `var_presets`, and `modes`.
3. For localized edits on an imported `.vsp3` without a `script_ref`, call `vsp_edit(candidate_ref=base_ref, ...)` (returns `adv_link_readback` and `configuration_counts`). For new sets/modes/controls/parts, run ONE `vsp_python` script inside `with vk.batch():`. Note OpenVSP 3.55.0 SWIG idioms: `vsp.FindGeoms()`, `vsp.FindGeom(name, 0)`, `vsp.GetXSecSurfIDVec(gid)`, `vsp.GetNumXSec(surf_id)`.
4. Save once with `workspace(action="save_candidate", ...)`. Run ONE batched DAG `vsp_analyze(...)` call using `finalize_aircraft()`'s `sets` & `reference`.

## Native readback, CST airfoils, and candidate comparisons

- Thin-only VLM uses `GeomSet=-1`, `ThinGeomSet=<lifting-only set>`, `RefFlag=0` with explicit positive `Sref/bref/cref`; omit `AlphaStart` from `vk.configure_vspaero` (pass alpha in `vsp_analyze`).
- `vk.set_mass_props(geom_id, mass_kg=..., cg=[dx_local, dy_local, dz_local])`: `cg` is **component-local** offset from `X_Rel_Location/Y/Z` (`mass_kg` auto-divides across symmetry copies). Never put `PointMass` on a `PROP` or call `vsp.ExecAnalysis("MassProp")` in build scripts.
- Pass `kulfan_parameters` from `design_ledger(action="airfoil")` directly to `vk.set_airfoil(geom, kulfan_parameters)`. With low-level `vsp` CST edits, set `ContLERad=0` before `SetUpperCST`/`SetLowerCST`.
- Structural wing parameters (`Sym_Planar_Flag` before `SetDriverGroup`) require `vsp.SetParmValUpdate`; `SYM_XZ=2` (left-right), never `Sym_Planar_Flag=1`.
- For fair A/B comparison, build A and B independently on `"blank"`, save distinct paths, run `vsp_analyze` with identical `flow` & `reference`, and call `vsp_compare(action="candidates", ...)`.

References: detailed-oml-modeling.md, blueprint-alignment.md, component-primitives.md, parameters.md.
