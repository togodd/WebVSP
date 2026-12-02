# Executable tool recipes

## vspkit quick reference

`vk` is preimported in `vsp_python`. These are the signatures needed for a normal build; use `vk.help("add_wing")` for one helper instead of printing the entire catalogue.

- `vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0) -> {"geom_id": ...}`
- `vk.add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0, ...) -> {"geom_id": ...}`
- `vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch"|"roll"|"yaw"|"elevon") -> {"subsurface_id", "group_id", "gains", ...}`
- `vk.add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0, normal=(1,0,0), rpm=None, ct=None, cp=None) -> {"geom_id": ...}`
- `vk.set_mass_props(geom_id, mass_kg, cg=(x,y,z), ...)`
- `vk.configure_vspaero(mode="vlm", ThinGeomSet=3, Sref=..., bref=..., cref=..., RefFlag=0, MachStart=..., ReCref=..., Vinf=..., Rho=..., Xcg=..., WakeNumIter=...)`
- `vk.set_airfoil(geom_id, profile_or_naca, stations=None)`
- `vk.find_parms(geom_id, keyword="") -> [{"id","name","group","display_group","active","value"}]`

Named sets: `vsp.SetSetName(3, "Lifting surfaces")` then `vsp.SetSetFlag(w["geom_id"], 3, True)` for each lifting part. Stations are zero-based; station 0 is the root/source airfoil. `add_*` returns a dict; pass `result["geom_id"]` onward.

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
