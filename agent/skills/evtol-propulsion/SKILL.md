---
name: evtol-propulsion
description: Compound-wing/eVTOL propellers, explicit disks and mission closure.
version: 1.0.0
allowed-tools: []
---

RPM/CT/CP are illustrative inputs, not a predicted propeller map. Use BladeElement with actual blade data or a sourced map; steady actuator disks prescribe loading. `CT=0, CP=0` is a valid zero-thrust disk for native on/off comparison, not a promise that the airframe is trimmed. Validate prop-on/off native solutions before claiming slipstream coupling. Mission closure needs MTOW, energy storage, efficiencies, reserves and OEI with sources. Hover estimates do not prove transition or controllability.

For the native BladeElement export, pass `inputs.PropID={type:"string",values:[prop_geom_id]}`. Export and `/work` filename are normalized by `vsp_analyze`. Use `constraint_analysis` for hover/OEI screens and `vsp_mission` for explicit multi-segment mass closure; `calculate` is only a quick cross-check.

`vsp_mission.propulsion` is an object map such as `{"lift": {...}, "cruise": {...}}`, not a JSON string. Every electric motor needs `rated_power_w`; every wing segment needs `speed_mps`, `wing_area_m2` and explicit polar terms. Include `aircraft_class`, `empty_mass_source` and the MTOW bounds.

```python
vk.add_wing('Cruise wing', 4, 2)
for x,y in [(0,-1),(0,1),(2,-1),(2,1)]:
    vk.add_prop('Lift rotor', .8, x=x, y=y, normal=(0,0,1), rpm=3500, ct=.08, cp=.04)
```

