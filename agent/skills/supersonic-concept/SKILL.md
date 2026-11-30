---
name: supersonic-concept
description: Thin swept wings, area distribution and supersonic screening.
version: 1.0.0
allowed-tools: []
---

Declare units and Mach regime. Run native wave_drag for area distribution and native sweep only in its supported regime. WaveDrag is linearized supersonic screening, not a transonic drag-rise model. Combine drag components only with matching Sref/Mach and no double counting. Report assumptions, interference limitations and actual exported geometry.

```python
import math
b, S, taper = 3.0, 3.0, .01
cr = 2*S/(b*(1+taper)); ct = cr*taper
sweep = math.degrees(math.atan((cr-ct)/(b/2)))
w = vk.add_wing('Delta', b, S, taper=taper, sweep_le_deg=sweep,
                airfoil={'type':'biconvex','tc':.04}, x=4)
vk.add_fuselage('Body', 8, .6, .6)
print(vk.model_summary())
```

Use this one-call recipe before probing APIs. For comp_mass, repeat every nonblank geometry ID in `options.mass.densities_kg_m3`. Use render_views for visual validation and surface_intersection for ordinary geometry checks; `geometry_check` requires preconfigured interference cases.

