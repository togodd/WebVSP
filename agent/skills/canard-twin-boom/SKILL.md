---
name: canard-twin-boom
description: Canard or twin-boom placement with native independent surfaces.
version: 1.0.0
allowed-tools: []
---

The example combines two layout options; omit components not requested. Verify lever arms from native bounds and quarter-chord positions. Canard stall sequencing needs viscous evidence beyond VSPAERO. Booms are independent bodies here; native parenting must be explicit if required. To share a yaw group across mirrored rudders, keep the first returned `group_id` and pass it as `cs_group` to the second surface; do not scan container APIs or create/delete duplicate groups. Analyse interference and trim, not just tail-volume estimates.

```python
w = vk.add_wing('Main', 4, 2, x=1)
c = vk.add_wing('Canard', 1.5, .35, x=0)
vk.add_control_surface(c['geom_id'], 'Pitch', .1, .9, .3)
for y in [-.7, .7]:
    vk.add_boom('Boom', 2.4, .08, x=1, y=y)
    vk.add_wing('Fin', .6, .15, x=3, y=y, sym='none', rotate_x=90)
```

