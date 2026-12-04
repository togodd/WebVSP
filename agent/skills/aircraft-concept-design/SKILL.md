---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 6.3.1
allowed-tools: []
---

# Aircraft concept design

Use for a new concept, conflicting requirements, or a mission/energy trade. First confirm payload, mass, speed, range/endurance, altitude and operating segments; label every value as `user_input`, `verified_prior`, `contract_default` or `explicit_assumption`.

Standard flow: call `knowledge(action="pack_catalog")`, then lock the needed Trait or an optional Blueprint with `knowledge(action="pack_load")`; query verified engineering facts with `knowledge(action="kb_search", collection="engineering_priors")`; run `flight_mechanics(action="physics", method="mission", ...)` with a validated `prior_bindings` record. A cell fact is not a pack fact: keep cell count and measured assembled kg in the binding.

Legacy `flight_mechanics(action="priors")`, `constraints` and `mission` calls remain supported. Use the contract before a new physics method, and keep `screening` separate from native evidence. A free combination may use Traits without reading a Blueprint. Existing-model edits, scalar conversions and file listings keep their short paths and must not load Packs or start solvers. For ordinary file reads, use `workspace(action="read", path="/work/<name>")` or `workspace(action="list", path="/work", recursive=true)`; do not probe missing files repeatedly, add `artifact_ref` to a read, pass `limit` to `vsp_inspect(action="assets")`, or use `/` as a workspace path. For prior review, call `knowledge(action="kb_search", ...)` directly; never emit malformed nested XML/JSON or mix public `knowledge` calls with internal tool names.

Ask only decisions that change the current deliverable. Never reuse values from a reference recipe as if the user supplied them; ask for missing payload, duration or load inputs before a mission calculation. Do not infer stability, performance, propulsion correction or electromagnetic signature from a configuration label or outline. Preserve partial evidence, source hashes, validity, missing evidence and superseded/conflicting-source reasons.

References: constraints.md, mission-closure.md, recipes.md, p45b-adoption.md, p45b-mission.md, p45b-boundaries.md, free-combination.md, conventional.md, flying-wing-bwb.md, canard-twin-boom.md, supersonic.md, evtol-rotorcraft.md, existing-redesign.md.
