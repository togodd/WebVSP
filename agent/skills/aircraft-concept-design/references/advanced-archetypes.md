# Advanced Multi-Aircraft Archetype Recipes

Use the 4D orthogonal taxonomy fields on `vehicle_profile`, `loads_weight`, and `performance` alongside legacy `aircraft_class` / `propulsion_type` so weight buildup, transition physics, and transonic checks match the actual configuration with zero fixed-wing assumptions leaked into non-conventional layouts:

- `airframe_topology`: `conventional | canard | tailless_flying_wing | bwb | vtail_ucav | tailsitter_wing | rotary_wing`
- `vtol_mode`: `none_ctol | lift_cruise | tiltrotor_tiltwing | multicopter | tailsitter_ducted | tailsitter_prop | jet_vtol_vectored | helicopter`
- `propulsion_architecture`: `electric_prop | piston_prop | turboprop | ducted_fan | turbofan | turbojet | turbojet_afterburner | hybrid_series | hybrid_parallel | unpowered`
- `speed_regime`: `low_subsonic | high_subsonic_transonic | supersonic`

---

## 1. BWB / Tailless Flying Wing
- **3D OpenVSP (`run_python(runtime="vsp")`)**:
  - Build centerbody + transition + outboard wing in one continuous `vk.add_multi_wing(..., blends={1: {"InLEMode": 2, ...}})` or `vk.add_wing_panels(..., root_twist_deg=2.0, twist_location=0.25, cap_root="flat", cap_tip="round", tess_u=8, tess_w=25)`.
  - Add reflexed/supercritical CST airfoils (`vk.set_airfoil`), paired elevons (`vk.add_control_surface(wing, "Elevon", mode="elevon")`), internal conformal cabin/cargo bay (`vk.add_conformal_bay(name, wing, offset=0.15, u_range=(0.05, 0.35), v1_trim=(0.8, 0.2))`), and verify fit with `vk.audit_geometry(pairs=[{"part_a": wing, "part_b": bay, "mode": "packaging"}])`.
- **Native Aero**:
  - Use `vsp_analyze(snapshot_ref=..., options={"analysis": "vspaero_sweep", "trim": {"cl_required": 0.35, "tolerance": 0.01}, "conditions": {"alpha_start_deg": 2.0, "alpha_end_deg": 2.0, "alpha_points": 1}})` when 1 pitch control group is active (or `vk.trim` for multi-group elevon/flap schedules); in a **separate** `vsp_analyze(snapshot_ref=..., options={"analysis": "vspaero_sweep", "cp_slices": {"y": [1.0, 5.0, 12.0]}, ...})` call, inspect spanwise shock/suction peaks (do not combine `trim` and `cp_slices` in one call).
- **Conceptual Physics (`aerolib` via `run_python(runtime="engineering")`)**:
  - Set `airframe_topology="bwb"` (or `"tailless_flying_wing"`), `vtol_mode="none_ctol"`, `speed_regime="high_subsonic_transonic"`, `fuselage_length_m=0.0`, `fuselage_diameter_m=0.0` → Class II weights automatically zero out phantom H-tail/V-tail masses (`htail=0`, `vtail=0`), and `aerolib.performance(...)` evaluates Korn drag-divergence $M_{dd}$ (`regime_analysis.transonic_korn`).

## 2. eVTOL (Lift+Cruise / Tiltrotor / Multicopter)
- **3D OpenVSP (`run_python(runtime="vsp")`)**:
  - Compose `vk.add_fuselage(..., preset="evtol_cabin")` + `vk.add_wing_panels` + `vk.add_tail_assembly("v_tail"|"t_tail", ...)` + `vk.add_prop_unit(..., kind="tilt_rotor", sym="xz", mass_kg=...)` (keeps propulsion mass on the nacelle — never `PointMass` on `PROP`) + `vk.add_packaging_bay("BatteryPack", ..., parent=fus["geom_id"], mass_kg=...)`.
  - Collect `hinge_parm_id` from all tilt-rotor units into **one** unified `vk.add_var_preset("FlightMode", {"Cruise": {...}, "Hover": {...}})` (apply `"Cruise"` before VSPAERO), then call `vk.finalize_aircraft(..., length_unit="m")`.
  - `vk.configure_vspaero(mode="vlm", ...)` automatically retains `PROP` actuator disks in `ThinGeomSet` alongside wings when `rpm/ct/cp` are prescribed while excluding thick fuselages/booms.
- **Conceptual Physics (`aerolib` via `run_python(runtime="engineering")`)**:
  - Pass `vtol_mode="tiltrotor_tiltwing"` or `"lift_cruise"` (or `"multicopter"` with `airframe_topology="rotary_wing"`, omitting `sref_m2`/`aspect_ratio` on `loads_weight`!), `n_rotors`, `hover_disk_loading_pa`, `figure_of_merit`, and `battery_energy_wh`.
  - `aerolib.performance(...)` automatically emits `regime_analysis.evtol_transition`: speed-vs-wing-lift-share transition corridor, tilt schedule, OEI hover margin (`tw_oei >= 1.05`), and battery hover/OEI C-rate voltage-sag warnings.

## 3. Tailsitter VTOL (Ducted-Fan V-BAT Class & Open-Prop Flying-Wing Tailsitter)
- **3a. Ducted-Fan Tailsitter (V-BAT Class)**:
  - **3D OpenVSP (`run_python(runtime="vsp")`)**: Build cambered/CST shroud with `vk.add_flow_duct("Shroud", diameter=0.65, chord=0.35, airfoil="2412", position=(0.0, 0.0, 0.0))`, coaxial rotor with `vk.add_ducted_rotor("Fan", duct, diameter=0.60, mode="disk", axial_fraction=0.4, hub_diameter=0.12, actuator_disk={"rpm": 4500, "ct": 0.15, "cp": 0.09})`, and 4-way cruciform slipstream vanes via `vk.add_wing("Vanes", span=0.25, area=0.06, sym="rot_x", rot_n=4, x=0.45)` + `vk.add_control_surface(vanes, "PitchVanes", mode="pitch", gains=[1, 0, -1, 0])`.
  - **Conceptual Physics (`aerolib`)**: Set `airframe_topology="tailsitter_wing"`, `vtol_mode="tailsitter_ducted"`, `propulsion_architecture="ducted_fan"`, `shroud_area_ratio=1.05`, `vane_area_m2`, `vane_moment_arm_m`, `crosswind_m_s=10.0` → emits `regime_analysis.ducted_tailsitter` (exploratory hover/pitch-over authority, strictly separate from native cruise VSPAERO).
- **3b. Open-Prop Flying-Wing Tailsitter (Twin-Prop / Quad-Prop)**:
  - **3D OpenVSP (`run_python(runtime="vsp")`)**: Build swept reflex-airfoil wing (`vk.add_wing_panels` / `vk.add_multi_wing`) + wingtip fins/winglets (`vk.add_winglet`) + paired elevons immersed in propwash (`vk.add_control_surface(wing, "Elevon", mode="elevon")`) + symmetric wing-mounted tractor prop units (`vk.add_prop_unit("Prop", diameter=..., x=..., y=..., sym="xz", kind="tractor", mass_kg=...)`).
  - **Conceptual Physics (`aerolib`)**: Set `airframe_topology="tailsitter_wing"`, `vtol_mode="tailsitter_prop"`, `propulsion_architecture="electric_prop"`, `n_rotors=2` (or `4`), `rotor_diameter_m`, `crosswind_m_s=8.0` → emits `regime_analysis.prop_tailsitter` (exploratory open-prop hover power & propwash elevon pitch-over authority, without shrouded-fan gain).

## 4. Vectored Jet-VTOL UAV
- **3D OpenVSP (`run_python(runtime="vsp")`)**:
  - Model lofted fuselage + conformal fuel/payload bay (`vk.add_conformal_bay`) + high-speed wing/tail + vectoring nozzle duct (`vk.add_flow_duct(..., kind="STACK", loop=True)`); audit ground clearance with `vk.audit_geometry(checks=[{"mode": "ground_clearance", "primary_geom_id": fuse, "secondary_z_ground": -0.8}])`.
- **Conceptual Physics (`aerolib` via `run_python(runtime="engineering")`)**:
  - Set `vtol_mode="jet_vtol_vectored"`, `propulsion_architecture="turbojet"`, `engine_type="jet"`, `thrust_weight_sl >= 1.35`, `hover_suckdown_fraction=0.06`, `hgi_delta_t_k=15.0`, `hover_tsfc_kg_n_hr`.
  - In `mission`, `engine_type="jet"` `hover`/`transition` segments no longer ask for rotor disk loading/FM; they integrate Breguet hover fuel burn with suckdown penalty directly. `aerolib.performance(...)` emits `regime_analysis.jet_vtol_hover` (net hover $T/W_{\text{eff}}$ after suckdown + HGI lapse and hover fuel kg/min).

## 5. Collaborative Combat Aircraft — CCA (YFQ-44A / YFQ-48A Class)
- **3D OpenVSP (`run_python(runtime="vsp")`)**:
  - Build chined low-observable fuselage with `vk.add_loft_body(..., sections=[..., {"shape": "edit_curve", "edit_curve": {"u": ..., "points": ..., "corner_radii": ..., "curve_type": "pchip"}}])` or `rounded_rect` + `y`/`z` centerline offsets for dorsal/chin S-duct shaping.
  - Add swept lambda/trapezoidal wing (`vk.add_wing_panels`) + canted V-tail (`dihedral_deg=35`) with `vk.add_control_surface(vtail, "Ruddervator", mode="ruddervator")` (automatically binds paired Pitch `[+1,-1]` and Yaw `[+1,+1]` groups).
  - Add internal weapons bay via `vk.add_conformal_bay` + `vk.audit_geometry(pairs=[{"part_a": fuse, "part_b": bay, "mode": "packaging"}])`.
- **Native Aero & Structure (`vsp_analyze`)**:
  - Area-rule / S-duct check: `planar_slice` with `Norm={"type": "vec3d", "values": [[1, 0, 0]]}` + `eminton_lord` (`X_vec`, `Area_vec`) + `wave_drag` (with explicit `Sref`) for $M > 1.0$.
  - Pressures & structural mesh: `vspaero_sweep` with `cp_slices={"y": [0.8, 2.0]}` and `fea_mesh` with `fea_export_formats=["calculix"]`.
- **Conceptual Physics (`aerolib` via `run_python(runtime="engineering")`)**:
  - Set `aircraft_class="uav"`, `propulsion_type="fuel"`, `engine_type="jet"`, `airframe_topology="vtail_ucav"`, `vtol_mode="none_ctol"`, `propulsion_architecture="turbofan"`, `speed_regime="high_subsonic_transonic"`.
  - Class II weights automatically set `htail=0` (keeping V-tail only); `aerolib.performance(...)` runs Korn transonic $M_{dd}$ (`regime_analysis.transonic_korn`).
  - Define multi-leg combat mission using `kind` in `climb | cruise | loiter | dash (afterburner=True, payload_drop_kg=...) | descent (climb_m_s < 0) | reserve` — automatically tracks `combat_radius_km`, post-drop mass reduction, and excludes `loiter`/`reserve` from transit range.

---

## 6. Conventional, Canard/Twin-Boom, Supersonic & Existing-Model Checklists

- **Conventional Layout**: main wing + fuselage + H-tail + single centerline V-tail (`rotate_x=90, sym="none"`). Verify native lever arms, airfoil readback, real elevator/rudder control groups, converged stability, and trim (tail volume alone does not prove stability).
- **Canard & Twin Boom**: place canard ahead of main wing and symmetric booms from wing to aft empennage (independent bodies unless parenting is verified); keep canard/wing lift sharing explicit; canard stall sequencing requires viscous/sourced evidence beyond potential flow; share yaw groups deliberately on mirrored rudders.
- **Supersonic**: thin sections, high sweep, smooth Sears-Haack area ruling (`vsp_render(view_preset="section_sheet", area_ruling_ref="sears_haack")`), and `wave_drag` with matching `Sref` and `Mach > 1`. Separate wave-drag screening from transonic drag rise, shock-boundary-layer interaction, and thermal loads.
- **Free Combination / Hybrid Topologies**: compose any valid 4D taxonomy tuple (`airframe_topology × vtol_mode × propulsion_architecture × speed_regime`) explicitly without forcing legacy fixed-wing assumptions; verify every non-standard coupling with native readback and candid fidelity limits.
- **Existing Model Redesign**: start from `run_python(runtime="vsp", snapshot_ref="live", ...)` (auto-freezes live viewport model), preserve declared units, compare baseline vs modified under one shared reference tuple/flow/set policy, and save as a new candidate via `fs_write(action="save_candidate", ...)` unless overwrite is explicitly approved.
