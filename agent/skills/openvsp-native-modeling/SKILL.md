---
name: openvsp-native-modeling
description: Construct and modify native OpenVSP geometry, wing drivers, airfoils, sets, control groups, mass and solver settings. Use for exact candidate modeling or existing aircraft redesign.
version: 6.2.0
allowed-tools: []
---

# Native OpenVSP modeling

Use vsp_inspect for batched native reads and vsp_design for focused edits. Before a new multi-component build read vk.help() for chosen constructors, controls and mass helpers, then use one coordinated vsp_python call. vk.add_* returns a dict: pass result['geom_id'] onwards. Tails are native WING geometries. Only .vsp3 state survives isolated calls; create and consume temporary files together.

Discover IDs/groups with GetGeomParmIDs or vk.find_parms. Station 0 is the root airfoil/source; panel i spans stations i-1 to i. Planform fields use XSec plus station, curves XSecCurve. Read active flags/drivers first. set_driver_group selects three independent native drivers. rescale_wing preserves TotalProjectedSpan/TotalArea by updating native TotalChord after span. Save/reopen to verify coupled dimensions.

Use typed native airfoil profiles or vk.set_airfoil. ReadFileAirfoil parses Selig/Lednicer files; do not replace native parsers or NACA generators. Use sourced coordinates/CST for otherwise unsupported reflex profiles. Modified five digit changes thickness, not reflex.

Preserve hierarchy, symmetry, transforms, twist/dihedral, protected parts and named sets. GetGeomSet accepts name/index. Native dimensions are primary; mesh bounds have tessellation error. Use real subsurfaces/control groups. An XZ mirrored wing uses pitch gains [+1,-1], roll [+1,+1]; verify physical mixing. Prescribed actuator-disk RPM/CT/CP do not predict a propeller map. FEA/interference analyses require configured structures/check cases.

Declare model length/mass units. vk.set_mass_props CG is geometry-local, including rotation. A requested inertia needs all six named components; omit unrequested inertia. comp_mass stored mode requires stored mass units; effective_solid requires density per geometry. Readback must match intended values; inspect native clamping/driver recomputation once instead of blind retries.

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
    {"kind": "set_parameter", "target": {"ref": "wing"}, "parameter": {"name": "Span", "group": "WingGeom"}, "value": 3.0},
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

References: parameters.md, geometry-patterns.md.
