# Multi-Physics Closed-Loop Quick Reference (v5 CodeAct)

Configuration-agnostic exact `aerolib` + `vspkit` + `vsp_analyze` recipes to complete a full conceptual loop in minimum turns.

## 1. Engineering Multi-Physics SDK (`run_python(runtime="engineering")`)

Import `aerolib as al` inside `run_python(runtime="engineering")`. You can chain multiple studies in **one** Python script!

### 2D Airfoil Polar + Kulfan CST (`al.airfoil`) + Atmosphere (`al.atmosphere`)
```python
import aerolib as al
atm = al.atmosphere(altitude_m=3000.0, speed_m_s=85.0, chord_m=1.25)
af = al.airfoil(
    name="naca2412", reynolds=atm["re_per_m"] * 1.25, mach=atm["mach"],
    alpha_min_deg=-6, alpha_max_deg=18, alpha_points=25,
    n_weights_per_side=6, sweep_c4_deg=0.0,
)
print("atm:", atm)
print("af summary:", af["summary"])
print("cst:", af["kulfan_parameters"])
```

### Continuous Pareto Tradeoff (`al.tradeoff`) & Constraint Screen (`al.screen`)
```python
trade = al.tradeoff(
    propulsion_type="fuel", engine_type="turboprop",
    altitude_m=3000, speed_m_s=85, duration_s=7200,
    payload_mass_kg=400, ar_bounds=[7.0, 12.0], ws_bounds=[800, 1800],
    cl_max=1.5, thrust_weight_available=0.25, oswald_e=0.80,
    empty_weight_fraction=0.56, propulsive_efficiency=0.82,
    reserve_fraction=0.15, bsfc_kg_kw_hr=0.31, cd0=0.024,
    assumption_source="user_input + prior",
)
# (For electric: battery_specific_energy_wh_kg; for jet: tsfc_kg_n_hr; hybrid & unpowered supported.)

scr = al.screen(
    conditions=[{"name": "cruise", "altitude_m": 3000, "speed_m_s": 85, "climb_m_s": 0}],
    wing_loadings_pa=[600, 900, 1200, 1500, 1800],
    cl_max=1.5, induced_factor=0.045, thrust_weight_available=0.25,
    assumption_source="user_input + prior",
    options={"propulsion_type": "fuel", "cd0": 0.024},
)
```

### Ledger Baseline + Mission Closure + Atomic Buildup + Dynamics + Loads + Performance
```python
al.ledger.update(
    baseline_ref="<candidate_ref>", length_unit="m",
    decision_note="Initial turboprop baseline",
    mission={
        "name": "Mission", "propulsion_type": "fuel", "engine_type": "turboprop",
        "fuel_available_kg": 180.0, "bsfc_kg_kw_hr": 0.30, "propulsive_efficiency": 0.80,
        "reserve_fraction": 0.15, "cl_max": 1.45,
        "assumption_source": "user_input + prior",
        "segments": [
            {"name": "climb", "kind": "climb", "altitude_m": 1500, "speed_m_s": 55, "climb_m_s": 5, "duration_s": 600},
            {"name": "cruise", "kind": "cruise", "altitude_m": 3000, "speed_m_s": 85, "climb_m_s": 0, "duration_s": 7200},
        ],
    },
    load_cases=[
        {"name": "empty", "items": []},
        {"name": "mtow", "items": [{"mass_kg": 300.0, "position_m": [2.2, 0.0, 0.0]}]},
    ],
)
# Pass vsp_analyze's returned evidence_map directly to al.buildup:
buildup = al.buildup(
    evidence={"comp_mass": "...", "parasite_drag": "...", "vspaero_sweep": "...", "vspaero_stability": "..."},
    alpha_deg=2.0,
    include_dynamics=True,
    dynamics_options={"max_deflection_deg": 25.0},
    loads={
        "aircraft_class": "ga", "category": "normal",
        "mtow_kg": 1200, "sref_m2": 14.0, "aspect_ratio": 9.0, "taper_ratio": 0.5,
        "t_c_ratio": 0.15, "sweep_c4_deg": 0.0, "fuselage_length_m": 8.0, "fuselage_diameter_m": 1.2,
        "htail_area_m2": 2.2, "vtail_area_m2": 1.3, "altitude_m": 3000, "v_cruise_m_s": 85,
        "cl_max": 1.5, "fuel_mass_kg": 180, "payload_mass_kg": 250,
    },
)
perf = al.performance(
    aircraft_class="ga", propulsion_type="fuel", engine_type="turboprop",
    mtow_kg=1200, sref_m2=14.0, aspect_ratio=9.0, cd0=0.024, oswald_e=0.80,
    cl_max=1.5, cruise_altitude_m=3000, v_cruise_m_s=85.0,
)
# Design-tree inspection / rollback:
# al.ledger.get() / al.ledger.rollback(candidate_ref="<earlier_candidate_ref>", decision_note="...")
# Discover any helper signature: al.help("buildup") or fs_read(path="/docs/api/aerolib")
```

### Recommended Minimal-Turn Closed Loop (5–6 tool calls total)
1. `run_python(runtime="engineering")`: `al.atmosphere` + `al.airfoil` + `al.tradeoff` / `al.screen` in ONE script.
2. `run_python(runtime="vsp", snapshot_ref="blank")`: ONE `with vk.batch():` script (geoms + CST airfoil + controls + mass + `vk.configure_vspaero` + `vk.finalize_aircraft`).
3. `vsp_render(snapshot_ref=cand_ref, length_unit="m")` + `vsp_analyze(snapshot_ref=cand_ref, analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"], ...)` in parallel! (If CG differs from `comp_mass`, rerun ONLY `["vspaero_sweep","vspaero_stability"]` on the **same** `snapshot_ref` with exact `comp_mass` `Xcg/Ycg/Zcg`.)
4. `run_python(runtime="engineering")`: `al.ledger.update(...)` → `al.buildup(..., include_dynamics=True, loads=...)` → `al.performance(...)` in ONE script.
5. `fs_write(action="save_candidate", candidate_ref=cand_ref, path="/work/<name>.vsp3")`.

## 2. Single-Call Parallel `vsp_analyze` Multi-Modality Batch

```json
{
  "snapshot_ref": "<candidate_ref>",
  "analyses": ["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"],
  "options": {
    "analysis": "vspaero_sweep",
    "conditions": {"alpha_start_deg": -2.0, "alpha_end_deg": 6.0, "alpha_points": 5},
    "settings": {
      "GeomSet": -1, "ThinGeomSet": 3, "RefFlag": 0, "Sref": 14.0, "bref": 11.2, "cref": 1.25,
      "Xcg": 2.4, "Ycg": 0.0, "Zcg": 0.0, "Vinf": 85.0, "Rho": 0.90925, "MachStart": 0.2588,
      "ReCref": 6.2e6, "WakeNumIter": 12
    },
    "mass": {"length_unit": "m", "mass_mode": "stored", "stored_mass_unit": "kg"}
  },
  "batch_options": {
    "parasite_drag": {"settings": {"LengthUnit": 2, "VelocityUnit": 1, "AltLengthUnit": 1, "FreestreamPropChoice": 0, "Vinf": 85.0, "Altitude": 3000.0, "Sref": 14.0, "RefFlag": 0, "GeomSet": 0}},
    "vspaero_stability": {"conditions": {"alpha_start_deg": 0.0, "alpha_end_deg": 2.0, "alpha_points": 2}}
  }
}
```
**Critical SI & VLM rules**:
- Match ISA `(Rho, a, mu)` at `Altitude` (from `al.atmosphere`) so `vspaero_sweep` (`Vinf`, `Rho`, `MachStart`, `ReCref`) matches `parasite_drag` (`AltLengthUnit=1, LengthUnit=2, VelocityUnit=1, Altitude=...`) within 1%, and match `Xcg/Ycg/Zcg` to `comp_mass` CG.
- Avoid thin/thin VLM intersections and wing-wake tail impingement: offset `VTail` root `z`/`x` ≥ 0.15 m from `HTail`, keep `HTail` clear of the wing wake (`z_wake ≈ z_wing - dx*tan(alpha)`), use `WakeNumIter=12..16`, omit `NumWakeNodes`.
- Supersonic (`Mach > 1.0`): add `"wave_drag"` with `batch_options.wave_drag.inputs={"Mach":{"type":"double","values":[1.6]},"Sref":{"type":"double","values":[27.87]}}`.

## 3. Programmatic CAD (`run_python(runtime="vsp")`) & `vsp_render`

Combine CST airfoil, `with vk.batch():` topology + controls + mass + `ModeMgr` + VSPAERO setup in **one** `run_python(runtime="vsp")` call, then run `vsp_render(snapshot_ref=..., length_unit="m")` and inspect the rendered PNG + deterministic `geometry_audit`.

### Exact `vspkit` Core Signatures
- `vk.batch()` — batches Pyodide↔WASM calls into C++ `liveApiBatch`.
- `vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0, y=0, z=0, rotate_x=0, aspect=None, parent="", projected_span=None)` → `{"geom_id","tip_le_xyz","tip_te_xyz","bbox",...}`
- `vk.add_fuselage(name, length, max_width=None, max_height=None, x=0, y=0, z=0, nose_type=..., tail_type=..., sections=None, sym="none", parent="")` → `{"geom_id","bbox",...}`
- `vk.add_pod(name, length, max_width, x=0, y=0, z=0, sym="none", parent="")` → `{"geom_id","copies","bbox"}` (`sym="xz"` for paired rails/nacelles)
- `vk.add_prop(name, diameter, blades=2, x=0, y=0, z=0, normal=(1,0,0), rpm=None, ct=None, cp=None, sym="none", parent="")` → `{"geom_id","copies","bbox",...}`
- `vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch"|"roll"|"yaw"|"elevon"|"flaperon", group_name=None, cs_group=None)` (`0.12 <= u_start < u_end <= 0.88`)
- `vk.set_airfoil(geom_id, spec, stations=None)` (`"naca2412"` or `kulfan_parameters` dict)
- `vk.set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None, shell=False, inertia=None)` (`cg=(dx,dy,dz)` is **geometry-local**, NOT world coords!)
- `vk.geometry_set(name, members)` → set index; `vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=<set>, RefFlag=0, Sref=..., bref=..., cref=..., Xcg=..., Ycg=..., Zcg=..., Vinf=..., Rho=..., MachStart=..., ReCref=..., WakeNumIter=16)`
- `vk.add_mode(...)` / `vk.bind_vspaero_mode(...)` / `vk.add_var_preset(...)` / `vk.add_adv_link(...)` / `vk.trim(...)`.
