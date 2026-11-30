---
name: conventional-aircraft
description: Conventional layout and real elevator trim.
version: 1.0.0
allowed-tools: []
---

Example dimensions are metres only when the task declares metres. Size area/MTOW from constraints first. Read model_summary and render once; run stability, then vsp_trim_solve with the actual Elevator group. Verify CL/Cm residuals and deflection bounds. Static margin proves neither trim nor dynamic stability.

```python
w = vk.add_wing('Wing', 4, 2, taper=.5)
vk.add_fuselage('Body', 3, .25, .3)
h = vk.add_wing('Tail', 1.5, .4, x=2.2)
vk.add_wing('Fin', .65, .2, sym='none', rotate_x=90, x=2.2)
vk.add_control_surface(h['geom_id'], 'Elevator', .15, .9, .3)
vk.configure_vspaero(sref=2, bref=4, cref=.5, xcg=.15, vinf=30)
```

