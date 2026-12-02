---
name: openvsp-native-modeling
description: Builds or edits native geometry, airfoils, control groups, mass and solver settings. Load before a new multi-part build or specialized geometry edits. Skip for read-only evidence or sizing.
version: 6.5.0
allowed-tools: []
---

# Native OpenVSP modeling

In one vsp_python build, use preimported vk and import openvsp as vsp. Each add_* returns a dict; use its geom_id. Tails are WING geometries. Only .vsp3 state survives the call.

```python
vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, aspect=None)
vk.add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0, nose_type="point", tail_type="point", sections=None, sym="none")
vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch", group_name=None, cs_group=None)
vk.add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0, normal=(1,0,0), rpm=None, ct=None, cp=None)
vk.set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None, shell=False, inertia=None)
vk.set_airfoil(geom_id, spec, stations=None)
vk.configure_vspaero(mode=None, **values)
vsp.SetSetName(3, "Lifting surfaces")
vsp.SetSetFlag(geom_id, 3, True)
```

Never call inspect.getsource(vk.*) or dump full vk.help()—all core signatures are above.

Use rotate_x=90 and sym="none" for a vertical tail. Controls accept pitch/roll/yaw/elevon. Mirrored pitch gains are [+1,-1], roll [+1,+1]. Match CG to geometry-local axes; mass_kg includes all copies. Declare native length/mass units. Analyze stored mass with mass_mode="stored" and stored_mass_unit="kg" for kg models.

For thin-only VLM set mode="vlm", GeomSet=-1, ThinGeomSet=3 with only the lifting parts in set 3. Pass Sref, bref, cref, RefFlag=0, MachStart, ReCref, Vinf, Rho and WakeNumIter as needed. Set alpha range in vsp_analyze. A shorthand airfoil spec is "2412"; sourced coordinates use native profiles.

For edits, read semantic_summary. Station 0 is the root airfoil; panel i spans i−1 to i. rescale_wing sets projected_span and area together. Set panel Sweep_Location=0 for leading-edge Sweep; Sec_Sweep_Location must differ. Preserve hierarchy, protected parts, control groups and named sets. Reopen the candidate before delivery. Readback must match the requested dimensions and airfoils.

References: parameters.md, geometry-patterns.md, recipes.md.
