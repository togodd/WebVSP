# Tool recipes

Pass the returned `base_ref` as `snapshot_ref` to `vsp_python` when building a new concept with `vspkit`.

Recipe: `workspace(action="freeze_blank")`
```json
{"action": "freeze_blank", "name": "concept"}
```

Use `design_ledger` for constraint screening, IPOPT Pareto tradeoff, cross-configuration performance, and Breguet/energy mission closure, and cite prior data cards via `knowledge(action="kb_search", collection="engineering_priors")`.

Recipe: `design_ledger(action="screen")` / `design_ledger(action="performance")`
```json
{"action": "performance", "version": 1, "performance": {"aircraft_class": "ga", "propulsion_type": "fuel", "engine_type": "piston", "cruise_altitude_m": 3000, "cruise_mach": 0.25}}
```

See [mission closure](mission-closure.md), [constraint relationships](constraints.md), and [multi-physics quick reference](multiphysics-quickref.md).
