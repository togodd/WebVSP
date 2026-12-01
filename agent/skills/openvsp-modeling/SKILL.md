---
name: openvsp-modeling
description: Build, inspect, and safely modify OpenVSP geometry through native parameters, vspkit recipes, control surfaces, airfoils, mass properties, and VSPAERO settings. Use for candidate construction or exact parameter work.
version: 5.0.0
allowed-tools: []
---

# OpenVSP Modeling

## Workflow

1. Inspect the live model before freezing it with `vsp_base`.
2. Prefer one coordinated `vsp_python` build; use `vsp_design` for small edits.
3. Consume the returned `geom_id`, parameter IDs, section IDs, and readback.
4. Inspect the frozen candidate with `vsp_inspect(action="candidate", ...)`.
5. Analyze only the frozen `snapshot_ref`.
6. Save a verified candidate with `workspace_io(action="save", ...)` when requested.

Never apply a candidate to the live model without explicit user intent and approval.

## Native Invariants

- Preserve or ask for native length and mass units.
- `TotalSpan`, `TotalArea`, and `TotalAR` are whole-geometry aggregates. Panel inputs use station-scoped parameters.
- `XSec_0` is the root source station. The first real wing panel is normally `XSec_1` or later.
- `Sweep` is measured at `Sweep_Location`; only location zero supports calling it leading-edge sweep.
- A derived or driver-controlled value that does not read back must not be reported as changed.

## Geometry

Use `vk.add_wing`, `vk.add_wing_panels`, `vk.add_fuselage`, `vk.add_prop`, and `vk.add_boom`. Use `vk.set_airfoil` for profiles or coordinate files. Use one `vk.translate_geometry` call for a coordinated move and consume its descendant report.

For multi-panel wings, keep chord continuity and verify each station. For fuselages, inspect width, height, shape, and normalized station location after topology changes.

## Controls

Configure real control surfaces and native VSPAERO groups. Symmetric pitch uses equal left/right gains; antisymmetric roll uses opposite gains. `mode="elevon"` creates separate pitch and roll groups. Verify summed physical deflection when groups overlap.

## Readback and Retry

One controlled write plus readback is normal evidence. If a write is clamped or recomputed, inspect the active driver and dependents. Do not repeat the same failed write. Use name, family, and explicit section selectors rather than stale IDs.

## References

- `parameters.md`: parameter families, station semantics, drivers, and diagnostics.
- `geometry-patterns.md`: generic construction patterns and topology checks.
