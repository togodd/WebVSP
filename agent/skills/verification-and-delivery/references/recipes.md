# Delivery evidence recipe

Use the existing `vsp_inspect(action="artifact", artifact_ref=..., query=...)` route to read `engineering_physics_json` and `native_analysis_json`. A `.vsp3` deliverable is written only by `workspace(action="save_candidate", candidate_ref=..., path=...)`; report the durable receipt and hash. Preserve older artifacts when a measured input is superseded and link the new calculation to the old artifact rather than overwriting it.

Recipe: vsp_inspect(action="artifact")
```json
{"action":"artifact","artifact_ref":"physics_artifact_from_previous_call","query":"input_ledger"}
```

Recipe: workspace(action="save_candidate")
```json
{"action":"save_candidate","candidate_ref":"candidate_0123456789abcdef0123456789abcdef","path":"/work/civil-concept.vsp3"}
```

Keep each numeric leaf's exact source classification: verified_prior, derived_from_verified_prior, user_input, contract_default, explicit_assumption, or native_evidence. Record method conditions, snapshot, validity, missing_evidence, coverage and residuals. Read requested_inputs, resolved_inputs, prior_provenance and input_ledger separately; an updated mass generates a new immutable artifact with the previous result retained.
