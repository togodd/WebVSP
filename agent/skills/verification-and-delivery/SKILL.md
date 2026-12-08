---
name: verification-and-delivery
description: Verify engineering evidence, fair comparisons, durable model/artifact delivery and scoped approvals. Use before making completion, feasibility or stability claims.
version: 6.1.0
allowed-tools: []
---

# Verification and delivery

Use before claiming completion, feasibility, stability or a delivered model. Match each requirement to a value, source class, operating condition, snapshot, artifact/run, `validity`, `missing_evidence` and any coverage/recalculation history.

Source classes are exact: `verified_prior`, `derived_from_verified_prior`, `user_input`, `contract_default`, `explicit_assumption`, and `native_evidence`. Keep geometry, mass, aerodynamic, propulsion, control and electromagnetic claims in separate evidence items. A solver exit is not convergence; a preview is not a saved file; a static margin is not closed-loop safety.

Read project-level sizing/mission/loads/dynamics/performance state with `design_ledger(action="get")`, branch comparisons with `vsp_compare(action="ledger_nodes")`, and raw `native_analysis_json` receipts with `vsp_inspect(action="artifact", artifact_ref=..., query=...)`. Deliver a `.vsp3` only through `workspace(action="save_candidate", candidate_ref=..., path=...)`; report its durable hash and receipt. Preserve old artifacts when a measured input is superseded, and state the new lineage (using `design_ledger(action="rollback")` if reverting a branch).

References: evidence-ledger.md, delivery-checklist.md, recipes.md.
