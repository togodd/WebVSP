# Stability, Trim Conventions, Dynamic Modes, and Recipes

## Pitch Moment & Static Margin Sign Conventions

- At a fixed reference CG in OpenVSP's aft-positive X convention, positive `CMy` is **nose-up**. Shifting CG changes `CMy` by lift increment × CG shift.
- Never call positive zero-lift moment nose-down, and never call positive `CMy_alpha` statically stable.
- For a local linear fit over converged samples: `CL_alpha = dCL/dalpha`, `CMy_alpha = dCMy/dalpha`, static margin `SM = -CMy_alpha / CL_alpha = (X_np - X_cg) / cref`. Positive `SM` places the neutral point aft of CG. Always state derivative units (`/rad` vs `/deg`).

## Trim Solve

A two-variable trim solve targets required `CL` and zero `CMy` via alpha and one pitch control deflection. Verify:
- Both residuals are within tolerance and the Jacobian is finite/nonsingular.
- The control surface is active, inside physical deflection bounds, and matches native readback.
- If a solver returns a best point without convergence, report the residual and do not label it trimmed.

Native adjoint trim is available via `vsp_analyze` (`vspaero_sweep` with `options.trim={"cl_required": ..., "tolerance": 0.01}`) for 1 active pitch control group & 1 flight case; general multi-variable trim/parameter studies run via `run_python(runtime="vsp")` with `vk.trim(variables, residuals, max_evaluations=..., tolerance=...)` or `vk.study(variables, evaluate, presets=..., max_evaluations=...)` (set `max_solver_launches > 0`).

## Rigid-Body Dynamic Modes

Dynamic mode linearization (`run_python(runtime="engineering")` via `aerolib.buildup(..., include_dynamics=True)` or `aerolib.dynamics(...)`) requires one frozen snapshot providing native mass, CG, full 6-component inertia tensor (`Ixx..Iyz`), aerodynamic reference, and converged 6-DOF derivatives (`vspaero_stability`).
- Never combine mismatched mass and aerodynamic references without explicit transfer.
- Preserve the full eigenvalue set including unstable modes: negative real part = decay, positive real part = growth; report frequency and damping ratio with units.
- Rigid-body modes exclude aeroelasticity, flight-control laws, actuator dynamics, and structural flexibility unless modeled separately.

## Raw `vsp_analyze` Override Recipes

When you need explicit per-modality settings beyond declarative `flow`/`reference`:
```json
{
  "snapshot_ref": "<candidate_ref>",
  "options": {
    "analysis": "vspaero_sweep",
    "conditions": {"alpha_start_deg": -2, "alpha_end_deg": 8, "alpha_points": 6},
    "settings": {"MachStart": 0.1, "BetaStart": 0, "ReCref": 300000, "Sref": 0.75, "bref": 3.0, "cref": 0.25, "RefFlag": 0}
  }
}
```
```json
{
  "snapshot_ref": "<candidate_ref>",
  "options": {
    "analysis": "vspaero_stability",
    "stability_mode": "6dof",
    "conditions": {"alpha_start_deg": 2, "alpha_end_deg": 2, "alpha_points": 1},
    "settings": {"MachStart": 0.1, "BetaStart": 0, "ReCref": 300000, "Xcg": 1.0, "Ycg": 0.0, "Zcg": 0.0}
  }
}
```
