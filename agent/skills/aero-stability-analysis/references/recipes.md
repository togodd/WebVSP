# Executable tool recipes

Use these shapes as starting points. Replace placeholder refs and IDs with values returned by the preceding call. Each JSON block is validated against the current tool contract.

## Executable recipes

Use a frozen candidate ID and keep the solver settings explicit. Mach/Beta/Reynolds belong in `settings`; alpha coverage belongs in `conditions`.

Recipe: vsp_analyze
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "options": {
    "analysis": "vspaero_sweep",
    "conditions": {"alpha_start_deg": -2, "alpha_end_deg": 8, "alpha_points": 6},
    "settings": {"MachStart": 0.1, "BetaStart": 0, "ReCref": 300000, "Sref": 0.75, "bref": 3.0, "cref": 0.25}
  }
}
```

Recipe: vsp_analyze
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "options": {
    "analysis": "vspaero_stability",
    "stability_mode": "6dof",
    "conditions": {"alpha_start_deg": 0, "alpha_end_deg": 4, "alpha_points": 3},
    "settings": {"MachStart": 0.1, "BetaStart": 0, "ReCref": 300000}
  }
}
```

## Bounded trim and parameter studies

Use `vsp_python` on a frozen snapshot. Declare `max_solver_launches` for the callback's total native solves.
`vk.trim(variables, residuals, max_evaluations=..., tolerance=...)` takes native control
Parm IDs mapped to bounds and a callback returning scaled residuals. A residual can include
lift, moments or other verified outputs. Check each analysis case and its native residual
before passing it into the optimizer.

`vk.study(variables, evaluate, presets=..., max_evaluations=...)` scans bounded native parameter
and variable-preset axes. Return finite named metrics. Compare selected cases using separately
frozen models and `vsp_analyze` receipts.
