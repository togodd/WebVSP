---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 6.5.0
allowed-tools: []
---

# Aircraft concept design

Use for a new concept, conflicting requirements, or a mission/energy trade. First confirm payload, mass, speed, range/endurance, altitude and operating segments; label every value as `user_input`, `verified_prior`, `contract_default` or `explicit_assumption`.

For sourced engineering facts, call `knowledge(action="kb_search", collection="engineering_priors")`. For quantitative sizing, constraint envelopes, and Breguet/energy closure, call `design_ledger` (`action="screen"` / `"tradeoff"` / `"buildup"`) rather than hand-writing sizing/Breguet arithmetic in `vsp_python` (reserve `vsp_python` strictly for OpenVSP 3D geometry construction). Give the assumptions and distinguish calculated screening values from frozen native evidence.

For new geometry, use `workspace(action="freeze_blank")` and pass its `base_ref` as `snapshot_ref` to a single Programmatic Tool Calling `vsp_python` script (`with vk.batch():` + CST airfoil + mass + controls + optional `vk.trim()`). After major topology creation, call `vsp_inspect(action="render", snapshot_ref=..., annotations={"length_unit": "m"})` for visual self-check. For multi-analysis verification on a frozen snapshot, use **one parallel `vsp_analyze`** call with `analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"]` (+ optional `"wave_drag"`) and pass its `evidence_map` directly to **`design_ledger(action="buildup", include_dynamics=True, loads=...)`** to close buildup + dynamics + mission_closure + Class II/V-n in one step.

Ask only decisions that change the current deliverable; when the user has already provided the mission requirements, proceed autonomously through the full closed loop without pausing on intermediate sizing arithmetic. Never reuse values from a reference recipe as if the user supplied them; ask for missing payload, duration or load inputs before a mission calculation. Do not infer stability, performance, propulsion correction or electromagnetic signature from a configuration label or outline. Preserve partial evidence, source hashes, validity, missing evidence and superseded/conflicting-source reasons.

For multi-physics conceptual loops, load `references/multiphysics-quickref.md` **once** and invoke tools directly with its exact verified payloads — **do NOT call `tool_contract` or `python_api` upfront** unless a tool call actually returns `INVALID_ARGUMENT`. Always pass the latest ledger `version`:
- `airfoil`: runs backend `NeuralFoil` (`model_size="large"`) 2D polar (`Clmax, Cdmin, Cm0, Mcrit, Mdd`) and returns `kulfan_parameters` (`upper_weights, lower_weights, TE_thickness, leading_edge_weight`) ready for `vspkit.set_airfoil(..., kulfan_parameters)`.
- `screen` / `tradeoff`: supports `propulsion_type` in `electric | fuel | evtol | hybrid | unpowered`, `engine_type` in `jet | turboprop | piston` (`bsfc_kg_kw_hr` + `propulsive_efficiency` or `tsfc_kg_n_hr`), transonic/supersonic `Mach >= 0.7`, continuous `AeroSandbox Opti` (IPOPT) Pareto front, and CasADi reverse-mode AD sensitivities.
- `buildup` / `loads_weight` / `dynamics` / `performance` / `rollback`: atomic same-snapshot synthesis of native `MassProp` + `ParasiteDrag` + `VSPAERO` (`sweep`+`stab`+`lod`) + optional `WaveDrag`, auto-linked to Raymer/Roskam Class II weights, Payload-Fuel CG Potato, FAR-23/25 $V-n$ envelope, 4-DOF dynamic modes (MIL-F-8785C Level 1/2/3) + elevator trim, cross-configuration performance/flight-envelope/DAPCA-IV cost (`action="performance"`), and design-tree rollback/branch comparison (`action="rollback"`, `vsp_compare(action="ledger_nodes")`).

References: multiphysics-quickref.md, constraints.md, mission-closure.md, recipes.md, free-combination.md, conventional.md, flying-wing-bwb.md, canard-twin-boom.md, supersonic.md, evtol-rotorcraft.md, existing-redesign.md.
