---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 6.4.0
allowed-tools: []
---

# Aircraft concept design

Use for a new concept, conflicting requirements, or a mission/energy trade. First confirm payload, mass, speed, range/endurance, altitude and operating segments; label every value as `user_input`, `verified_prior`, `contract_default` or `explicit_assumption`.

For sourced engineering facts, call `knowledge(action="kb_search", collection="engineering_priors")`. Use `flight_mechanics(action="physics", method="contract", parameters={"capability":"mission"})` to read the current mission contract, then use `method="mission"` with explicit inputs and any verified `prior_bindings`. For a cell-to-pack conversion, supply cell count and measured assembled mass.

For new geometry, use `vsp_base(action="blank")` and pass its `base_ref` as `snapshot_ref` to `vsp_python` with vspkit. For ordinary file reads, use `workspace(action="read", path="/work/<name>")` or `workspace(action="list", path="/work", recursive=true)`. For prior review, call `knowledge(action="kb_search", ...)` directly.

Ask only decisions that change the current deliverable. Never reuse values from a reference recipe as if the user supplied them; ask for missing payload, duration or load inputs before a mission calculation. Do not infer stability, performance, propulsion correction or electromagnetic signature from a configuration label or outline. Preserve partial evidence, source hashes, validity, missing evidence and superseded/conflicting-source reasons.

References: constraints.md, mission-closure.md, recipes.md, p45b-adoption.md, p45b-mission.md, p45b-boundaries.md, free-combination.md, conventional.md, flying-wing-bwb.md, canard-twin-boom.md, supersonic.md, evtol-rotorcraft.md, existing-redesign.md.
