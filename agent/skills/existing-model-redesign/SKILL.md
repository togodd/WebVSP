---
name: existing-model-redesign
description: Diagnose and modify existing .vsp3 with fair native comparisons.
version: 1.0.0
allowed-tools: []
---

Freeze live/uploaded models with vsp_base; preserve declared units. Browser selection IDs are hints: verify them against frozen geometry/version. Use vsp_design for a small change, vsp_python for coordinated topology. Read exact station/group before writing. Compare at identical reference dimensions, CG and flight conditions. Save a new .vsp3; applying or overwriting follows approval. CG remains an assumption until supported by a mass ledger.

```python
settings = vk.vspaero_settings()  # native readback, not a geometry parameter
print(settings['Sref'], settings['bref'], settings['cref'], settings['Xcg'])
wings = [g for g in vsp.FindGeoms() if vsp.GetGeomTypeName(g).lower() == 'wing']
if not wings:
    raise ValueError('This source has no wing; inspect native geometry first')
print(vk.find_parms(wings[0], 'Sweep'))
```

Use one `vk.translate_geometry(geom_id, dx, dy, dz)` call for a topology-preserving move.
Its followed rows and `unfollowed_descendant_ids` are sufficient evidence; do not probe
`GetParm` or bboxes per child. Save the requested candidate before unrelated inspection.

