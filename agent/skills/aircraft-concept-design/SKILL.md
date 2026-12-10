---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 8.0.0
allowed-tools: []
---

# Aircraft concept design

Use for a new concept, conflicting requirements, or a mission/energy trade. First confirm payload, mass, speed, range/endurance, altitude, and operating segments; label every value as `user_input`, `verified_prior`, `contract_default`, or `explicit_assumption`.

For sourced engineering facts, call `fs_read(path="/priors", pattern=...)`. For quantitative sizing, constraint envelopes, NeuralFoil 2D airfoils, IPOPT Pareto fronts, Class II weights/V-n, 4-DOF dynamics, performance, and native buildup closure, write/run Python using `import aerolib as aero` via `run_python` (inspect exact signatures via `fs_read(path="/docs/api/aerolib")`). Reserve `import openvsp as vsp; import vspkit as vk` in `run_python` for OpenVSP 3D geometry construction.

## Fast Zero-to-One Closed-Loop Workflow

1. **Conceptual sizing & airfoil selection (`run_python` with `aerolib`)**: run `aero.atmosphere(...)`, `aero.airfoil(...)` (returns `kulfan_parameters` ready for `vk.set_airfoil`), `aero.screen(...)`, `aero.tradeoff(...)`, and `aero.loads_weight(...)` to establish MTOW, wing area, span, tail sizing, and target CG before building 3D CAD. Save reusable sizing scripts in `/work/sizing.py` with `fs_write`.
2. **Compose & inspect 3D CAD (`fs_write` + `run_python`)**: write a clean parametric script to `/work/build.py` (`PARAMS = {...}`, one `with vk.batch():` block composing `vk.insert_component` / `vk.add_fuselage` / `vk.add_wing_panels` / `vk.add_tail_assembly` / `vk.add_prop_unit` / `vk.add_packaging_bay`, ending with `vk.finalize_aircraft(..., length_unit="m")`), then run `run_python(script_path="/work/build.py", snapshot_ref="blank", render="detail_4view")`. Iterate by editing specific lines via `fs_write(action="edit", ...)` rather than resending full scripts.
3. **1-call DAG multi-physics closure (`vsp_analyze`)**: feed `finalize_aircraft()`'s `sets` & `reference` into `vsp_analyze(snapshot_ref=..., analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"], flow={...}, reference={..., "cg": "auto_from_mass"})` (+ `"wave_drag"` for Mach > 1). Phase-1 `comp_mass` + `parasite_drag` automatically inject exact native CG and ISA flow into Phase-2 VSPAERO.
4. **1-call ledger synthesis (`run_python` with `aerolib`)**: run `aero.buildup(snapshot_ref="<candidate_ref>", alpha_deg=..., include_dynamics=True, loads=...)` — auto-binds the baseline and matches the snapshot's latest native physics evidence to close buildup + weight-balance + 4-DOF dynamics + mission closure + Class II/V-n in one call, and run `aero.performance(...)` for full flight envelope & payload-range.
5. **Visual & delivery audit**: inspect the returned `vsp_render` PNGs (`detail_4view`, `xray`, `section_sheet`, or `blueprint_overlay` + `cg`/`neutral_point`) alongside deterministic `geometry_audit`/`seam_audit`/`mesh_quality`, repair visible defects before final delivery, and obtain a durable `fs_write(action="save_candidate", candidate_ref=..., path="/work/<name>.vsp3")` receipt.

Ask only decisions that change the current deliverable; when mission requirements are already provided, proceed autonomously through the full closed loop. Never reuse recipe numbers as user inputs, and never infer stability, performance, or signature from a configuration label or outline.

For detailed multi-physics payload fields, read `/skills/aircraft-concept-design/references/multiphysics-quickref.md` via `fs_read`:
- `aero.airfoil(...)`: NeuralFoil 2D polar + `kulfan_parameters` ready for `vk.set_airfoil`.
- `aero.screen(...)` / `aero.tradeoff(...)` / `aero.sweep(...)`: supports `electric | fuel | evtol | hybrid | unpowered` (`jet | turboprop | piston`), transonic/supersonic Mach, IPOPT Pareto front, and 2D carpet sweeps.
- `aero.buildup(...)` / `aero.loads_weight(...)` / `aero.dynamics(...)` / `aero.performance(...)`: 4D orthogonal taxonomy (`airframe_topology`, `vtol_mode`, `propulsion_architecture`, `speed_regime`), Class II weights, FAR-23/25 V-n loads, MIL-F-8785C 4-DOF modes + trim, and VTOL/tailsitter/jet-hover/Korn-$M_{dd}$ extensions.

References: multiphysics-quickref.md, advanced-archetypes.md, sizing-and-mission.md.
