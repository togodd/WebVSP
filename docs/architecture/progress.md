# Governance progress

## Initial inventory and baseline

- Starting source: `70b85beb`. Independent read-only reviews covered frontend, Agent/backend, native/build and documentation. The [map](map.md) describes the audited runtime layers and state owners; the [task pool](backlog.md) marks findings separately from completed work. Full upstream and external-client reachability is not established.
- Initial locked backend baseline: 677 tests passed. Frontend baseline: 645 application tests and 12 Node script tests; TypeScript passed. Bare Vitest initially failed because it mis-discovered three Node-owned suites. Read-only audit checks also passed for native Python packaging, the generated live API (780 functions / 122 shapes), and live Python host tests (152 cases plus import alias smoke). This does not certify all browser/native/deployment variants.
- User requested work in the original repository. Existing edits were transferred and the temporary worktree created for this task was removed. No deploy or push.

## Completed batches

- **G-01 — `8d9d700a`:** Unified frontend verification entry points for developers and CI. Independent review confirmed both runners and found a consumed case fixture missing from CI trigger paths; both PR and push filters now include it. Passed `npm test` (645 Vitest + 12 Node tests) and `npm run typecheck` in the original checkout after migration.

- **G-02 — sweep reuse:** Reproduced three stale hits when only reference area, Mach, or thin geometry set changed. Reuse and collection now use the same settings interpretation; identical bytes under different candidate references are not interchangeable evidence. The reviewer reproduced malformed stored overrides aborting lookup; those records are now skipped. The stored schema and completed-artifact checks did not change. Full backend: 684 passed. This batch used deterministic regression tests, not an additional provider call or a solver run.

## Next

- G-03/G-04/G-05 can proceed independently when paths and verification gates are reserved. Keep archived evidence, upstream changes and user data out of destructive cleanup until separately characterized.
