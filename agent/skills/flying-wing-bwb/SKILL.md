---
name: flying-wing-bwb
description: Flying wing/BWB sections, washout and elevon mixing.
version: 1.0.0
allowed-tools: []
---

This is a starting trapezoidal wing, not a validated BWB. Add native wing stations for a blended centrebody. Reflex requires sourced coordinate/CST data; NACA23012 is not reflex. Check native symmetry and both gains, then CG, stability and real pitch trim. Do not infer yaw stability from sweep. Overlapping elevon groups model combined commands; check physical summed deflection limits.

```python
w = vk.add_wing('Flying wing', 4, 2.4, taper=.3, sweep_le_deg=28, twist_tip_deg=-3, airfoil='0012')
vk.add_control_surface(w['geom_id'], 'Pitch', .35, .85, .25, mode='elevon')
vk.add_control_surface(w['geom_id'], 'Roll', .35, .85, .25, mode='roll')
```

