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

Recipe: vsp_trim
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "control_group_index": 0,
  "required_cl": 0.35,
  "alpha_bounds_deg": [-5, 10],
  "deflection_bounds_deg": [-15, 15],
  "initial_alpha_deg": 2,
  "initial_deflection_deg": 0,
  "tolerance": 0.001,
  "max_evaluations": 10,
  "wake_iterations": 24,
  "max_log10_residual": -2
}
```

For exploratory trim, use the user's explicit residual screen. Keep the standard
threshold for any verified convergence claim. A mixed elevon's pitch group is
the first group returned by `vk.add_control_surface(..., mode="elevon")`.

Recipe: vsp_study
```json
{
  "snapshot_ref": "base_0123456789abcdef0123456789abcdef",
  "method": "grid",
  "objective": "maximize",
  "metric": "ld",
  "variables": [{"parameter_ref": "NATIVEPARMID", "lower": -3, "upper": 1, "points": 5}],
  "alpha_deg": 3,
  "geom_set": -1,
  "thin_geom_set": 3,
  "wake_iterations": 24,
  "max_evaluations": 5
}
```

Inspect the live model and use an active section parameter ID. Reuse its named
lifting set. Save the frozen base with workspace(save_candidate) before editing,
and use the same base ID for the study.

Recipe: vsp_analyze
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "options": {"analysis": "wave_drag", "inputs": {"Mach": {"type": "double", "values": [1.6]}}}
}
```

Recipe: vsp_analyze
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "options": {"analysis": "planar_slice"},
  "analyses": ["planar_slice", "projection"]
}
```

Recipe: vsp_analyze
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "options": {"analysis": "export_cad", "export_format": "svg"}
}
```

Recipe: vsp_analyze
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "options": {"analysis": "blade_element", "inputs": {"PropID": {"type": "string", "values": ["PROPID"]}}}
}
```
