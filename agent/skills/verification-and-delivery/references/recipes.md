# Delivery evidence recipe

Read the project engineering ledger (mission closure, buildup, Class II/V-n loads, dynamics, performance, and closure checklist) via `design_ledger(action="get")`, and read raw `native_analysis_json` receipts via `vsp_inspect(action="artifact", artifact_ref=..., query=...)`. A `.vsp3` deliverable is written only by `workspace(action="save_candidate", candidate_ref=..., path=...)`; report the durable receipt and hash. Preserve older artifacts when a measured input is superseded and track branches with `vsp_compare(action="ledger_nodes")` or `design_ledger(action="rollback")`.

Recipe: `vsp_inspect(action="artifact")`
```json
{"action": "artifact", "artifact_ref": "native_analysis_artifact_from_vsp_analyze", "query": "digest"}
```

Recipe: `workspace(action="save_candidate")`
```json
{"action": "save_candidate", "candidate_ref": "candidate_0123456789abcdef0123456789abcdef", "path": "/work/civil-concept.vsp3"}
```

Keep each numeric leaf's exact source classification: `verified_prior`, `derived_from_verified_prior`, `user_input`, `contract_default`, `explicit_assumption`, or `native_evidence`. Record method conditions, snapshot hash, validity, `missing_evidence`, coverage, and solver residuals.
