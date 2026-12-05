# Tool recipes

Pass the returned `base_ref` as `snapshot_ref` to `vsp_python` when building a new concept with vspkit.

```json
{"action":"blank","name":"concept"}
```

Use a reusable Python script for mass and energy closure, and cite the prior data cards that supply model inputs.

```json
{"action":"physics","method":"contract","parameters":{"capability":"mission"}}
```

See [mission closure](mission-closure.md) and [constraint relationships](constraints.md) for preliminary sizing.
