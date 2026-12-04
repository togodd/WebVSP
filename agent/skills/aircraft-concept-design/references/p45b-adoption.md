# P45B: lookup, adopt, and stop honestly

The P45B card is a cell-level nominal-energy fact, not a pack claim. The attachment's ten cells and measured 1.00 kg are user inputs; continuous/thermal capability still needs separate evidence. Replace source locks only with the complete record actually returned by search, never with guessed hashes.

**Example values are not user inputs.** Do not copy payload, duration, load or mass from a recipe into a task that did not state them. If the user supplies only an attachment, first ask for the missing mission values (payload, duration, load profile and measurement source), then run the mission with the confirmed values. A screening result built on invented values is not an adoption closure.

Recipe: knowledge(action="pack_catalog")
```json
{"action":"pack_catalog"}
```

Recipe: knowledge(action="pack_load")
```json
{"action":"pack_load","name":"hybrid_energy_closure"}
```

Recipe: knowledge(action="kb_search")
```json
{"action":"kb_search","collection":"engineering_priors","query":"prior.molicel.p45b.cell-energy","limit":1}
```

For the exact mission input shape and expected receipt, load `p45b-mission.md`. For a no-hit or open-prop/ducted-domain boundary, load `p45b-boundaries.md`. A free combination locks only Traits without loading a Blueprint; existing-model edits, scalar conversions and file listings keep their direct short paths with zero extra Pack, KB or solver work.
