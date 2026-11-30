---
name: flying-wing-bwb
description: Flying wing/BWB sections, washout and elevon mixing.
version: 1.0.0
allowed-tools: []
---

This is a two-panel starting point, not a validated BWB. Add native stations for a blended centrebody. Reflex requires sourced coordinate/CST data; NACA0012 is not reflex. Check native symmetry and both gains, then CG, stability and real pitch trim. Do not infer yaw stability from sweep. One `mode='elevon'` call creates a symmetric pitch group and an antisymmetric roll group over the same surface; check summed physical deflection limits.

```python
w = vk.add_wing_panels('Flying wing', [
    dict(span=1.0, root_chord=1.4, tip_chord=1.0, sweep_le_deg=25, twist_deg=-1, airfoil='0012'),
    dict(span=1.0, root_chord=1.0, tip_chord=.5, sweep_le_deg=32, twist_deg=-3, airfoil='0012'),
], sym='xz')
vk.add_control_surface(w['geom_id'], 'Elevon', .35, .85, .25, mode='elevon')
```
