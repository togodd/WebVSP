---
name: supersonic-concept
description: Thin swept wings, area distribution and supersonic screening.
version: 1.0.0
allowed-tools: []
---

Declare units and Mach regime. Run native wave_drag for area distribution and native sweep only in its supported regime. WaveDrag is linearized supersonic screening, not a transonic drag-rise model. Combine drag components only with matching Sref/Mach and no double counting. Report assumptions, interference limitations and actual exported geometry.

```python
w = vk.add_wing('Thin wing', 6, 12, taper=.08, sweep_le_deg=65, airfoil={'type':'biconvex','tc':.04})
vk.add_fuselage('Body', 10, .9, 1)
vk.add_control_surface(w['geom_id'], 'Elevon', .4, .85, .2, mode='elevon')
```

