---
name: openvsp-native-modeling
description: Build and edit parametric OpenVSP 3D geometry, external OML, airfoils, control surfaces, mass distributions, and solver sets using vspkit and native APIs.
version: 9.0.0
allowed-tools: []
---

# OpenVSP native modeling

Use this skill to construct a new 3D aircraft model or retrofit an existing `.vsp3` model cleanly in OpenVSP 3.55.0.

## Discovery and script structure

Inspect built-in components and `vspkit` signatures on demand through `fs_read(path="/docs/api/components", pattern=...)` and `fs_read(path="/docs/api/vspkit", pattern=...)`. Prefer inline `run_python(runtime="vsp", code=..., snapshot_ref="blank", render="detail_4view")` during build-check-fix iterations (zero workspace write approval friction), then save the verified model with `fs_write(action="save_candidate", ...)`; only write `/work/build.py` when the user asks for a script file (pass `overwrite=true` when replacing an existing file).

Structure parametric build scripts in three blocks:

1. **`PARAMS = {...}`** holding top-level dimensions, stations, airfoils, and component masses.
2. **`with vk.batch():`** composing native geometries (`vk.insert_component`, `vk.add_fuselage`, `vk.add_loft_body`, `vk.add_wing` / `vk.add_wing_panels` / `vk.add_multi_wing`, `vk.add_tail_assembly`, `vk.add_prop_unit`, `vk.add_packaging_bay`, `vk.add_control_surface`, `vk.set_mass_props`). To share sizing outputs cleanly from `runtime="engineering"`, save `/work/sizing.json` and pass `params_path="/work/sizing.json"` to `run_python(runtime="vsp")` so `PARAMS` is pre-injected as a read-only dict.
3. **`vk.finalize_aircraft(...)`** wiring `External_OML`, `Lifting`, and `Packaging` sets, native Wing `MAC`, stored mass/CG rollup, VSPAERO setup, and ParasiteDrag/CAD units without invoking `MassProp`.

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
    bay = vk.add_packaging_bay("PayloadBay", length=1.1, width=0.30, height=0.28, x=0.85, z=-0.02,
                               kind="payload", parent=body["geom_id"], mass_kg=40.0)
fin = vk.finalize_aircraft(
    oml_geoms=[body["geom_id"], wing["geom_id"], *tail["geom_ids"], *prop["geom_ids"]],
    lifting_geoms=[wing["geom_id"], *tail["geom_ids"]],
    packaging_geoms=[bay["geom_id"]],
    ref_wing=wing["geom_id"],
    length_unit="m",
)
print(fin)
```

## Key OpenVSP mechanical rules

- **Symmetry and orientation**: Set `Sym_Planar_Flag` (`SYM_XZ=2` for left/right mirror, never `1`) before `SetDriverGroup`. Use `rotate_x=90` or `-90` for vertical fins rather than ±90° local dihedral. Use `vk.set_wing_incidence(gid, angle_deg)` for pitch incidence (`Y_Rel_Rotation`).
- **Wing area vs span**: Use `vk.set_wing_area(gid, area)` to resize area at fixed span; OpenVSP's raw `TotalArea` scales span as well.
- **Fuselage and struts**: Use `vk.add_fuselage` presets or explicit local `sections` (`x` from `0` to `length`). For struts or landing-gear legs connecting two world points, sample fuselage stations with `vk.fuselage_stations(fuselage_id)` and connect endpoints with `vk.add_strut_between(...)`.
- **Mass properties**: `vk.set_mass_props(gid, mass_kg=..., cg=[dx, dy, dz])` takes a component-local CG offset and divides mass across symmetry copies automatically. Anchor propulsion mass on the nacelle or spinner, never as a `PointMass` on a `PROP`, and do not call `vsp.ExecAnalysis("MassProp")` inside build scripts.
- **Airfoils and CST**: Use native NACA codes, `vk.apply_airfoil_preset(gid, preset_name)`, or a `kulfan_parameters` dict literal from `aerolib.airfoil(...)`. The OpenVSP worker sandbox does not mount `/work`, so never `open('/work/...')` inside `runtime="vsp"`. For direct CST edits via `vsp`, set `ContLERad=0` before writing upper/lower coefficients.
- **Thin VLM sets**: Configure `GeomSet=-1`, `ThinGeomSet=<lifting set>`, and `RefFlag=0` with explicit positive `Sref`, `bref`, and `cref`. Keep thick bodies and internal `"Packaging"` components out of the thin lifting set.

## Visual inspection and existing-model retrofits

- Inspect rendered `detail_4view` PNGs and `geometry_audit` after building to catch detached parts, protruding packaging bays, or reversed propulsion units. For detailed OML or calibrated 3-view work, read `detailed-oml-modeling.md` or `blueprint-alignment.md` and use `xray`, `section_sheet`, or `blueprint_overlay`.
- When editing an existing `.vsp3` or `"live"` model, inspect IDs, sets, and parameters first with `vsp_inspect` or `inspect_live`. Update existing geometry IDs in place inside `with vk.batch():`, respect `<pinned_parms>` and `<manual_model_edits>`, and call `vsp.DeleteGeom(old_gid)` before replacing any component.

References: detailed-oml-modeling.md, blueprint-alignment.md, component-primitives.md, parameters.md.
