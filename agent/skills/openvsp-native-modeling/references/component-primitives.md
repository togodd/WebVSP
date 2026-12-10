# Aerospace Component Library & Native Primitives

All builders live in `vspkit_assemblies.py`, `vspkit_geometry.py`, `vspkit_components.py`, and `vspkit_catalog.py` and produce 100% native OpenVSP geometries editable in FLTK/WASM/VSPAERO. Compose any aircraft configuration from independent functional components instead of copying fixed whole-aircraft templates.

## Catalog Discovery and Reuse

Call `fs_read(path="/docs/api/components", pattern=...)` before a build. The result contains compact builtin component cards, matching builtin/UIUC airfoil names, and saved project/global component metadata. Pass `path="/docs/api/components/wing.transport"` (or another exact ID) for full `params`, `mount`, and an example beginning with `vk.insert_component(...)`.

```python
wing = vk.insert_component(
    "wing.transport",
    name="MainWing",
    span=16.0,
    area=28.0,
    taper=0.45,
    sweep_deg=20.0,
)
vk.apply_airfoil_preset(wing["geom_id"], "sc20410", stations="all")

# Saved project/global components are staged read-only when insert_vsp3_component is used.
reused = vk.insert_vsp3_component("project://my_component", name_prefix="Reuse")
```

`insert_component` validates catalog parameter bounds, parent types, and mount anchors before native construction. Its receipt includes `component_id`, `geom_id`, `geom_ids`, `params_applied`, `set_indices`, and native `bbox`. Use those IDs for `vk.set_mass_props`, controls, `geometry_set`, and `finalize_aircraft`; do not infer geometry from the display name. `vk.get_airfoil_preset(name)` returns the complete offline preset (including Kulfan coefficients) when custom station work is needed; `vk.apply_airfoil_preset(...)` is the normal verified write path. Saved `.vsp3` insertion returns `inserted_geom_ids` and `top_level_geom_ids`, which are the authoritative readback for subsequent edits.

## 1. High-Level Aerospace Component Assemblies (`vspkit_assemblies.py`)

```python
# Aerodynamic fuselage presets ('ga_cabin'|'uav_slender'|'evtol_cabin'|'transport'|'supersonic') + auto flat end caps
vk.add_fuselage(name, length, max_width=..., max_height=..., preset='evtol_cabin', x=0, y=0, z=0)

# Empennage / Canard ('conventional'|'t_tail'|'v_tail'|'h_tail'|'canard') with verified overlap & control groups
vk.add_tail_assembly(kind, x, z=0.0, *, h_span=..., h_area=..., v_span=..., v_area=...,
                     taper=0.5, sweep_deg=15.0, v_dihedral_deg=38.0, airfoil='0010', controls=True, mass_kg=None)

# Propulsion unit ('tractor'|'pusher'|'tilt_rotor'): mass anchored on nacelle (never PROP); returns hinge_parm_id
vk.add_prop_unit(name, diameter, x, y=0.0, z=0.0, *, kind='tractor', blades=3, sym='none',
                 nacelle_length=None, nacelle_diameter=None, mass_kg=None, rpm=None, ct=None, cp=None)

# Closed internal packaging bay ('battery'|'fuel'|'payload'|'avionics'|'cabin_crew') in 'Packaging' set
vk.add_packaging_bay(name, length, width, height, x, y=0.0, z=0.0, *, kind='battery',
                     mass_kg=None, cg=None, sym='none', parent='')

# Safe read-only finalization: wires sets, native Wing MAC, stored mass/CG, VSPAERO, SI/Imperial units (zero MassProp side effects)
vk.finalize_aircraft(oml_geoms=None, lifting_geoms=None, packaging_geoms=None, *,
                     ref_wing=None, ref_dims=None, vspaero_mode='vlm',
                     mach=None, vinf=None, rho=None, re_cref=None, cg=None, length_unit=None, use_mode=None)
```

For multi-tilt-rotor eVTOLs, collect `hinge_parm_id` from each `add_prop_unit(..., kind='tilt_rotor', sym='xz')` and register **one** unified `FlightMode` preset:
```python
p1 = vk.add_prop_unit("InboardTilt", 2.4, x=2.6, y=2.2, z=0.62, kind="tilt_rotor", sym="xz", blades=5, mass_kg=180.0)
p2 = vk.add_prop_unit("OutboardTilt", 2.2, x=2.9, y=4.6, z=0.72, kind="tilt_rotor", sym="xz", blades=5, mass_kg=160.0)
fm = vk.add_var_preset("FlightMode", {
    "Cruise": {p1["hinge_parm_id"]: 0.0, p2["hinge_parm_id"]: 0.0},
    "Hover":  {p1["hinge_parm_id"]: 90.0, p2["hinge_parm_id"]: 90.0},
})
smap = {s["name"]: s["id"] for s in fm["settings"]}
vk.apply_var_preset(fm["id"], smap["Cruise"])  # leaves model in Cruise for VSPAERO
```

## 2. Low-Level Native OML & Kinematic Primitives (`vspkit_components.py`)

```python
def add_loft_body(name, length=None, sections=None, kind='FUSELAGE', *, parent='', position=(0, 0, 0), parameters=None, loop=False): ...
def add_multi_wing(name, panels, *, blends=None, controls=None, parent='', **placement): ...
def add_flow_duct(name, diameter=None, *, kind='BODYOFREVOLUTION', chord=1.0, thickness_ratio=0.08, angle_deg=0.0, sections=None, length=None, loop=False, engine=None, slice_count=None, parent='', position=(0, 0, 0)): ...
def add_ducted_rotor(name, duct, diameter, *, mode='blades', blades=3, axial_fraction=None, clearance_bounds=(0.005, 0.1), actuator_disk=None): ...
def add_joint(name, *, axis='y', poses_deg=None, parent='', position=(0, 0, 0), children=None): ...
def add_conformal_bay(name, parent, offset=0.05, u_range=(0.2, 0.8)): ...
def audit_geometry(pairs=None, *, joints=None, sample_poses=None, slices=None, edge_pairs=None): ...
```

A minimal real chain is:

```python
import math
import openvsp as vsp
import vspkit as vk

body = vk.add_loft_body('Civil body', 3., [
    {'x': 0., 'shape': 'point'},
    {'x': .45, 'width': .3, 'height': .3},
    {'x': 2.1, 'width': .27, 'height': .27},
    {'x': 3., 'shape': 'point'}])
wing = vk.add_multi_wing('Civil wing', [
    {'span': 4., 'root_chord': .8, 'tip_chord': .4, 'airfoil': '0012'}],
    parent=body['geom_id'], x=1.)
bay = vk.add_conformal_bay('Civil inset', body['geom_id'], offset=.01)
hinge = vk.add_joint('Tilt', axis='y', poses_deg={'cruise': 0., 'hover': 90.},
                     parent=body['geom_id'], position=(1., 1., 0.))
vk.pose_joint(hinge, 'cruise')
duct = vk.add_flow_duct('Duct', 2., chord=.8, parent=hinge['geom_id'])
rotor = vk.add_ducted_rotor('Rotor', duct, 2*math.sqrt(duct['Amin']/math.pi)-.06,
                           mode='disk', clearance_bounds=(.02, .04))
assert vsp.GetGeomParent(duct['geom_id']) == hinge['geom_id']
assert vsp.GetGeomParent(rotor['geom_id']) == duct['geom_id']
poses = {}
for pose in ('cruise', 'hover'):
    vk.pose_joint(hinge, pose)
    poses[pose] = {name: vk.geometry_readback(geom) for name, geom in
                   [('duct', duct['geom_id']), ('rotor', rotor['geom_id'])]}
assert poses['cruise']['rotor']['bounding_boxes'] != poses['hover']['rotor']['bounding_boxes']
audit = vk.audit_geometry(joints=[hinge], sample_poses=['cruise', 'hover'])
assert audit['sample_poses'] == ['cruise', 'hover']
vk.pose_joint(hinge, 'cruise')
print({'parents': [vsp.GetGeomParent(duct['geom_id']), vsp.GetGeomParent(rotor['geom_id'])],
       'poses': poses, 'radial_tip_clearance': rotor['radial_tip_clearance']})
```

Declare each native parent explicitly as above, and retain `HINGE → BOR → PROP`; never reparent the rotor directly to the hinge. Read `GetGeomParent`, absolute position/direction and BOR throat clearance at both poses. `add_prop` remains the open-rotor primitive.

## Topology Patterns & Verification Checklist

- **Conventional**: main wing + fuselage + H-tail + single centerline V-tail (`rotate_x=90, sym="none"`), real elevator/rudder groups.
- **Flying Wing / BWB**: multi-panel wing with continuous station chords, reflex via CST/coordinates (never symmetric thickness), paired `elevon` groups with verified deflection limits.
- **Canard / Twin Boom**: explicit canard/main-wing lift sharing; independent symmetric booms unless parenting is verified.
- **eVTOL / Ducted**: native `PROP` geometry (`normal=(0,0,1)` for vertical rotors), `HINGE → BOR → PROP` kinematic chain for tilting ducts; prescribed `rpm/ct/cp` recorded as assumptions.
- **Post-build readback check**: verify geometry count/types, parent hierarchy, planar/rotational symmetry, span/area/chord/length/location, airfoil stations, and control group gains (note `run_python(runtime="vsp")` automatically returns `model_receipt` + `anomalies`).
