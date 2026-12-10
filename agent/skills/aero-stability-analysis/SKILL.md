---
name: aero-stability-analysis
description: Select and validate native VSPAERO, drag, section/projection, propeller and stability analyses, bounded trim/studies, and evidence coupled flight dynamics.
version: 7.0.0
allowed-tools: []
---

# Aerodynamics and stability

Use after a frozen snapshot exists and a flow, reference, or stability question is explicit. Keep screening assumptions separate from native evidence.

## 1-Call DAG Multi-Physics Closure (Preferred Fast Path)

Pass `vk.finalize_aircraft()`'s returned `sets` (`oml_set`, `lifting_set`, `mass_set`) and `reference` (`sref`, `bref`, `cref`) directly into **one** `vsp_analyze` call with declarative `flow` and `reference` — the backend automatically derives SI ISA properties (`Vinf`, `MachStart`, `Rho`, `ReCref`), defaults `comp_mass` (`stored/kg/m`), runs Phase-1 (`comp_mass` + `parasite_drag`) in parallel, and injects the exact native CG (`Xcg/Ycg/Zcg`) and ISA flow into Phase-2 (`vspaero_sweep`, `vspaero_stability`, `wave_drag`):

```json
{
  "snapshot_ref": "<candidate_ref>",
  "analyses": ["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"],
  "flow": {"altitude_m": 6000, "mach": 0.72, "alpha_deg": [-2, 0, 2, 4, 6], "wake_iter": 24},
  "reference": {"sref": 20.0, "bref": 10.0, "cref": 2.1, "cg": "auto_from_mass", "oml_set": 4, "lifting_set": 5, "mass_set": 0}
}
```
Add `"wave_drag"` to `analyses` when Mach > 1. Then close the project ledger in **one** call (`version` is optional and `snapshot_ref` auto-binds baseline + matches latest physics evidence):
```json
{"action": "buildup", "snapshot_ref": "<candidate_ref>", "alpha_deg": 2.0, "include_dynamics": true}
```

## Solver Sets, Convergence, and Rigor Rules

- **Thin-only VLM**: use `GeomSet=-1` and `ThinGeomSet=<lifting-only set>` (`reference.lifting_set`) with explicit positive `Sref/bref/cref` and `RefFlag=0`. Never put thick fuselages or `"Packaging"` components into a thin VLM sweep. When an existing model lacks a lifting-only set, create user set `>= 3` (`LiftingThin`) via `vsp_edit` or `vk.geometry_set`, and analyze the NEW `candidate_ref`.
- **Existing `.vsp3` models**: inspect saved sets/reference/conditions first (`vsp_inspect(action="model", snapshot_ref=..., include=["sets"])`). Omit `conditions` to reuse the saved alpha grid; pass only requested overrides.
- **Wake & convergence**: routine VLM sweeps use `WakeNumIter=16..32` (`24` for trim; capped at `64`). Standard convergence is `log10(MaxResidual) <= -2`. If `CLtot` is non-finite, inspect sets, `RefFlag=0`, positive `Sref/bref/cref`, and intersections before retrying — never resubmit identical inputs. On extreme-sweep LERX/delta configurations where wake roll-up limits VLM residual over clean attached alphas (`-2..6°`), run at most one diagnostic retry and report the exploratory residual grade candidly.
- **Single-point stability**: `vspaero_stability` runs 10–30× faster at `alpha_points=1` (automatically selected when batched with `vspaero_sweep`). Always evaluate stability about the actual `comp_mass` CG (handled automatically by the 1-call DAG or via `mass_cg_reconciliation`).
- **Modality boundaries**: keep `WaveDrag` (pass both `Mach` and `Sref`), `ParasiteDrag` (SI ISA: `LengthUnit=2, VelocityUnit=1, AltLengthUnit=1, FreestreamPropChoice=0`), `BladeElement` (`inputs.PropID`), `PlanarSlice`, `Projection`, `EmintonLord`, `GeometryAnalysis`, and `FeaMesh` (`fea_export_formats`) distinct. WaveDrag does not verify transonic drag rise; potential flow does not verify viscous stall or closed-loop safety; BEM describes geometry only.
- **Bounded optimization**: use `vsp_python` with `vk.trim` or `vk.study` (`max_solver_launches > 0`) for bounded native trim/parameter studies, and feed verified receipts into `design_ledger` (`buildup` / `dynamics`) for MIL-F-8785C 4-DOF modal eigenvalues.

References: vspaero-and-drag.md, stability-trim-and-dynamics.md.
