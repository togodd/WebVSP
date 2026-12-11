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

0. **Clarify or Gate Feasibility First**: If critical architecture drivers (propulsion, numeric range/endurance, speed, or takeoff/VTOL mode) are unspecified, call `ask_user` ONCE with 2–4 concise recommended options before sizing. If requirements look physically extreme (e.g., high payload fraction + long electric range), run ONE `run_python(engineering)` script to test closure and compute 2–3 feasible trade alternatives before committing to 3D CAD.
1. **Consolidated sizing & airfoil selection (1–2 `run_python` calls with `aerolib`)**: read `/docs/api/aerolib` ONCE (it already contains all signatures, return keys, and runnable recipes), then combine `al.atmosphere(...)`, `al.airfoil(...)` (returns `kulfan_parameters` ready for `vk.set_airfoil`), and `al.tradeoff(...)`/`al.screen(...)` into 1–2 scripts. Do NOT probe return dicts one index per turn.
2. **Compose & visually inspect 3D CAD (`fs_write` + `run_python`)**: write a clean parametric script to `/work/build.py` (`PARAMS = {...}`, one `with vk.batch():` block composing `vk.add_fuselage` / `vk.add_wing_panels` / `vk.add_tail_assembly` / `vk.add_prop_unit` / `vk.add_packaging_bay`, ending with `vk.finalize_aircraft(..., length_unit="m")`), then run `run_python(script_path="/work/build.py", snapshot_ref="blank", render="detail_4view")`. Visually check the returned PNG for protruding bays, tractor/pusher orientation, or detached joints, and iterate via `fs_write(action="edit", old_text=..., text=...)`.
3. **1-call DAG multi-physics closure (`vsp_analyze`)**: feed `finalize_aircraft()`'s `sets` & `reference` into **one** `vsp_analyze(snapshot_ref=..., analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"], flow={...}, reference={..., "cg": "auto_from_mass"})` (+ `"wave_drag"` for Mach > 1). Phase-1 `comp_mass` + `parasite_drag` automatically inject exact native CG and ISA flow into Phase-2 VSPAERO.
4. **1-call ledger & multiphysics synthesis (`run_python` with `aerolib`)**: combine `al.ledger.update(baseline_ref=..., length_unit="m", specs=[...], mission={...}, load_cases=[...])`, `al.buildup(snapshot_ref=..., alpha_deg=..., include_dynamics=True, loads={...})`, and `al.performance(...)` into ONE consolidated script to close buildup + weight-balance + 4-DOF dynamics + mission closure + Class II/V-n + performance together.
5. **Deliver & report**: verify the final render PNGs alongside `geometry_audit`/`seam_audit`, obtain a durable `fs_write(action="save_candidate", candidate_ref=..., path="/work/<name>.vsp3")` receipt, and deliver a concise Chief-Engineer report with structured tables, source classes, residuals, and limitations.

Only read `references/*.md` when you specifically need specialized formulas (e.g. `advanced-archetypes.md` for eVTOL/BWB/supersonic, `multiphysics-quickref.md` for uncommon schema fields). Never reuse recipe numbers as user inputs, and never infer stability, performance, or signature from a configuration label or outline.

References: multiphysics-quickref.md, advanced-archetypes.md, sizing-and-mission.md.
