---
name: openvsp-native-modeling
description: Builds or edits native geometry, airfoils, control groups, mass and solver settings. Load before a new multi-part build or specialized geometry edits. Skip for read-only evidence or sizing.
version: 6.6.0
allowed-tools: []
---

# Native OpenVSP modeling

Run only the required vk build calls on the blank base. Enter dimensions in the user's units. No unit setter. Deliver via workspace(save_candidate).

Core signatures

```python
vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, aspect=None)
vk.add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0, nose_type="point", tail_type="point", sections=None, sym="none")
vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch", group_name=None, cs_group=None)
vk.add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0, normal=(1,0,0), rpm=None, ct=None, cp=None)
vk.set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None, shell=False, inertia=None)
vk.set_airfoil(geom_id, spec, stations=None)
vk.configure_vspaero(mode=None, **values)
```

Build pattern

```python
import openvsp as vsp
wing = vk.add_wing("Wing", span=span, area=area)["geom_id"]
tail = vk.add_wing("Tail", span=tail_span, area=tail_area, x=tail_x)["geom_id"]
body = vk.add_fuselage("Body", length=length, max_width=width, max_height=height)["geom_id"]
vk.add_control_surface(tail, "Elevator", mode="pitch")
vk.set_mass_props(wing, mass_kg=wing_mass)
vsp.SetSetName(3, "Lifting surfaces")
vsp.SetSetFlag(wing, 3, True)
vsp.SetSetFlag(tail, 3, True)
```

On a mirrored wing, bind both elevons with one call:
`print(vk.add_control_surface(wing, "Elevon", mode="elevon")["groups"])`.
Pitch is first. Omit cs_group. Fins use rotate_x=90, sym="none". Vertical props use normal=(0,0,1); omit rpm/ct/cp for BEM. Clear adjacent disks and wings. Stored mass includes all copies; CG is local.

Use receipt IDs. Read frozen gain values with vsp_inspect(candidate, include=["summary"]). Omit clear, file writes, raw probes and vk.help() dumps.

Thin-only VLM (set 3 has lifting parts only):
`vk.configure_vspaero(mode="vlm", ThinGeomSet=3, Sref=Sref, bref=bref, cref=cref, Xcg=Xcg, MachStart=mach, ReCref=re, Vinf=speed, Rho=rho, RefFlag=0)`. Set alpha only in vsp_analyze conditions.

Thin double-convex: airfoil={"type":"biconvex","tc":0.06}. For exact projected span use dihedral_deg=0 unless specified. Station 0 is root. Preserve hierarchy, controls and sets. Readback must match dimensions and profiles.

References: parameters.md, geometry-patterns.md, recipes.md.
