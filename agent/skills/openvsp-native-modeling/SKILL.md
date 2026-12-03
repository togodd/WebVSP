---
name: openvsp-native-modeling
description: Builds or edits native geometry, airfoils, control groups, mass and solver settings. Load before a new multi-part build or specialized geometry edits. Skip for read-only evidence or sizing.
version: 6.6.1
allowed-tools: []
---

# Native OpenVSP modeling

Use vk on the blank base in user units. No unit setter. Save via workspace(save_candidate).

Signatures

```python
vk.add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0, twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, aspect=None)
vk.add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0, nose_type="point", tail_type="point", sections=None, sym="none")
vk.add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25, mode="pitch", group_name=None, cs_group=None)
vk.add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0, normal=(1,0,0), rpm=None, ct=None, cp=None)
vk.set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None, shell=False, inertia=None)
vk.set_airfoil(geom_id, spec, stations=None)
vk.configure_vspaero(mode=None, **values)
```

Example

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

Bind mirrored elevons in one call:
`print(vk.add_control_surface(wing, "Elevon", mode="elevon")["groups"])`.
Pitch first. Omit cs_group. Fins: rotate_x=90, sym="none". Vertical props: normal=(0,0,1); BEM: omit rpm/ct/cp. Verify disk spacing and vertical rotor-to-wing clearance. Mass includes all copies; CG is local.

Use receipt IDs with GetGeomName/GetGeomTypeName; no GetGeom. Read frozen gains via vsp_inspect(candidate, include=["summary"]). Omit clear, file writes, raw probes and vk.help().

Thin-only VLM (set 3: lifting surfaces):
`vk.configure_vspaero(mode="vlm", ThinGeomSet=3, Sref=Sref, bref=bref, cref=cref, Xcg=Xcg, MachStart=mach, ReCref=re, Vinf=speed, Rho=rho, RefFlag=0)`. Set alpha via vsp_analyze conditions; omit AlphaStart from configure_vspaero.

Thin double-convex: airfoil={"type":"biconvex","tc":0.06}. Exact projected span: dihedral_deg=0 unless specified. Station 0=root. Preserve hierarchy, controls and sets. Readback must match dimensions and profiles.

References: parameters.md, geometry-patterns.md, recipes.md.
