---
name: openvsp-native-modeling
description: Builds or edits native geometry, airfoils, control groups, mass and solver settings. Load before a new multi-part build or specialized geometry edits. Skip for read-only evidence or sizing.
version: 6.5.0
allowed-tools: []
---

# Native OpenVSP modeling

Use preimported vk. Build once on the blank base with the calls below. Enter lengths and masses in the declared units (no global setter), then save via workspace.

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
vk.add_control_surface(tail, "Elevator", mode="pitch")
vk.set_mass_props(wing, mass_kg=wing_mass)
vsp.SetSetName(3, "Lifting surfaces")
vsp.SetSetFlag(wing, 3, True)
vsp.SetSetFlag(tail, 3, True)
```

Use a string geom_id for controls, mass and sets. Omit cs_group for new groups. Use rotate_x=90 and sym="none" for a fin. For a specified projected span, keep dihedral_deg=0. Set all stored masses with vk.set_mass_props; CG uses local axes and mass_kg includes all copies. For kg use comp_mass with mass_mode="stored" and stored_mass_unit="kg".

Use vsp_inspect for readback. Never call inspect.getsource(vk.*) or dump full vk.help()—all core signatures are above.

For thin-only VLM use GeomSet=-1, ThinGeomSet=3 with just the lifting parts in set 3. Pass RefFlag=0, Sref, bref, cref, MachStart, ReCref, Vinf, Rho and WakeNumIter as needed. Set alpha range in vsp_analyze.

Station 0 is the root airfoil. rescale_wing couples projected_span and area. For leading edge use Sweep_Location=0; Sec_Sweep_Location must differ. Preserve protected parts, hierarchy, controls and sets. Readback must match dimensions and airfoils.

References: parameters.md, geometry-patterns.md, recipes.md.
