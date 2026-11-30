---
name: evtol-propulsion
description: Compound-wing/eVTOL propellers, explicit disks and mission closure.
version: 1.0.0
allowed-tools: []
---

RPM/CT/CP are illustrative, not a predicted propeller map. Use BladeElement with real blade data or a sourced map; actuator disks prescribe loading. `CT=0, CP=0` is a valid zero-thrust on/off case. Validate prop-on/off solutions before claiming slipstream coupling. Mission closure needs sourced MTOW, energy, efficiencies, reserves and OEI; hover estimates do not prove transition or control.

For the native BladeElement export, pass `inputs.PropID={type:"string",values:[prop_geom_id]}`. Export and `/work` filename are normalized by `vsp_analyze`. Use `constraint_analysis` for hover/OEI screens and `vsp_mission` for explicit multi-segment mass closure; `calculate` is only a quick cross-check.

`vsp_mission.propulsion` is an object map such as `{"lift": {...}, "cruise": {...}}`, not JSON text. `rated_power_w` and `available_shaft_power_w` are total installed shaft power for the referenced propulsion group; `disk_area_m2` is total active disk area for all rotors. Wing segments need `speed_mps`, `wing_area_m2` and explicit polar terms. Include `aircraft_class`, `empty_mass_source` and MTOW bounds.

```python
vk.add_wing('Cruise wing', 4, 2)
for x,y in [(0,-1),(0,1),(2,-1),(2,1)]:
    vk.add_prop('Lift rotor', .8, x=x, y=y, normal=(0,0,1), rpm=3500, ct=.08, cp=.04)
```

