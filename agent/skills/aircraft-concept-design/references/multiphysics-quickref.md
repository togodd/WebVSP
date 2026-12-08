# Multi-Physics Closed-Loop Quick Reference

Configuration-agnostic exact parameter keys to complete a full conceptual loop in minimum turns (avoid repeated `tool_contract` / `python_api` probing).

## 1. Exact `design_ledger` Action Keys (always pass latest `version`)

### `action="airfoil"` (NeuralFoil 2D polar + Kulfan CST)
```json
{
  "action": "airfoil", "version": 0,
  "airfoil": {
    "name": "naca2412", "reynolds": 2.5e6, "mach": 0.25,
    "alpha_min_deg": -6, "alpha_max_deg": 18, "alpha_points": 25,
    "n_weights_per_side": 6, "sweep_c4_deg": 0.0, "model_size": "large"
  }
}
```
Returns `summary` (`cl_max`, `cd_min`, `cm0`, `mach_dd`, `cl_max_3d_est`) and `kulfan_parameters` (`upper_weights`, `lower_weights`, `TE_thickness`, `leading_edge_weight`).

### `action="update"` (ModelBaseline + MissionSpec + LoadCases + Specs + Lineage)
```json
{
  "action": "update", "version": 1,
  "baseline_ref": "<candidate_ref>", "length_unit": "m",
  "parent_candidate_id": "<optional_parent_ref>",
  "decision_note": "Why this branch/baseline was created",
  "mission": {
    "name": "Mission name",
    "propulsion_type": "fuel",
    "engine_type": "turboprop",
    "fuel_available_kg": 180.0,
    "bsfc_kg_kw_hr": 0.30,
    "propulsive_efficiency": 0.80,
    "reserve_fraction": 0.15,
    "cl_max": 1.45,
    "assumption_source": "user_input + prior.breguet.fuel_and_evtol",
    "segments": [
      {"name": "climb", "kind": "climb", "altitude_m": 1500, "speed_m_s": 55, "climb_m_s": 5, "duration_s": 600},
      {"name": "cruise", "kind": "cruise", "altitude_m": 3000, "speed_m_s": 85, "climb_m_s": 0, "duration_s": 7200}
    ]
  },
  "load_cases": [
    {"name": "empty", "items": []},
    {"name": "mtow", "items": [{"mass_kg": 300.0, "position_m": [2.2, 0.0, 0.0]}]}
  ]
}
```
(For `propulsion_type="electric"` supply `energy_available_wh`, `propulsive_efficiency`; for `engine_type="jet"` supply `tsfc_kg_n_hr`; for `evtol` also supply `hover_disk_loading_pa`, `figure_of_merit`; `hybrid` accepts both `fuel_available_kg` + `energy_available_wh` + `hybrid_power_ratio`; `unpowered` supports sailplane glide closure. `specs` is optional — omit `specs` when `mission` + `load_cases` already capture your requirements; if passed, each `DesignSpec` allows `id, name, quantity (span|area|mass|xcg|ycg|zcg|drag|static_margin|mission_energy|mission_fuel|range), unit, lower, upper, hard`.)

### `action="buildup"` (Atomic Buildup + Dynamics + Mission Closure + Optional Class II / V-n)
Pass `vsp_analyze`'s returned `evidence_map` directly:
```json
{
  "action": "buildup", "version": 2,
  "evidence": {"comp_mass": "...", "parasite_drag": "...", "vspaero_sweep": "...", "vspaero_stability": "..."},
  "alpha_deg": 2.0,
  "include_dynamics": true,
  "dynamics": {"max_deflection_deg": 25.0},
  "loads": {
    "aircraft_class": "ga", "category": "normal",
    "mtow_kg": 1200, "sref_m2": 14.0, "aspect_ratio": 9.0, "taper_ratio": 0.5,
    "t_c_ratio": 0.15, "sweep_c4_deg": 0.0, "fuselage_length_m": 8.0, "fuselage_diameter_m": 1.2,
    "htail_area_m2": 2.2, "vtail_area_m2": 1.3, "altitude_m": 3000, "v_cruise_m_s": 85,
    "cl_max": 1.5, "fuel_mass_kg": 180, "payload_mass_kg": 250
  }
}
```

### `action="screen"` (Constraint Envelope — run AFTER `buildup` establishes `CD0`)
```json
{
  "action": "screen", "version": 1,
  "conditions": [{"name": "cruise", "altitude_m": 3000, "speed_m_s": 85, "climb_m_s": 0}],
  "wing_loadings_pa": [600, 900, 1200, 1500, 1800],
  "cl_max": 1.5, "induced_factor": 0.045, "thrust_weight_available": 0.25,
  "assumption_source": "user_input + prior",
  "options": {"propulsion_type": "fuel"}
}
```

### `action="tradeoff"` (IPOPT Continuous Pareto + Reverse-Mode AD — works BEFORE or AFTER 3D modeling!)
```json
{
  "action": "tradeoff", "version": 2,
  "study": {
    "propulsion_type": "fuel", "engine_type": "turboprop",
    "altitude_m": 3000, "speed_m_s": 85, "duration_s": 7200,
    "payload_mass_kg": 400, "ar_bounds": [7.0, 12.0], "ws_bounds": [800, 1800],
    "cl_max": 1.5, "thrust_weight_available": 0.25, "oswald_e": 0.80,
    "empty_weight_fraction": 0.56, "propulsive_efficiency": 0.82,
    "reserve_fraction": 0.15, "bsfc_kg_kw_hr": 0.31, "cd0": 0.024,
    "assumption_source": "user_input + prior"
  }
}
```
(For `propulsion_type="electric"` replace `bsfc_kg_kw_hr` with `battery_specific_energy_wh_kg`; for `engine_type="jet"` use `tsfc_kg_n_hr`; `hybrid` and `unpowered` are also supported.)

### `action="performance"` / `action="rollback"` & `vsp_compare(action="ledger_nodes")`
- `design_ledger(action="performance", version=..., performance={...})`: cross-configuration Payload-Range, Takeoff/Landing/VTOL field, Climb & Ceilings, $V-h$ flight envelope, Glider MacCready/Helicopter power curves, and DAPCA-IV lifecycle cost across all 8 vehicle classes.
- `design_ledger(action="rollback", version=..., baseline_ref="<earlier_candidate_ref>", decision_note="...")`: roll back the active ledger baseline to a prior design-tree node without losing branch history.
- `vsp_compare(action="ledger_nodes", candidate_a="...", candidate_b="...")`: compare two design-tree branches side-by-side.

### Recommended Minimal-Turn Closed Loop (5–7 tool calls total)
1. `design_ledger(action="airfoil")` + `workspace(action="freeze_blank")` (parallel)
2. `design_ledger(action="tradeoff")` or `"screen"` (optional quantitative sizing)
3. `vsp_python` (ONE `with vk.batch():` script building all geoms + CST airfoil + controls + mass + `vk.configure_vspaero`)
4. `vsp_analyze(analyses=["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"], ...)` (ONE parallel batch!)
   *(Tip on CG alignment & budget: `buildup` requires all 3 axes `Xcg, Ycg, Zcg` of `vspaero_sweep` to match `comp_mass` CG within `1e-4`—high/low wings have non-zero `Zcg`! Do **not** burn repeated 4-analysis batches nudging wing X by 0.1 m; instead, once the layout/mass CG is reasonable, run **one** cheap 2-analysis call `vsp_analyze(analyses=["vspaero_sweep", "vspaero_stability"])` on the **same** `snapshot_ref` with exact `Xcg, Ycg, Zcg` from `comp_mass` and reuse the existing `comp_mass` + `parasite_drag` evidence.)*
5. `design_ledger(action="update")` (baseline + mission + load_cases) → `design_ledger(action="buildup", include_dynamics=true, loads=...)`
6. `workspace(action="save_candidate", candidate_ref=..., path="/work/<name>.vsp3")` (+ optional `vsp_inspect(action="render")` self-check)
Do **not** call `tool_contract` or `python_api` upfront—all keys above are exact and validated.

## 2. Single-Call Parallel `vsp_analyze` Multi-Modality Batch

Run all four native analyses in **one parallel call** on the same frozen snapshot (reusing the snapshot hash):
```json
{
  "snapshot_ref": "<candidate_ref>",
  "analyses": ["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"],
  "options": {
    "analysis": "vspaero_sweep",
    "conditions": {"alpha_start_deg": -2.0, "alpha_end_deg": 6.0, "alpha_points": 5},
    "settings": {
      "GeomSet": -1, "ThinGeomSet": 3, "RefFlag": 0,
      "Sref": 14.0, "bref": 11.2, "cref": 1.25,
      "Xcg": 2.4, "Ycg": 0.0, "Zcg": 0.0,
      "Vinf": 85.0, "Rho": 0.90925, "MachStart": 0.2588, "ReCref": 6.2e6,
      "WakeNumIter": 12
    },
    "mass": {"length_unit": "m", "mass_mode": "stored", "stored_mass_unit": "kg"}
  },
  "batch_options": {
    "parasite_drag": {
      "settings": {
        "LengthUnit": 2, "VelocityUnit": 1, "AltLengthUnit": 1,
        "FreestreamPropChoice": 0, "Vinf": 85.0, "Altitude": 3000.0,
        "Sref": 14.0, "RefFlag": 0, "GeomSet": 0
      }
    },
    "vspaero_stability": {
      "conditions": {"alpha_start_deg": 0.0, "alpha_end_deg": 2.0, "alpha_points": 2}
    }
  }
}
```
**Critical SI & VSPAERO VLM rules**:
- Compute ISA `(Rho, a, mu)` at `Altitude` (using standard `math` formulas in `vsp_python`) so `vspaero_sweep` `Vinf`, `Rho`, `MachStart = Vinf / a`, and `ReCref = Rho * Vinf * cref / mu` match `parasite_drag`'s US76 ISA (`AltLengthUnit=1`, `LengthUnit=2`, `VelocityUnit=1`) within 1%, and match `Xcg/Ycg/Zcg` to `comp_mass` CG (or a declared load case CG). If `buildup` reports a CG mismatch, do **not** rebuild in `vsp_python` — simply re-run `vsp_analyze(analyses=["vspaero_sweep", "vspaero_stability"])` on the **same frozen snapshot** with `Xcg/Ycg/Zcg` set to the exact `comp_mass` `mass_properties.cg` and reuse the existing `comp_mass`/`parasite_drag` refs!
- Avoid thin/thin VLM Kutta-edge intersections and wing-wake impingement on the tail: offset `VTail` root `z` or `x` by ≥ 0.15 m from `HTail`, and place `HTail` clear of the main-wing wake path at cruise/sweep alpha (`z_wake ≈ z_wing - dx * tan(alpha)`, e.g., T-tail/cruciform above wing OR low `HTail` `z ≤ -0.15 m` below a high wing with `alpha_start=-2, alpha_end=6, alpha_points=5`), using `WakeNumIter=12..16` (omitting `NumWakeNodes`).
- Never page raw `artifact_get(query="data")` chunks after `vsp_analyze`: `vsp_analyze` `digest` + `evidence_map` already contain all summary metrics and artifact refs needed directly by `design_ledger(action="buildup")`.
- For supersonic cases (`Mach > 1.0`), append `"wave_drag"` to `analyses` with `"batch_options": {"wave_drag": {"inputs": {"Mach": {"type": "double", "values": [1.4]}}}}`.

## 3. Programmatic Tool Calling (`vsp_python` + `vk.batch()`) & Visual Self-Check

Combine CST airfoil application, `with vk.batch():` topology + control surfaces + mass properties + `ModeMgr` + VSPAERO setup (+ optional `vk.trim()`) inside **one** `vsp_python` script. Immediately verify layout/intersections after major topology creation with `vsp_inspect(action="render", snapshot_ref=..., annotations={"length_unit": "m"})` (do not call `knowledge(action="vision")` on rendered snapshots; `vision` is only for external reference images).

### Exact `vspkit` Core Signatures (zero `python_api` probing needed)
- `vk.batch()` — context manager batching parameter reads/writes into C++ `liveApiBatch`.
- `vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil=None, sym="xz", x=0, y=0, z=0, rotate_x=0, aspect=None, parent=None, projected_span=None)` → `{"geom_id": ...}` (pass `kulfan_parameters` directly to `airfoil=`).
- `vk.add_fuselage(name, length, max_width, max_height, x=0, y=0, z=0, nose_type=..., tail_type=..., sections=None, sym="none", parent=None)` → `{"geom_id": ...}`.
- `vk.add_prop(name, diameter, blades=3, x=0, y=0, z=0, normal=None, rpm=None, ct=None, cp=None, parent=None)` → `{"geom_id": ...}`.
- `vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch"|"roll"|"yaw"|"elevon", group_name=None, cs_group=None)` (keep `0.12 <= u_start < u_end <= 0.88`, e.g. aileron `0.55..0.85`, elevator/rudder `0.15..0.85`, to avoid degenerate tip-sliver triangles in VSPAERO VLM).
- `vk.set_airfoil(geom_id, spec, stations=None)` (`spec` accepts `"naca2412"` or `kulfan_parameters` dict).
- `vk.set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None, shell=None, inertia=None)` (**IMPORTANT**: `cg=(dx, dy, dz)` is in **geometry-local** coordinates relative to that geometry's `(x, y, z)` origin — e.g., on `MainWing` at `x=WING_X`, pass local `cg=(0.35*cref, 0, 0)` NOT `(WING_X+..., 0, ...)`, so `comp_mass` CG stays near 25–30% MAC for positive static margin `CMy_alpha < 0`!).
- `vk.geometry_set(name, members)` → integer set index (use for `ThinGeomSet`).
- `vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=<set>, RefFlag=0, Sref=..., bref=..., cref=..., Xcg=..., Ycg=..., Zcg=..., Vinf=..., Rho=..., MachStart=..., ReCref=..., WakeNumIter=16)` (omit `NumWakeNodes` unless explicitly needed; OpenVSP auto-sizes wake nodes cleanly).
- `vk.add_mode(name, geom_set, thin_geom_set, settings)` / `vk.bind_vspaero_mode(mode_id)` / `vk.add_var_preset(name, settings)` / `vk.add_adv_link(name, inputs, outputs, code)`.
- `vk.trim(variables, residuals, *, max_evaluations=..., tolerance=...)`.
- Note: standard `math` ISA formulas work identically in both browser Pyodide and native Sidecar (`ambiance` is also available in the backend/Sidecar environment when running natively).
