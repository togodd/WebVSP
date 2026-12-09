---
name: verification-and-delivery
description: Verify engineering evidence, fair comparisons, durable model/artifact delivery and scoped approvals. Use before making completion, feasibility or stability claims.
version: 7.0.0
allowed-tools: []
---

# Verification and delivery

Use before claiming completion, feasibility, stability, or a delivered model. Match each requirement to a value, source class, operating condition, snapshot, artifact/run, `validity`, `missing_evidence`, and any coverage/recalculation history.

## Source Classification & Evidence Ledger

Source classes are exact: `verified_prior`, `derived_from_verified_prior`, `user_input`, `contract_default`, `explicit_assumption`, and `native_evidence`. Keep geometry, mass, aerodynamic, propulsion, control, and electromagnetic claims in separate evidence items. A solver exit is not convergence; a preview is not a saved file; a static margin is not closed-loop safety.

For each engineering claim record:
- Requirement or question, source/evidence class, and exact snapshot/run/artifact/path reference.
- Method, version, units, reference values (`Sref`, `bref`, `cref`, CG), and operating conditions.
- Convergence or validity grade (`log10(MaxResidual) <= -2` for standard convergence), result, and limitation.

Common contradictions to resolve before writing final prose:
- Force per area written as pressure with the wrong scale, or mass and weight treated interchangeably.
- Aerodynamic shaft power labeled as electrical/battery power, or induced/wave drag added twice.
- Positive static margin presented as proof of trim, or nose-up `CMy` labeled nose-down.
- Candidate coefficients compared across different reference areas/chords/CGs.
- Solver exit presented as convergence, or preview artifact presented as a saved file.

## Delivery Checklist & Tool Recipes

- **Result**: state satisfied / not satisfied / unverified, governing values with units, and key assumptions/limitations.
- **Evidence**: cite exact snapshot, run, artifact, or file receipt; state convergence, reference tuple, mass source, and CG basis.
- **Files**: deliver a `.vsp3` only through `workspace(action="save_candidate", candidate_ref=..., path=...)` (works in both live browser and headless native runs); report the actual saved path and durable SHA-256 hash. Do not claim live application after saving a candidate, and do not claim overwrite without an approved receipt.
- **Remaining work**: list unresolved analyses, missing inputs, or approval steps candidly. Preserve old artifacts when a measured input is superseded and track branches with `vsp_compare(action="ledger_nodes")` or `design_ledger(action="rollback")`.

```json
{"action": "artifact", "artifact_ref": "<native_analysis_artifact_ref>", "query": "digest"}
```
```json
{"action": "save_candidate", "candidate_ref": "<candidate_ref>", "path": "/work/<model-name>.vsp3"}
```
