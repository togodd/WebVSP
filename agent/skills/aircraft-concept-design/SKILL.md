---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 6.4.0
allowed-tools: []
---

# Aircraft concept design

Use for a new concept, conflicting requirements, or a mission/energy trade. First confirm payload, mass, speed, range/endurance, altitude and operating segments; label every value as `user_input`, `verified_prior`, `contract_default` or `explicit_assumption`.

For sourced engineering facts, call `knowledge(action="kb_search", collection="engineering_priors")`. Use NumPy, SciPy and Ambiance in a reusable `vsp_python` script for screening calculations. Give the assumptions and distinguish calculated screening values from frozen native evidence.

For new geometry, use `workspace(action="freeze_blank")` and pass its `base_ref` as `snapshot_ref` to `vsp_python` with vspkit. For ordinary file reads, use `workspace(action="read", path="/work/<name>")` or `workspace(action="list", path="/work", recursive=true)`. For prior review, call `knowledge(action="kb_search", ...)` directly.

Ask only decisions that change the current deliverable. Never reuse values from a reference recipe as if the user supplied them; ask for missing payload, duration or load inputs before a mission calculation. Do not infer stability, performance, propulsion correction or electromagnetic signature from a configuration label or outline. Preserve partial evidence, source hashes, validity, missing evidence and superseded/conflicting-source reasons.

For multi-physics conceptual loops, use `design_ledger` actions (always read `version` first):
- `airfoil`: runs backend `NeuralFoil` (`model_size="large"`) 2D polar (`Clmax, Cdmin, Cm0, Mcrit, Mdd`) and returns `kulfan_parameters` (`upper_weights, lower_weights, TE_thickness, leading_edge_weight`) ready for `vspkit.set_airfoil(..., kulfan_parameters)`.
- `screen` / `tradeoff`: supports `propulsion_type` in `electric | fuel | evtol`, transonic/supersonic `Mach >= 0.7` (requires native `WaveDrag` or sourced `cd_wave`, otherwise returns `unverified`), continuous `AeroSandbox Opti` (IPOPT) Pareto front, and CasADi reverse-mode AD sensitivities.
- `loads_weight`: computes Raymer/Roskam Class II component weights (with domain warnings and a `vspkit.set_mass_props` plan), Payload-Fuel CG Potato envelope, and FAR-23/25 $V-n$ maneuver/Pratt gust envelope coupled to native `VSPAERO_Load` wing root bending moment.
- `dynamics`: computes 4-DOF longitudinal/lateral dynamic mode eigenvalues (Short Period, Phugoid, Dutch Roll, Roll, Spiral + MIL-F-8785C Level 1/2/3) and full-speed/CG elevator trim strictly from native `MassProp` 6-component inertia + `VSPAERO_Stab` derivatives (returns `unverified` if either is missing).

References: constraints.md, mission-closure.md, recipes.md, free-combination.md, conventional.md, flying-wing-bwb.md, canard-twin-boom.md, supersonic.md, evtol-rotorcraft.md, existing-redesign.md.
