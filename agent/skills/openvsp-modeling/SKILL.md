---
name: openvsp-modeling
description: Build, inspect, and safely modify OpenVSP geometry through native parameters, vspkit recipes, control surfaces, airfoils, mass properties, and VSPAERO settings. Use for candidate construction or exact parameter work.
version: 5.1.0
allowed-tools: []
---

# OpenVSP Modeling

## Workflow

1. Inspect the live model before freezing it with `vsp_base`.
2. Prefer one coordinated `vsp_python` build; use `vsp_design` for small edits.
3. `vk.add_*` returns a dict: use `wing = vk.add_wing(...)`, then
   `wing_id = wing['geom_id']`. Pass the ID string to `set_airfoil` and
   `add_control_surface`; passing the entire dict is invalid. Consume parameter
   IDs, section IDs and readback from that same returned object.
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

## VSPAERO Setup

Use `vk.vspaero_settings()` to read native settings and
`vk.configure_vspaero(mode='vlm', Sref=..., bref=..., cref=..., Xcg=...,
Vinf=..., MachStart=..., ReCref=..., WakeNumIter=6)` to write/read back.
For concept wing/body models, prefer VLM plus a separate ParasiteDrag buildup.
Choose hybrid only when thick/thin potential-flow coupling is explicitly required.
VLM/thin automatically selects a wing-only thin set,
`GeomSet=-1`, and lists excluded bodies. `mode='hybrid'` explicitly couples thick
bodies and thin wings; `mode='panel'` uses thick panels. Explicit set overrides
remain available. Do not put a fuselage in the thin set. Use ParasiteDrag for
viscous body drag. Study/trim inherits frozen geometry sets when omitted.

Start concept sweeps with 4–5 alpha points and wake iterations 5–8, honoring
requested alpha coverage. Increase fidelity when residuals or sensitivity warrant
it. A pure reference-CG translation leaves forces and neutral-point location
unchanged in the same steady linear-flow configuration, but changes moments and
static margin; mass changes, deflections and geometry changes require new evidence.
Use the tool signatures and native readbacks rather than dumping module source.
Compact Python receipts link full output/readback through `python_evidence`.

## Controls

Configure real control surfaces and native VSPAERO groups. For an XZ-mirrored wing, native copy orientations are reversed: physical symmetric
pitch uses native gains `[+1,-1]`, and physical antisymmetric roll uses `[+1,+1]`.
`vk.add_control_surface(mode='pitch'|'roll')` sets these signs and reads them back;
do not change them based on the apparent sign symmetry. `mode="elevon"` creates separate pitch and roll groups. Verify summed physical deflection when groups overlap.

## Mass Evidence

After explicit `vk.set_mass_props(geom_id, mass_kg=..., cg=(...))` or native
shell/solid assignments, request `comp_mass` with
`mass={"length_unit":"m","mass_mode":"stored","stored_mass_unit":"kg"}`.
This preserves stored point/shell/solid assumptions. Effective-solid mode instead
requires `densities_kg_m3={geom_id: density, ...}` for every nonblank geometry;
there is no `default` wildcard and it excludes stored point/shell masses.
Keep parasite and VSPAERO settings in separate calls when they need different
options; a multi-analysis batch shares its options.

## Readback and Retry

One controlled write plus readback is normal evidence. If a write is clamped or recomputed, inspect the active driver and dependents. Do not repeat the same failed write. Use name, family, and explicit section selectors rather than stale IDs.

## References

- `parameters.md`: parameter families, station semantics, drivers, and diagnostics.
- `geometry-patterns.md`: generic construction patterns and topology checks.
