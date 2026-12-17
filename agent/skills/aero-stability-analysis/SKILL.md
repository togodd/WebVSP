---
name: aero-stability-analysis
description: Select and validate native VSPAERO, drag, section/projection, propeller, and stability analyses, bounded trim studies, and evidence-coupled flight dynamics.
version: 9.0.0
allowed-tools: []
---

# Aerodynamics and stability

Use this skill after a frozen model snapshot exists and aerodynamic, drag, mass, or stability evaluation is requested. Keep conceptual estimates separate from native solver receipts.

## Single-call batched multi-physics workflow

Pass the sets (`oml_set`, `lifting_set`, `mass_set`) and reference dimensions (`sref`, `bref`, `cref`) from `vk.finalize_aircraft()` into one `vsp_analyze` call with shared SI `flow` and `reference`. The backend derives ISA conditions, runs Phase 1 (`comp_mass` and `parasite_drag`) in parallel, and passes the measured native CG (`Xcg/Ycg/Zcg`) into Phase 2 (`vspaero_sweep`, `vspaero_stability`, `wave_drag`):

```json
{
  "snapshot_ref": "<candidate_ref>",
  "analyses": ["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"],
  "flow": {"altitude_m": 6000, "mach": 0.72, "alpha_deg": [-2, 0, 2, 4, 6], "wake_iter": 24},
  "reference": {"length_unit": "m", "sref": 20.0, "bref": 10.0, "cref": 2.1, "cg": "auto_from_mass", "oml_set": "<sets.oml_set>", "lifting_set": "<sets.lifting_set>", "mass_set": 0}
}
```

Add `"wave_drag"` when Mach > 1. Close the project ledger in one `run_python(runtime="engineering")` call:

```python
import aerolib as al
res = al.buildup(snapshot_ref="<candidate_ref>", alpha_deg=2.0, include_dynamics=True)
bu = res["buildup"]
print(bu["status"], bu.get("stability"), bu.get("drag"))
```

## Solver sets, convergence, and method limits

- **Thin-only VLM**: Use `GeomSet=-1`, `ThinGeomSet=<lifting set>`, and `RefFlag=0` with explicit positive `Sref`, `bref`, and `cref`. Exclude thick fuselages and `"Packaging"` components from thin VLM sets. If an existing model lacks a lifting-only set, create one with `vk.geometry_set` and analyze the new `candidate_ref`.
- **Existing models**: Inspect saved sets, reference dimensions, and conditions first with `vsp_inspect`. Pass only the overrides requested.
- **Wake and convergence**: Use `WakeNumIter` between 16 and 32 for routine sweeps (24 for trim, capped at 64). Standard convergence requires `log10(MaxResidual) <= -2`. If `CLtot` is non-finite, check sets, `RefFlag=0`, positive reference values, and intersections before retrying instead of resubmitting unchanged inputs. Report unconverged or exploratory residuals candidly.
- **Single-point stability**: Run `vspaero_stability` at one alpha point (automatic when batched with `vspaero_sweep`) about the actual `comp_mass` CG.
- **Modality scope**: Keep `wave_drag` (requires `Mach` and `Sref`), `parasite_drag` (SI ISA), `blade_element` (`PropID`), `planar_slice`, `projection`, `eminton_lord`, `geometry_check` (native `GeometryAnalysis`), `surface_intersection`, and `fea_mesh` distinct. WaveDrag does not model transonic drag rise, potential flow does not predict viscous stall or closed-loop flight safety, and BladeElement describes geometry rather than thrust.
- **Bounded trim and dynamics**: Use `run_python(runtime="vsp", max_solver_launches=...)` with `vk.trim` or `vk.study` for bounded trim/parameter sweeps, and feed verified receipts into `al.buildup(...)` or `al.dynamics(...)` for MIL-F-8785C 4-DOF modal eigenvalues.

References: vspaero-and-drag.md, stability-trim-and-dynamics.md.
