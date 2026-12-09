---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 7.0.0
allowed-tools: []
---

# Aircraft concept design

Use for a new concept, conflicting requirements, or a mission/energy trade. First confirm payload, mass, speed, range/endurance, altitude, and operating segments; label every value as `user_input`, `verified_prior`, `contract_default`, or `explicit_assumption`.

For sourced engineering facts, call `knowledge(action="kb_search", collection="engineering_priors")`. For quantitative sizing, constraint envelopes, and Breguet/energy closure, call `design_ledger` (`action="screen"` / `"tradeoff"` / `"buildup"` / `"performance"` — `version` is optional and auto-resolved atomically) rather than hand-writing sizing arithmetic in `vsp_python`. Reserve `vsp_python` for OpenVSP 3D geometry construction.

## Fast Zero-to-One Closed-Loop Workflow

1. **Build & inspect in 1 call**: call `vsp_python(code=..., render="detail_4view")` directly (`snapshot_ref` defaults to `"blank"` — no separate `freeze_blank` call needed!). Combine `with vk.batch():` + CST airfoil + dual-Set `"Packaging"` / `"External_OML"` + controls + mass + `vk.configure_vspaero(...)` in one script. Remember `vk.set_mass_props(..., cg=[...])` uses **component-local** offsets from `X_Rel_Location/Y/Z` (never pass world coordinates as local `cg`). On any preflight/runtime error or visual tweak, patch incrementally via `vsp_python(snapshot_ref=..., script_ref=..., edits=[...])`.
2. **1-call DAG multi-physics closure**: call `vsp_analyze(snapshot_ref=..., analyses=["comp_mass","parasite_drag","vspaero_sweep","vspaero_stability"], flow={...}, reference={..., "cg": "auto_from_mass"})` (+ `"wave_drag"` for Mach > 1). Phase-1 `comp_mass` + `parasite_drag` automatically inject exact native CG and ISA flow into Phase-2 VSPAERO.
3. **1-call ledger synthesis**: call `design_ledger(action="buildup", snapshot_ref=<candidate_ref>, alpha_deg=...|required_cl=..., include_dynamics=True, loads=...)` — auto-binds the baseline and matches the snapshot's latest native physics evidence to close buildup + weight-balance + dynamics + mission_closure + Class II/V-n in one call.
4. **Visual & delivery audit**: inspect the returned `vsp_render` PNGs (`detail_4view`, `xray`, `section_sheet`, or `blueprint_overlay` + `cg`/`neutral_point`) alongside deterministic `geometry_audit`/`seam_audit`/`mesh_quality`, repair visible defects before final delivery, and obtain a durable `workspace(action="save_candidate", ...)` receipt.

Ask only decisions that change the current deliverable; when mission requirements are already provided, proceed autonomously through the full closed loop. Never reuse recipe numbers as user inputs, and never infer stability, performance, or signature from a configuration label or outline.

For multi-physics ledger payload schemas, load `references/multiphysics-quickref.md` once:
- `airfoil`: backend `NeuralFoil` 2D polar + `kulfan_parameters` ready for `vk.set_airfoil`.
- `screen` / `tradeoff` / `sweep`: supports `electric | fuel | evtol | hybrid | unpowered` (`jet | turboprop | piston`), transonic/supersonic Mach, IPOPT Pareto front, and 2D carpet sweeps.
- `buildup` / `loads_weight` / `dynamics` / `performance` / `rollback`: 4D orthogonal taxonomy (`airframe_topology`, `vtol_mode`, `propulsion_architecture`, `speed_regime`), Class II weights, FAR-23/25 V-n loads, MIL-F-8785C 4-DOF modes + trim, VTOL/tailsitter/jet-hover/Korn-$M_{dd}$ extensions, and design-tree rollback.

References: multiphysics-quickref.md, advanced-archetypes.md, sizing-and-mission.md.
