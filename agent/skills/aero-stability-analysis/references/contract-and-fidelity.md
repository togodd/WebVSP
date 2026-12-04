# Contract and fidelity gate

Recipe: flight_mechanics(action="physics")
```json
{"action":"physics","method":"contract","parameters":{"capability":"mission"}}
```

The returned schema is the source of truth for nested fields. Use `screening` for bounded conceptual closure and `native` only after the visual/snapshot/native gates pass. Carry `snapshot_sha256`, `Sref`, `bref`, `cref`, CG/moment reference, SI units, residuals, case coverage and `validity` into the evidence item.

Recipe: flight_mechanics(action="physics")
```json
{"action":"physics","method":"contract","parameters":{"capability":"mission","field":"prior_bindings.assembly.assembled_pack_mass_kg"}}
```
