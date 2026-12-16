---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes, and mission mass/energy closure across conventional, tailless, supersonic, rotorcraft, and eVTOL layouts.
version: 9.0.0
allowed-tools: []
---

# Aircraft concept design

Use this skill for a new aircraft concept, a multi-discipline trade study, or a mission sizing problem.

## Workflow

1. **Clarify only decision-driving inputs.** Ask once with concise options when mission range or endurance, payload, propulsion type, or takeoff mode is missing and materially changes the layout. When the user delegates assumptions, state them explicitly with units and proceed.
2. **Size the physics first.** Run `run_python(runtime="engineering")` with `import aerolib as al` to evaluate atmosphere (`al.atmosphere`), 2D airfoil polars (`al.airfoil`), constraint envelopes (`al.screen`), Pareto tradeoffs (`al.tradeoff`), Class II weights/V-n loads, and mission performance (`al.performance`). Keep the study proportional to the question; run optimization or broad sweeps only when the decision requires them.
3. **Build a parametric 3D model.** Run `run_python(runtime="vsp", snapshot_ref="blank", render="detail_4view")` with `import openvsp as vsp; import vspkit as vk` and `vk.finalize_aircraft(...)`. Use `fs_read(path="/docs/api/components")` or `/docs/api/vspkit` once when needed instead of guessing signatures. Inspect the rendered 4-view image and contact audit, and fix geometric defects before aerodynamic analysis.
4. **Verify with native analyses.** Batch independent solvers in one `vsp_analyze` call (`comp_mass`, `parasite_drag`, `vspaero_sweep`, `vspaero_stability`, and `wave_drag` when Mach > 1) using matching SI flow conditions and reference dimensions. Reconcile native loaded mass and CG against the sizing estimate, then update the project ledger (`al.ledger.update` / `al.buildup`) when a full design review is requested.
5. **Deliver cleanly.** Save a requested `.vsp3` through `fs_write(action="save_candidate", candidate_ref=..., path="/work/<name>.vsp3")`, which goes through normal user approval. Report assumptions, native receipts, margins with units, and remaining gaps separately.

## Engineering discipline

- Keep power and drag bookkeeping consistent across boundaries (aerodynamic thrust power, shaft power, electrical or fuel draw, and reserve energy). Never double-count drag or propulsion losses.
- Never extrapolate a single cruise point into a multi-segment mission proof, and never infer stability, trim, or structural clearance from geometry alone.
- Read `references/*.md` only when the configuration needs specialized archetype or multi-physics recipes. Never treat recipe examples as user requirements.

References: multiphysics-quickref.md, advanced-archetypes.md, sizing-and-mission.md.
