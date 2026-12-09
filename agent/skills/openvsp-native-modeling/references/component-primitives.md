# Generic native component primitives

These signatures are copied from `web/frontend/src/python/python/vspkit_components.py`; dimensions use native model units. They are data-driven by component type, role, orientation and explicit `parent`, never by aircraft name.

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

Declare each native parent explicitly as above, and retain `HINGE → BOR → PROP`; never reparent the rotor directly to the hinge. Read `GetGeomParent`, absolute position/direction and BOR throat clearance at both poses. `add_prop` remains the open-rotor primitive. If CSP refuses Python, submit localized parameter changes through `vsp_edit` and report that native pose evidence was not collected.

## Topology Patterns & Verification Checklist

- **Conventional**: main wing + fuselage + H-tail + single centerline V-tail (`rotate_x=90, sym="none"`), real elevator/rudder groups.
- **Flying Wing / BWB**: multi-panel wing with continuous station chords, reflex via CST/coordinates (never symmetric thickness), paired `elevon` groups with verified deflection limits.
- **Canard / Twin Boom**: explicit canard/main-wing lift sharing; independent symmetric booms unless parenting is verified.
- **eVTOL / Ducted**: native `PROP` geometry (`normal=(0,0,1)` for vertical rotors), `HINGE → BOR → PROP` kinematic chain for tilting ducts; prescribed `rpm/ct/cp` recorded as assumptions.
- **Post-build readback check**: verify geometry count/types, parent hierarchy, planar/rotational symmetry, span/area/chord/length/location, airfoil stations, and control group gains (note `vsp_python` automatically returns `model_receipt` + `anomalies`).
