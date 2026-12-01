---
name: vsp-modeling-recipes
description: Native vspkit construction, symmetry, stations, airfoils and controls; routes to six layout recipes.
version: 4.0.0
allowed-tools: []
---

## Native SDK

Complex new layouts use vsp_python(snapshot_ref, code). vsp and vk are pre-imported; each execution starts from the frozen model, returns a candidate and native model_summary. Units belong to the source/task; a numeric length is not automatically metres.

```python
w = vk.add_wing_panels('Main wing', [
    dict(span=1.0, root_chord=.7, tip_chord=.5, sweep_le_deg=5, dihedral_deg=2, airfoil='2412'),
    dict(span=1.0, root_chord=.5, tip_chord=.3, sweep_le_deg=20, dihedral_deg=3, airfoil='0012'),
])
vk.add_control_surface(w['geom_id'], 'Elevator', .2, .8, .25, mode='pitch')
vk.add_fuselage('Body', 3, sections=[
    dict(x=0, shape='point'), dict(x=.6, width=.35, height=.4, shape='ellipse'),
    dict(x=2.4, width=.5, height=.45, shape='rounded_rect'), dict(x=3, shape='point'),
])
print(vk.vspaero_settings())  # Sref/bref/cref/Xcg/... before changing anything
vk.configure_vspaero(sref=2, bref=4, cref=.5, xcg=.15, vinf=30)
```

vk.add_wing uses total span and area, leading-edge sweep and a native driver group. vk.add_wing_panels takes contiguous trapezoids (root-to-tip span, chords and per-panel angles/airfoil) and verifies total span/area. vk.add_fuselage sections accepts 2..64 ordered x stations with point/ellipse/rounded_rect shapes; add_* results use geom_id. vk.vspaero_settings reads VSPAEROSettings directly; do not probe containers or pass VSPAEROSettings to geometry_inspect. A single fin needs sym='none'. SDK writes are read back. model_summary reports largest wing, all wing MACs, native per-main-surface bounds (scope is explicit), symmetry copies, control groups and settings. Render four views to check intersections and arrangement.

Native XForm uses X_Rel_Location/Y_Rel_Location/Z_Rel_Location and Abs_Or_Relitive_flag. SDK positions are relative to the unparented origin. A quarter chord lever arm is not the distance between origins: use actual root/tip positions and MAC. Tail inputs V_H=S_h*l_h/(S*MAC) and V_V=S_v*l_v/(S*b) are sizing assumptions, not stability evidence. TotalArea is planform area, not CompGeom wet area.

For a rigid translation of an existing geometry and all native attached descendants, call
`vk.translate_geometry(geom_id, dx=0, dy=0, dz=0)` once. Its receipt verifies the topology
and reports each descendant's bbox delta plus `followed_parent`; do not enumerate Attach
parameters or every bbox. Rows under `descendant_geometries` are the ones that followed;
IDs under `unfollowed_descendant_ids` retained their native transforms and must not be
moved manually. When the receipt matches the requested transform, save the requested file
immediately.

## Single-panel wings resolve the station for you

vsp_design resolves single-panel fields to station 1. Its readback entry includes section_resolution and resolved_section; inspect effective values when native drivers recompute a field. Root airfoil station 0 remains real.

## Airfoils and controls

set_airfoil supports NACA four/five digit (non-reflex), six_series, biconvex, wedge, CST, `.dat` files and normalized points. Five-digit camber is not reflex. CST/coordinates require a source; do not invent a validated profile. For an analytic four-digit `.dat`, call `vk.write_naca4_dat('/work/name.dat','0012',81)`; it writes and validates a closed Selig contour. Then call `vk.set_airfoil(geom_id, {'file':'/work/name.dat'})`; do not probe low-level XSec airfoil APIs. vk.add_wing_panels assigns each panel's airfoil at its shared stations; use native station APIs for parenting or special sections; inspect exact IDs/groups once with vk.find_parms/find_api. Station 0 is root airfoil; panel 1 controls the first span.

Pitch/flap mirror gains are opposite; roll gains are equal. One `mode='elevon'` control creates a pitch group and a roll group over the same surface with verified gain signs. To make separate mirrored surfaces share one group, pass the first call's returned `group_id` as `cs_group` on subsequent calls; do not probe or delete native groups. set_control_deflections accepts unique group names/IDs for simultaneous commands. Check summed physical deflections for overlapping groups. add_prop(..., rpm=..., ct=..., cp=...) configures a prescribed steady disk; omission creates blades only, and `CT=0` is a valid zero-thrust disk. Read disk settings from model_summary.actuator_disks, never by treating RotorRPM as a geometry parameter.

Load only the relevant short recipe: conventional-aircraft, flying-wing-bwb, canard-twin-boom, supersonic-concept, evtol-propulsion or existing-model-redesign. Example geometry is a starting point, not performance evidence. Use vsp_design for small incremental edits and preserve actual readbacks. Native analysis uses vsp_analyze(snapshot_ref, options, analyses=[...]); `analyses` runs several modalities on one frozen snapshot with shared options. Consume each digest and retrieve large data by artifact_get query, without re-solving.
