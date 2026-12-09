# Professional External Aerodynamic OML Modeling (Pure Forward Inside-Out Workflow)

Use this reference when designing a brand-new aircraft from scratch (no 3-view blueprint) or refining an existing concept to professional aerospace OpenVSP 3.55.0 OML quality.

## Stage 0–4 Inside-Out Engineering Workflow

### Stage 0 — Physics Sizing & Propulsion Flow-Path Areas First
Before adding geometry, compute from the mission spec and `design_ledger`:
- Wing reference $S_{\text{ref}}$, span $b$, mean aerodynamic chord $\bar{c}$, fuselage volume $V_{\text{fuel}} + V_{\text{payload}}$.
- Jet / ducted propulsion streamtube areas from design mass flow $\dot{m}$:
  - Inlet capture area $A_0$, highlight area $A_{\text{hi}}$, throat area $A_{\text{th}}$ with contraction ratio $A_{\text{hi}}/A_{\text{th}} \approx 1.15\text{–}1.25$ (subsonic/transonic) or $1.05\text{–}1.15$ (supersonic).
  - Nozzle exit area $A_e$ sized for cruise NPR without over-pinching the aft fuselage.

### Stage 1 — Dual-Set Inside-Out Hard Packaging Skeleton
Always create **two explicit disjoint OpenVSP geometry sets** in the very first build:
```python
pkg_ids = [cockpit_vol, radar_vol, weapons_bay, fuel_tank, engine_core, gear_bay]
pkg_set = vk.geometry_set("Packaging", pkg_ids)
oml_ids = [fuselage, canopy, main_wing, htail, vtail, inlet_duct, nozzle_duct, fairing]
oml_set = vk.geometry_set("External_OML", oml_ids)
```
Why:
- `"Packaging"` components guarantee realistic internal volume, pilot sightlines, radar dish diameter, engine core fit, and stowed landing gear clearance — preventing "legitimate-looking but physically hollow/impossible" paper shapes.
- `vk.configure_vspaero(...)` automatically detects any case-insensitive `"Packaging"` Set, excludes it from `ThinGeomSet`/`GeomSet`, and in `mode="panel"` automatically creates `"WebVSP_External_OML"` so internal packaging NEVER pollutes aerodynamic panels.
- Pass `exclude_geoms=["Packaging"]` to `vsp_render` for clean external OML / Sears-Haack area ruling, and pass `style="xray", highlight_geoms=["Packaging"]` to inspect packaging fit through the translucent outer skin!

### Stage 2 — Tight Lofting, Skinning, EditCurve & Wing Blending
Key P2-A `vspkit` primitives (all handle OpenVSP 3.55.0 C++ container/symmetry/spelling traps internally):
- **`vk.add_loft_body(name, length=None, sections=None, kind='FUSELAGE'|'STACK', *, order_policy=None, cap_min=None, cap_max=None, cap_tess=None, tess_w=None, ...)`**:
  - Pass `sections=[...]` as keyword (or after `length`) so it is never bound to `length`. Supports per-station inline `skinning={...}`, `cluster=(fwd, aft)` (applied cleanly on `XSec_i, i >= 1`), `sect_tess_u`, `cap_min`/`cap_max` (modes `0..4` on Fuselage/Stack), `file_fuse`, and `edit_curve` (`corner_radii` default `0.0`, `sym='none'|'rl'`).
  - Use `curve_basis=True` on chined/non-circular stealth fuselages so skinning tangents follow real section normals instead of a virtual circle.
- **`vk.set_xsec_skinning(geom_id, index, *, continuity=None, curve_basis=None, all_sym=None, tb_sym=None, rl_sym=None, angles=None, strengths=None, slews=None, curvatures=None, left=None, right=None, clear=False)`**:
  - Handles endpoint `XSec_0`/`XSec_last` side mapping, paired Angle/Strength/Slew activation, and C1→C0 `*LR*Eq` cleanup with readback verification.
- **`vk.add_skin_spine(geom_id, w01, ...)`** & **`vk.convert_xsec_to_edit(geom_id, index)`**:
  - Use `add_skin_spine` for asymmetric chine/dorsal spine ridges; use `convert_xsec_to_edit` to sculpt custom cross-sections.
- **`vk.add_multi_wing(...)` & `vk.set_airfoil_modifiers(geom_id, *, stations=None, te_close=None, te_trim=None, te_cap=None, ...)`**:
  - Use `blends={station_idx: {"InLEMode": "angles", "OutLEMode": "match_in_angles", ...}}` (lowercase blend mode strings or `vsp.BLEND_*` ints) for BWB wing-body blending, smooth LERX strakes, and curved blended winglets; keep `strength <= 1.5` to prevent self-intersection.
  - Wing `cap_root` / `cap_tip` support full `0..9` (`'round_ext_none'`, `'round_ext_le'`, `'round_ext_te'`, `'round_ext_both'` for smooth rounded wingtips).
- **Packaging Clearance Verification**:
  - Run `vk.audit_geometry(pairs=[{"part_a": fuselage, "part_b": pkg, "mode": "packaging"}, ...])` (`part_a` = OUTER container, `part_b` = INNER component!) AND `vsp_render(snapshot_ref=..., annotations={"length_unit": "m", "view_preset": "detail_4view", "style": "xray", "highlight_geoms": ["Packaging"]})`.

### Stage 3 — Flow-Through Propulsion, Surface Attachment, AdvLink & Area Ruling
- **Flow-through ducts & nozzles**:
  - Use `vk.add_flow_duct(..., kind='STACK', loop=True, engine_xsecs=..., chevron={...})` for closed flow-through nacelles and serrated stealth/acoustic nozzles, or `vk.add_stack_preset(name, preset, ...)` with valid presets (`'flowthru_inlip'`, `'flowthru_outlip'`, `'flowthru_mid'`, `'both_lip_lip'`, etc.).
  - For boolean cutout cavities, use `vk.set_negative_volume(cutter_id, enabled=True)` and protrude cutter caps slightly beyond the parent skin (avoid coplanar CSG caps). Never mix `Negative_Volume_Flag` with `EngineModel.GeomIOType != NONE`.
- **Parametric surface attachment**:
  - Use `vk.attach_to_surface(child, parent, mode="uv"|"lmn"|"eta"|"rst"|"comp", u=..., w=..., rotate="comp", mirror_with_parent=True)` for pylons, nacelles, belly fairings, wing fences, and antennas.
  - `rotate="comp"` avoids the OpenVSP `ATTACH_ROT_UV` 90° spanwise twist trap on wings; `mirror_with_parent=True` propagates exact `Sym_Ancestor` + `Sym_Ancestor_Origin_Flag` cleanly across `Fuselage -> Wing -> Pylon -> Nacelle` chains without overlapping copies.
- **Subsurfaces & parametric coupling**:
  - Use `vk.add_subsurface(geom_id, kind="rectangle"|"ellipse"|"intersect"|"line", register_wavedrag_flow=...)` for wave-drag flow planes and control/fairing regions.
  - Bind key master dimensions via `vk.add_adv_link(...)` so resizing span or fuselage length keeps tails/pylons/nacelles attached without breaking; compare fine configuration variants with `vk.add_var_preset(...)`.
- **Transonic / Supersonic Area Ruling**:
  - Call `vsp_render(snapshot_ref=..., annotations={"length_unit": "m", "view_preset": "section_sheet", "area_ruling_ref": "sears_haack", "exclude_geoms": ["Packaging"], "audit_level": "detailed"})`.
  - Inspect `slice_audit` (`max_step_jump_ratio`, `sears_haack_l2_rel_err`, `peak_dev_x`, `open_slice_stations`). Smooth fuselage waisting across the wing-root peak, while remembering closed-form Sears-Haack assumes $A(x_{\max})=0$: **do NOT over-pinch finite-area flow-through jet nozzles near $x_{\max}$**.

### Stage 4 — Microscopic Visual Audit & Clean External OML Analysis
- Inspect `vsp_render(snapshot_ref=..., annotations={"length_unit": "m", "view_preset": "detail_4view", "style": "shaded_wireframe", "exclude_geoms": ["Packaging"], "audit_level": "detailed"})` and verify:
  - `geometry_audit`: zero `detached_parts`, zero unintended `asymmetry_warnings`;
  - `seam_audit`: zero `floating_seam_count`;
  - `mesh_quality`: zero `degenerate_triangles`;
  - `slice_audit`: zero `open_slice_stations` and zero `internal_zero_gaps`.
- Run `vsp_analyze` passing `oml_set` explicitly so `"Packaging"` never contaminates physics:
  - `comp_mass`: `options={"mass": {"geom_set": oml_set, ...}}` (or under `batch_options["comp_mass"]`)
  - `parasite_drag`: use `batch_options={"parasite_drag": {"settings": {"GeomSet": oml_set, ...}}}` when batching with VSPAERO (do NOT put `GeomSet` in shared top-level `options.settings` alongside `vspaero_sweep`/`vspaero_stability`, or it will override `GeomSet=-1` and collide with `ThinGeomSet`!)
  - `wave_drag`: `batch_options={"wave_drag": {"inputs": {"Set": {"type": "int", "values": [oml_set]}, ...}}}`
  - `vspaero_sweep` / `vspaero_stability`: handled automatically by `vk.configure_vspaero` excluding `"Packaging"`.

---

## Forward External OML Aerodynamic Detail Guidelines (No Blueprint Reference)

Use these physical proportion rules to prevent geometrically valid but aerodynamically unrealistic shapes:

| Regime / Feature | Engineering Target Rule | OpenVSP Realization |
| :--- | :--- | :--- |
| **Aft Fuselage / Boattail Closure** | Closure half-angle $\le 12^\circ\text{–}15^\circ$ (prevents base separation drag) | `set_xsec_skinning(geom_id, idx, angles=..., strengths=...)` aft tangent `-8°..-14°`, `strengths` `0.4..0.7` |
| **Canopy Windshield & Over-Nose Vision** | Fighter/trainer windshield $28^\circ\text{–}38^\circ$, down-vision $\ge 11^\circ\text{–}15^\circ$; transport $35^\circ\text{–}45^\circ$ | `add_loft_body` bubble canopy with `skinning` C1/C2 crest, `canopy_width < local_fuse_width` |
| **Nose Cone Fineness $L_n / D$** | Subsonic transport $1.5\text{–}2.2$; transonic/stealth CCA $2.5\text{–}3.5$; supersonic fighter $3.2\text{–}4.5$ | `XS_POINT` nose cap + `set_xsec_skinning(geom_id, 0, angles=...)` + `curve_basis=True` for chines |
| **Intake Diverter / DSI Offset** | Boundary-layer diverter gap $\approx 0.03\text{–}0.06\,D_{\text{inlet}}$ (or smooth DSI bump) | `add_flow_duct` + `attach_to_surface` with positive offset + `set_negative_volume` cavity |
| **Wing-Body / Belly Fairing** | Fore/aft fairing extension $0.5\text{–}1.0\,c_{\text{root}}$, width $\approx 1.05\text{–}1.15\,W_{\text{fuse}}$ | Separate lofted `Fuselage` fairing attached via `attach_to_surface(..., mode='lmn')` |
| **Blended Winglet / Wingtip** | Height $0.10\text{–}0.15\,(b/2)$, smooth cant transition radius $0.25\text{–}0.40\,h_{\text{winglet}}$, tip taper $0.25\text{–}0.45$ | `add_multi_wing` with `blends={idx: {"InLEMode": "angles", "OutLEMode": "match_in_angles", ...}}` + `cap_tip='round_ext_none'` |
| **Trailing-Edge & Control Gaps** | Realistic blunt TE $t_{\text{TE}}/c \approx 0.002\text{–}0.006$ (`te_cap='flat'`/`'round'`) | `set_airfoil_modifiers(geom_id, stations=[...], te_close=..., te_cap=...)` |

---

## One-Shot Verified Stage 1–3 Recipe (Avoid Fragmented `python_api` Probing)

Build the entire initial Stage 1–3 model inside **one** `vsp_python` call (`with vk.batch():`) before calling `vsp_render`:
```python
import openvsp as vsp, vspkit as vk
with vk.batch():
    # Stage 1: Internal hard packaging (add_pod supports diameter/max_width and position or x/y/z)
    radar = vk.add_pod("Pkg_Radar", length=0.55, max_width=0.45, position=(0.80, 0.0, 0.0))["geom_id"]
    bay = vk.add_loft_body("Pkg_Bay", length=2.1, kind="FUSELAGE", position=(2.6, 0.0, -0.05), sections=[
        {"x": 0.0, "shape": "rounded_rect", "width": 0.55, "height": 0.35},
        {"x": 2.1, "shape": "rounded_rect", "width": 0.55, "height": 0.35},
    ])["geom_id"]
    pkg_set = vk.geometry_set("Packaging", [radar, bay])
    # Stage 2: Chined/smooth external fuselage + blended wing
    fuse = vk.add_loft_body("Fuselage", length=8.6, kind="FUSELAGE", tess_w=49, sections=[
        {"x": 0.0, "shape": "point", "skinning": {"angles": [16, 16, 16, 16], "strengths": [0.5]*4}},
        {"x": 4.0, "shape": "super_ellipse", "width": 1.4, "height": 0.9, "skinning": {"continuity": 1, "curve_basis": True}},
        {"x": 8.6, "shape": "ellipse", "width": 0.65, "height": 0.55},
    ])["geom_id"]
    wing = vk.add_multi_wing("Wing", position=(3.2, 0.0, -0.05), sym="xz", cap_tip="round_ext_none", panels=[
        {"span": 1.6, "root_chord": 2.8, "tip_chord": 1.8, "sweep_le_deg": 45, "dihedral_deg": 0, "airfoil": "64A008"},
        {"span": 3.0, "root_chord": 1.8, "tip_chord": 0.6, "sweep_le_deg": 32, "dihedral_deg": 2, "airfoil": "64A206"},
    ], blends={1: {"InLEMode": "angles", "InLESweep": 42, "InLEStrength": 0.6, "OutLEMode": "match_in_angles", "OutLEStrength": 0.6}})["geom_id"]
    # Stage 3: Flow-through duct + chevron nozzle + AdvLink + packaging clearance audit
    nozzle = vk.add_flow_duct("Nozzle", kind="STACK", length=0.9, position=(7.7, 0.0, 0.05), sections=[
        {"x": 0.0, "shape": "circle", "width": 0.62, "height": 0.62},
        {"x": 0.9, "shape": "circle", "width": 0.54, "height": 0.54},
    ], chevron={"number": 8, "amplitude": 0.05})["geom_id"]
    oml_set = vk.geometry_set("External_OML", [fuse, wing, nozzle])
    vk.add_adv_link("Link_WingX", {"L": vsp.GetParm(fuse, "Length", "Design")},
                    {"Xw": vsp.GetParm(wing, "X_Rel_Location", "XForm")}, "Xw = 0.37 * L;")
    audit = vk.audit_geometry(pairs=[{"part_a": fuse, "part_b": radar, "mode": "packaging"}, {"part_a": fuse, "part_b": bay, "mode": "packaging"}])
    # NOTE: Use vsp.SetParmVal(gid, "X_Rel_Location", "XForm", val) directly — vsp.GetGeom does NOT exist!
```
