# Executable tool recipes

Use these shapes as starting points. Replace placeholder refs and IDs with values returned by the preceding call. Each JSON block is validated against the current tool contract.

## Executable recipes

Replace the candidate/geometry IDs with values returned by the preceding call. A blank base returns `base_…`; pass that exact token to `create`.

Recipe: vsp_base(action="blank")
```json
{"action": "blank", "name": "concept"}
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

Recipe: vsp_design(action="create")
```json
{
  "action": "create",
  "base_ref": "base_0123456789abcdef0123456789abcdef",
  "label": "v1",
  "operations": [
    {"kind": "add_geometry", "ref": "wing", "type": "WING", "name": "Main wing"},
    {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": "TotalSpan", "group": "WingGeom"}, "value": 3.0},
    {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": "TotalArea", "group": "WingGeom"}, "value": 0.75}
  ]
}
```

Recipe: workspace(action="save_candidate")
```json
{
  "action": "save_candidate",
  "candidate_ref": "candidate_0123456789abcdef0123456789abcdef",
  "path": "/work/concept.vsp3"
}
```
