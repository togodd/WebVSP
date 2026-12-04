# Tool recipes

Pass the returned `base_ref` as `snapshot_ref` to `vsp_python` when building a new concept with vspkit.

```json
{"action":"blank","name":"concept"}
```

Read the mission input contract before calculating mass and energy closure with `flight_mechanics`.

```json
{"action":"physics","method":"contract","parameters":{"capability":"mission"}}
```

See [the mission example](p45b-mission.md) for prior bindings and [constraint relationships](constraints.md) for preliminary sizing.
