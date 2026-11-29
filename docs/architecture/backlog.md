# Architecture task pool

`Ready` means there is a bounded, verifiable next batch, not permission to delete adjacent code. `Characterize` requires baseline/consumer evidence first. `Decision` needs product or migration approval; continue other work meanwhile.

| ID | Status | Area / finding | Safe boundary and acceptance |
|---|---|---|---|
| G-01 | Done | Frontend CI ran Node tests with the wrong runner. | One npm test command for CI/local, both suites and fixture triggers, independent review. |
| G-02 | Done | Live VSPAERO reuse key dropped `solver_overrides`, while collection checked both payload spellings. | Reuse and record validation share semantic overrides; distinguish design bindings; skip malformed historical settings; retain stored format and exact evidence checks. |
| G-03 | Done | Removed unused dock components while preserving native geometry mirroring. | Production browser smoke covers the right dock, file panel and native engine; viewport/candidate preview runs in Chromium. |
| G-04 | Done | Dead frontend project-flow actions and orphan page types; backend definitions-only helpers remain separate. | Removed uncalled page actions/types and the dead drawer/status seams; public HTTP handlers and persisted tables untouched. Independent caller audit, type checks and unit tests. |
| G-05 | Done | Docs misstate current workspace, Python mount, release topology and provider mode. | Current workspace/file-link claims, Python capability tables, Agent provider/skill semantics, Docker/provider guidance, remote/release assumptions and historical labels corrected from code/tests. Historical trace links still need revision pins in a later archival pass; licenses, manifests and runtime paths preserved. |
| G-06 | Done | Orphaned `syncProbeFile`, `results_fixture_*`, and a query-gated workspace fixture had no real consumers. | Removed only the diagnostic dispatch/helpers and its unused frontend wrapper and fixture; live result codecs, candidate/analysis hooks, console and guarded test targets remain. Incremental WASM build and native smoke passed. |
| G-07 | Done | Mirror `Widgets`/`Custom` runtime cycle. | Extracted the shared window context into a leaf module, behavior unchanged; added an AST-based runtime import-cycle check to CI. Type-only edges stay separate. |
| G-08 | Done | Agent event history and live SSE have different event vocabularies. | Fixture-check live, replay, reconnect, ordering and duplicate handling; retain decoding old rows. |
| G-09 | Done | Workspace deletion checkpoint and filesystem ownership. | Delete checkpoints once; regression covers live deletion with a failed first durable save. Browser smoke covers multi-select, rename, delete and reload. |
| G-10 | Done | Release staging, source Docker builds and runtime smoke. | Require all three JS/WASM pairs; native smoke and production guard matrix pass; CI builds both images and exercises HTTP, Python, workspace and candidate VSPAERO. Remote CI has not been run from this uncommitted checkout. |
| G-11 | Done | Startup environment and persisted provider precedence. | Load env before home resolution; normalize stored catalogs; Compose leaves provider/reasoning/embed values to the env file unless an explicit override is used. |
| G-12 | Done | Worker/checkpointer construction and shutdown. | Shutdown/restart tests verify queue and watchdog exit and connection close; partial construction and failed SQLite-saver fallback also release connections. |
| G-13 | Done | Preserve domain records during schema migration. | Actual historical schema fixtures migrate with backup; domain and direct AgentStore entry points reject future versions. Inspector/report compatibility remains supported. |
| G-14 | Done | Agent HTTP clients duplicate transport/error mechanics; eligibility and effect rules are spread across adapters. | Consolidate narrow transport with contract fixtures (multipart, JSON error variants, SSE, WebSocket); retain distinct effects and fail-closed scope. |
| G-15 | Partial | Mixed CSS ownership and native visual tokens. | Styles now live with their owning modules and preserve original cascade/filter values. Production UI smoke passes; exhaustive visual comparison and broader state projections remain outside this structural batch. |
| G-16 | Decision | Public browser hooks, prototype code and upstream/desktop-only modules lack complete external reachability. | Record audience and supported variants; cover public integration or deprecate explicitly before deleting. Keep desktop/native API behavior and diagnostic provenance. |
| G-17 | Done | Retained unbound workspace writer payload differs from browser decoder; direct HTTP Python timeout not dispatched. | Reproduce each path with its actual consumer. Keep scoped durability/approval policy separate; do not remove public endpoints based on missing UI. |

Open sequencing: land independent correctness and low-risk deletion batches before cross-module migrations; add guards with each newly established invariant. Refresh this pool with concrete evidence rather than tracking broad aspirations as completion.

## 2026-11-29 acceptance update

The original findings above are historical descriptions. G-08 now has a cross-language event
vocabulary contract and existing ordering/replay tests. G-09 deletes with one checkpoint and
explicitly tests first-checkpoint failure. G-11/12 cover shutdown/restart and closed connections.
G-13 migrates actual historical schema fixtures with backup and rejects future versions; public
legacy workflows remain supported because Inspector/report still consume them. G-14 shares the
HTTP transport with multipart and error fixtures. G-17 tests the actual browser Python decoder
and timeout dispatch. G-10 now builds Docker in CI and runs native smoke; deployment runtime
acceptance is recorded in [the execution log](../REFACTOR_PROGRESS.md). G-15/16 retain their
broader visual/external-audience scope; module relocation alone does not close them.
