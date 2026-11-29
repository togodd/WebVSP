# Governance progress

## Initial inventory and baseline

- Starting source: `70b85beb`. Independent read-only reviews covered frontend, Agent/backend, native/build and documentation. The [map](map.md) describes the audited runtime layers and state owners; the [task pool](backlog.md) marks findings separately from completed work. Full upstream and external-client reachability is not established.
- Initial locked backend baseline: 677 tests passed. Frontend baseline: 645 application tests and 12 Node script tests; TypeScript passed. Bare Vitest initially failed because it mis-discovered three Node-owned suites. Read-only audit checks also passed for native Python packaging, the generated live API (780 functions / 122 shapes), and live Python host tests (152 cases plus import alias smoke). This does not certify all browser/native/deployment variants.
- User requested work in the original repository. Existing edits were transferred and the temporary worktree created for this task was removed. No deploy or push.

## Completed batches

- **G-01 — `8d9d700a`:** Unified frontend verification entry points for developers and CI. Independent review confirmed both runners and found a consumed case fixture missing from CI trigger paths; both PR and push filters now include it. Passed `npm test` (645 Vitest + 12 Node tests) and `npm run typecheck` in the original checkout after migration.
- **G-02 — `99daf954`:** Reproduced three stale hits when only reference area, Mach, or thin geometry set changed. Reuse and collection now use the same settings interpretation; identical bytes under different candidate references are not interchangeable evidence. The reviewer reproduced malformed stored overrides aborting lookup; those records are now skipped. The stored schema and completed-artifact checks did not change. Full backend: 684 passed. This batch used deterministic regression tests, not an additional provider call or a solver run.
- **G-04 — `28655315`:** Removed the uncalled legacy project-flow page actions, their client wrappers, the unused design/document/ledger type cluster, the inert drawer read and the unobserved bridge status callback. HTTP endpoints and backend tests remain. Independent review found no remaining caller of anything removed.
- **G-03 — `9ef975fb`:** Removed the retired side-panel implementation (~240 lines), its dead CSS and the old `Dock.tsx` name; the fullscreen overlay is now `ViewerOverlay.tsx` with unchanged behavior. Acceptance scripts now use `right-tool-dock`, `right-dock-content`, `dock-collapse`, `geometry-open` and `webvsp.rightDock`; they still require a live browser/WASM run. Reviewer verified no tracked source reference remains. Frontend tests 645 + 12, type-check, lint and production build passed.
- **G-05 (partial) — `7216f43f`:** Corrected current workspace/file-link claims in the root, web, WASM and Python guides; labeled the write-back/XML-observation designs and the stale CHANGES file section as historical; documented the Compose Agent dependency, the actual `/work` path rules and the single right tool dock. A second docs review found no broken links. Remaining scope is the Python capability table and deploy/provider guidance.
- **G-06:** Removed the orphaned `results_fixture_*` dispatch/state/helpers, the scratch-file `syncProbeFile` diagnostic, its unused frontend wrapper and mock, and the uncalled `__webvspWorkspaceTest` seam with its fixture module. `IntArrayJson` and live result paths remain. Incremental WASM build and native smoke passed; frontend 644 + 12 tests, type-check and lint passed.

- **G-08/G-11 (partial):** The Workbench now subscribes to `verification_warning` and `checkpoint_saved`, and renders verification warnings from live and replayed events. The default app loads `agent/.env` before resolving `WEBVSP_AGENT_HOME`, with an explicit `Settings` still winning; the compatibility provider-switch route now normalizes saved catalog rows before writing. Backend 687 passed, frontend 644 + 12, type-check and lint passed.

## Next

- G-07/G-08 are the next characterization batches. Keep archived evidence, upstream changes and user data out of destructive cleanup until separately characterized.
