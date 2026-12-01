---
name: stability-and-trim
description: Evaluate longitudinal static stability, neutral point, control-surface trim, and rigid-body modes from consistent native evidence. Use when CG, pitch slope, trim authority, or dynamic stability is in question.
version: 5.0.0
allowed-tools: []
---

# Stability and Trim

## Evidence

Use a completed, converged stability run or explicitly sourced derivatives. Record the snapshot, alpha grid, reference chord, CG, axis convention, density, speed, Mach, beta, and control groups.

Do not treat an input CG as a computed mass CG. Do not compare stability derivatives from different reference values.

## Signs and Metrics

In the OpenVSP aft-positive x convention:

- `CL_alpha` should be positive for a lifting aircraft.
- `CMy_alpha < 0` is the usual longitudinal static-stability condition.
- Positive static margin means the neutral point is aft of the CG.
- `CMy > 0` is a nose-up pitching moment.
- `CMy0 > 0` therefore means a nose-up zero-lift moment about the stated reference.

Derive static margin from the same alpha samples and reference chord. State whether derivatives are per radian or per degree.

## Control Trim

Use `vsp_trim_solve` with the actual active control group. It varies alpha and one real deflection within declared bounds. Consume the returned CL residual, CMy residual, Jacobian, control margin, and evaluation count.

Static stability and trim are different claims. A stable aircraft may lack trim authority. A trim solution does not prove stall margin, lateral-directional stability, or dynamic handling.

## Dynamic Modes

Use `vsp_analyze(action="dynamic_modes", ...)` only when mass, CG, inertia, moment reference, and aerodynamic derivatives are on the same snapshot and consistent. Report unstable eigenvalues as computed; do not suppress them.

## Delivery

State the reference CG and chord, derivative units, convergence grade, trim residuals, and limitations. Do not infer yaw stability from the absence of a vertical tail alone.

## References

- `trim-and-signs.md`: coordinate, moment, static-margin, and trim checks.
- `dynamic-modes.md`: mass-property and eigenvalue evidence requirements.
