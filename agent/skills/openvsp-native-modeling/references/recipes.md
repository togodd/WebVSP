# Executable tool recipes

## Executable recipes

Replace the candidate/geometry IDs with values returned by the preceding call. A blank base returns `base_…`; pass that exact token as `snapshot_ref` to `vsp_python` (or `candidate_ref` to `vsp_edit`).

Recipe: workspace(action="freeze_blank")
```json
{"action": "freeze_blank", "name": "concept"}
```

Recipe: vsp_python
```json
{
  "snapshot_ref": "candidate_0123456789abcdef0123456789abcdef",
  "code": "import vspkit as vk\nwing = vk.add_wing('Main wing', span=3.0, area=0.75, taper=0.6, sweep_le_deg=2.0, dihedral_deg=3.0, twist_tip_deg=-1.5, airfoil='2412', sym='xz')\nprint(wing['geom_id'])",
  "max_solver_launches": 0
}
```

Recipe: vsp_inspect(action="candidate")
```json
{
  "action": "candidate",
  "candidate_ref": "candidate_0123456789abcdef0123456789abcdef",
  "geometry_ids": ["wing"]
}
```

Use `vsp_edit(candidate_ref=..., operations=[...])` for local numeric and relationship edits.
Discover accepted operation members using `vsp_inspect(action="contract", tool_name="vsp_edit")`.
Use `vsp_python` with vspkit for new geometry, profiles and topology changes.
