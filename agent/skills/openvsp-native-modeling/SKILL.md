---
name: openvsp-native-modeling
description: Builds native geometry, detailed external OML, controls, mass and solver settings.
version: 7.1.0
allowed-tools: []
---

# Native modeling

## Existing complex `.vsp3` retrofit (fast path)

1. Call `workspace(action="freeze_live")` (or pass `snapshot_ref="live"` directly to `vsp_python`).
2. Call `vsp_inspect(action="model", snapshot_ref=base_ref, include=["sets"])` once — returns `geometries` (headline dimensions & drivers), `sets`, `vehicle_summary.control_groups`, `vspaero_brief`, `adv_links`, `var_presets`, and `modes`.
3. For localized parameter changes, call `vsp_edit(candidate_ref=base_ref, ...)` — returns `adv_link_readback` and `configuration_counts`. For new sets/modes/controls/parts, build in **one** `vsp_python` script inside `with vk.batch():`. Note OpenVSP 3.55.0 SWIG idioms: `vsp.FindGeoms()` lists all geom IDs (never `GetGeom`/`GetGeomVec`), `vsp.FindGeom(name, 0)` takes index `0`, and `vsp.GetXSecSurfIDVec(gid)` / `vsp.GetNumXSec(surf_id)` are module functions on `vsp`.
4. Save once with `workspace(action="save_candidate", ...)`. For multi-physics closure, run **one** 1-call DAG `vsp_analyze(snapshot_ref=..., analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"], flow={...}, reference={..., "cg": "auto_from_mass"})` — Phase-1 `comp_mass` + `parasite_drag` automatically inject exact native CG and ISA flow into Phase-2 VSPAERO with zero CG-mismatch reruns.

## Zero-to-one build & incremental patching

Start directly with **one** `vsp_python(code=..., render="detail_4view")` call (`snapshot_ref` defaults to `"blank"` — no separate `freeze_blank` call required). On any preflight/runtime error or refinement, patch incrementally with `vsp_python(snapshot_ref=<ref>, script_ref=<script_ref>, edits=[{"old": ..., "new": ...}])` without resending the full script.

Key `vspkit` builders (core signatures are already injected in `<vspkit_core_api>`; query `vsp_inspect(action="python_api", ...)` only for unlisted helpers):
- All placement builders accept BOTH scalar `x/y/z, rotate_x/y/z` AND tuple/dict `position=(x,y,z), rotation=(rx,ry,rz)`.
- `vk.add_fuselage` / `vk.add_loft_body`: `sections` `x` MUST be **component-local `0..length`** (starting at `0.0`, ending at `length`), while `position` / `x,y,z` place the body in world/parent coords. Prefer `add_loft_body(..., sections=[...])` with inline `skinning` for chined/blended fuselages, canopies (`canopy_width < local_fuselage_width`), and chin intakes.
- `vk.add_pod(name, length, max_width=..., diameter=..., sym="none"|"xz", ...)` → `{geom_id, copies, bbox}`. Pass `sym="xz"` for paired left/right nacelles, rails, or underwing pods.
- `vk.add_wing_panels` / `vk.add_multi_wing`: each panel dict uses **`semi_span` (per-side panel span, recommended for `sym="xz"`)** OR `span` (FULL-SPAN across both mirrored sides when `sym="xz"`), plus `root_chord`, `tip_chord`, `sweep_le_deg`, `dihedral_deg`, `twist_deg`, `airfoil` (`"2412"`, `"64A204"`, `"biconvex"`, or CST dict). Position wingtip rails directly from returned `wing["tip_le_xyz"]`.
- `vk.add_wing`: single vertical fin uses `rotate_x=90, sym="none"`; paired canted ventral fins use `rotate_x=-105, sym="xz"`; 4-way cruciform vanes use `sym="rot_x", rot_n=4`. Never set `Sym_Planar_Flag=1` (`SYM_XY` vertical mirror across Z=0) on a wing!
- `vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch"|"roll"|"yaw"|"elevon"|"ruddervator", gains=None)` and `vk.geometry_set(name, members)` → `set_index` (user sets start at 3).
- `vk.set_mass_props(geom_id, mass_kg=..., cg=[dx_local, dy_local, dz_local])`: `cg` is **component-local** offset from `X_Rel_Location/Y/Z` (NEVER world coords; `mass_kg` is automatically divided across symmetry `copies`).
- **Visual-refinement discipline (Dual-Track)**:
  - **Fast Conceptual Mode**: pass `render="detail_4view"` on `vsp_python` (or call `vsp_render(snapshot_ref=...)`), inspect the PNG + `geometry_audit`/`anomalies`, patch once via `script_ref + edits`, then solve.
  - **Professional Detailed OML Mode** (Pure Forward Inside-Out OR Calibrated 3-View Blueprint Alignment): load `references/detailed-oml-modeling.md` (and `references/blueprint-alignment.md` when calibrated blueprints are active). Isolate `"Packaging"` vs `"External_OML"` sets, inspect `xray` (`highlight_geoms=["Packaging"]`), `section_sheet` (`area_ruling_ref="sears_haack"`, `exclude_geoms=["Packaging"]`), and `detail_4view` (`style="shaded_wireframe"`, `audit_level="detailed"`), and pass `oml_set` in `vsp_analyze(reference={"oml_set": oml_set, ...})`.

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
    vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=lifting, Sref=2.2, bref=4.0, cref=0.6,
                         Xcg=1.0, MachStart=0.1, ReCref=1e6, Vinf=30, Rho=1.225, RefFlag=0)
```

## Native readback, CST airfoils, and candidate comparisons

- Thin-only VLM uses `GeomSet=-1`, `ThinGeomSet=<lifting-only set>`, `RefFlag=0` with explicit positive `Sref/bref/cref`; omit `AlphaStart` from `vk.configure_vspaero` (pass alpha in `vsp_analyze`).
- Pass `kulfan_parameters` from `design_ledger(action="airfoil")` directly to `vk.set_airfoil(geom, kulfan_parameters)`. With low-level `vsp` CST edits, set `ContLERad=0` before `SetUpperCST`/`SetLowerCST`.
- Structural wing parameters (`Sym_Planar_Flag` before `SetDriverGroup`) require `vsp.SetParmValUpdate`. Native SWIG `openvsp` has no `GetVSPAEROSettingsID()`; use `vk.vspaero_settings()` or `vsp.FindContainer("VSPAEROSettings", 0)`.
- For fair A/B candidate comparison, build A and B independently on the same blank base, save distinct paths with `workspace(action="save_candidate")`, run `vsp_analyze` with identical `flow` & `reference`, and call `vsp_compare(action="candidates", ...)`.

References: detailed-oml-modeling.md, blueprint-alignment.md, component-primitives.md, parameters.md.
