---
name: verification-and-delivery
description: Verify engineering evidence, fair candidate comparisons, and durable model or artifact delivery before making completion, feasibility, or stability claims.
version: 9.0.0
allowed-tools: []
---

# Verification and delivery

Use this skill before reporting completion, mission feasibility, stability, or a delivered model.

## Engineering integrity checks

- **Separate evidence from assumptions**: Distinguish user requirements, explicit assumptions, conceptual screening estimates, and native OpenVSP solver receipts. Cite the exact `snapshot_ref`, `candidate_ref`, or `artifact_ref` from this session.
- **Check units, signs, and references**: Verify length and mass units, reference dimensions (`Sref`, `bref`, `cref`), CG location, and operating conditions. Compare candidate coefficients only under a matched reference tuple and flow condition.
- **Do not conflate exit 0 with validity**: Check VSPAERO residual convergence (`log10(MaxResidual) <= -2`), sweep coverage, and method boundaries. Potential flow does not establish viscous stall, positive static margin does not prove trim or closed-loop handling, and a rigid mass model does not verify structures.
- **Avoid common bookkeeping errors**: Never confuse mass with weight, shaft power with electrical or battery draw, or double-count induced and wave drag.

## Delivery discipline

- **State outcomes plainly**: Report whether each requirement passed, failed, or remains unverified, along with governing values, units, and key limitations.
- **Inspect full receipts when needed**: Read complete solver JSON evidence inside `run_python(runtime="engineering")` via `al.artifacts.read_json("<artifact_ref>")`.
- **Keep candidate, save, and live apply separate**: A candidate `candidate_ref` is a frozen preview. Deliver a `.vsp3` file through `fs_write(action="save_candidate", candidate_ref=..., path="/work/<name>.vsp3", overwrite=false)` and report the saved path and SHA-256 only after receiving a successful receipt. Applying to the live canvas (`apply_live`) is a separate action.
- **Report remaining gaps**: State unresolved analyses, unverified assumptions, or pending user approvals clearly.

```json
{"action": "save_candidate", "candidate_ref": "<candidate_ref>", "path": "/work/<model-name>.vsp3", "overwrite": false}
```
