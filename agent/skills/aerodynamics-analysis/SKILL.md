---
name: aerodynamics-analysis
description: Select and audit aerodynamic evidence from VSPAERO, parasite and wave drag, airfoil assumptions, and spanwise loads. Use before quoting lift, drag, L/D, stability derivatives, or aerodynamic trends.
version: 5.1.0
allowed-tools: []
---

# Aerodynamics Analysis

## Evidence Selection

Start from the question and the required fidelity:

- VLM: attached-flow lifting-surface trends with thin geometry.
- Panel: thicker geometry and more general attached-flow pressure modeling.
- Parasite drag: wetted-area buildup with explicit methods and units.
- Wave drag: supersonic area-rule screening only.
- Blade element: rotor or propeller performance with valid blade and section data.

Potential-flow methods do not prove viscous stall, transition, separation, buffet, or certification margins.

## Native Workflow

Use one frozen `snapshot_ref`. Batch independent analyses with `vsp_analyze(... analyses=[...])`. Keep reference dimensions, density, speed, Mach, Reynolds number, beta, and geometry sets consistent when comparing results.

Use `vk.configure_vspaero(mode='vlm')` for wing-only concept flow; hybrid must be
explicit. Start with the required 4–5 alpha points and `WakeNumIter=5..8`, then
increase only when residuals or sensitivity require it. `vsp_trim_solve` inherits
the frozen sets and defaults to 8 wake iterations.

`vspaero_stability` defaults to alpha zero and accepts up to five alpha points in one call. Use a separate sweep for broad alpha coverage. Consume the compact digest first and load full artifacts only when needed.

## Parasite Drag Conditions

For a model measured in meters, request `options.analysis='parasite_drag'` with
`options.settings={"LengthUnit":2,"VelocityUnit":1,"AltLengthUnit":1,
"Altitude":200,"Vinf":18,"Sref":1.5,"RefFlag":0,"FreestreamPropChoice":0}`.
These native enums mean meters, m/s and metric atmosphere (altitude in meters).
Do not assume enum zero means SI. Check `effective_inputs` and native `FC_*`
results. Standard atmosphere derives Mach and Reynolds number from speed/altitude;
use Mach alone (without Vinf) to select Mach velocity units. Explicit Reynolds per
unit model length uses `FreestreamPropChoice=5, Re_L=..., Mach=...`; do not add
inactive Vinf/Altitude inputs. Unknown or incompatible settings fail explicitly.
Other non-VSPAERO analyses require typed `options.inputs`, not `settings`.

## Convergence and Validity

Check residual grade, invalid cases, negative drag, lift-slope sign, and reference values. A successful solver exit is not convergence. A coarse but acceptable result may support concept trends only after its grade is stated.

Never average across incompatible references or flow conditions. Do not combine a total-drag polar with an induced-drag term already included in it.

## Drag and Airfoils

Use atmosphere-derived density and viscosity to estimate Reynolds number. A NACA code identifies a family, not measured CLmax or drag. Custom coordinates need ordered, closed, normalized surfaces and native readback.

Wave drag must use a matching reference area and a declared Mach range. It does not model transonic drag rise by itself.

## Delivery

State the method, snapshot, reference values, flow conditions, convergence, and limitations with each quoted value. Mark estimates and native results separately.

## References

- `vspaero-audit.md`: VSPAERO selection, coverage, and result audit.
- `airfoils-and-drag.md`: Reynolds, airfoil, parasite, induced, and wave-drag boundaries.
