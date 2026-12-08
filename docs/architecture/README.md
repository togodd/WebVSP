# WebVSP architecture governance

Historical Wave 1 baseline: `70b85beb` → `80902c84` (2026-11-29; archived execution log in [REFACTOR_PROGRESS](../REFACTOR_PROGRESS.md)).
Current Wave 2 governance baseline: `ec30ab1c` (2026-12-09), executed in an isolated Git worktree (`refactor/arch-governance-202612`) with independent objective review after every batch.

This area owns architectural boundaries, state ownership, enforceable invariants, decisions, and the active governance backlog. Product setup and runtime behavior remain documented in the component guides, not duplicated here.

- [Repository, layer and state ownership map](map.md)
- [OpenVSP 3.55.0 native parity coverage matrix](native-parity-matrix.md)
- [Architecture decision records](decisions.md)
- [Prioritized governance task pool](backlog.md)
- [Wave 2 governance progress and verification](progress.md)

## Governance loop and parallel work rules

Every governance batch follows a strict closed loop:
**observe → verify authority & callers → compare lowest-complexity options → characterize baseline → migrate all callers → delete replaced code → independent objective review → fix review findings → enforce anti-regression gate → verify → commit**.

Rules:
- Never introduce a new abstraction without migrating 100% of supported callers and deleting the superseded implementation in the same batch.
- Apply the **Deletion Test** to every layer: keep an abstraction only if removing it would leak real complexity into callers.
- Never break upstream OpenVSP desktop behavior (`src/`, `Libraries/`), public read-only project/evidence HTTP contracts, SQLite migration safety, `window.__*` browser hooks, or FLTK mirror fidelity.
- Items requiring product decisions or breaking external migrations are tracked explicitly under `PD-*` in [backlog.md](backlog.md) while independent batches proceed.
