# WebVSP architecture governance

Original governance baseline: `70b85beb`; the current refactor starts at `2241354c`.
Current execution evidence is in [REFACTOR_PROGRESS](../REFACTOR_PROGRESS.md). This area tracks boundaries and decisions. Product setup and behavior remain documented in the component guides, not duplicated here.

- [Repository and ownership map](map.md)
- [OpenVSP 3.55.0 native parity coverage matrix](native-parity-matrix.md)
- [Decision records](decisions.md)
- [Prioritized task pool](backlog.md)
- [Progress and verification](progress.md)

## How to work in parallel

Each batch names its owner, paths, consumers, behavior to preserve, and independent reviewer. Reserve paths before edits; do not run bulk formatters or generators against another agent's work. For a contract change, characterize both ends and migrate all known consumers in the same batch, or record a bounded compatibility window and retirement condition. Shared entry points and generated outputs need an integration owner. When a helper appears unused, inspect build/package edges, string registries, public hooks, runtime script loading and documented consumers before deletion.

The sequence is **observe → verify authority and callers → compare options → migrate → delete → independently review → test → commit**. An inventory is a starting point, not proof of exhaustive reachability. Unknown external contracts, destructive migrations, or architecture decisions affecting the product are marked for confirmation while independent batches continue. This governance effort follows the [checkout and integration decision](decisions.md#adr-003--work-in-the-original-repository-accepted-scope-updated-2026-11-29).
