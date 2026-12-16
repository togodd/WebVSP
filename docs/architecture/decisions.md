# Architecture decision records

## ADR-001 — Evidence before removal (accepted)

**Context:** WebVSP includes upstream desktop sources, a browser port, public and compatibility interfaces, historical evidence, and executable fixtures. File age and zero static imports are not enough to prove obsolescence.

**Decision:** Before deleting any file, export, or route, verify reachability across source code, E2E scripts, Python host tests, Dockerfiles, CI workflows, `window.__*` hooks, and documented external contracts. Migrate all supported callers before deleting replaced code, and add automated anti-regression checks for newly established invariants.

**Consequences:** No destructive DB schema drops, upstream `src/`/`Libraries/` purges, or unapproved deletion of retained public project/evidence routes. Semantically distinct actions (permanent human deletion vs reversible Agent cleanup; live model vs candidate preview) stay distinct.

*Note: ADR-002 and ADR-003 covered superseded 2026-11/12 Wave 2 test-runner and worktree mechanics and were retired.*

## ADR-004 — Enforced directional layer boundaries (accepted 2026-12-09)

**Context:** File-level cycle checks (`check-module-cycles.mjs`, `check-python-cycles.py`) reported 0 cycles while hiding upward layer violations (`api -> shell/viewer/agent/workspace/i18n`, `i18n -> mirror`, `mirror -> shell`, `features/A -> features/B`, `models -> compute/engineering`, `api/routers -> agent3/routes` private helpers).

**Decision:** Extend both static AST checkers to enforce explicit directional layer rules in addition to zero runtime cycles, and scan `agent/native_worker/` and `vspkit*.py` alongside `agent/backend/app/`. Inject upward callbacks (e.g. `ProgramSpawnDeps`) rather than importing higher layers.

## ADR-005 — Single Source of Truth for runtime config & shared primitives (accepted 2026-12-09)

**Context:** `agent/backend/app/config.py` read only 2 env vars while 46 env reads (41 vars) were scattered across 14 backend modules with divergent defaults and parsing. Shared utilities (`packet()`, `sha256Hex()`, `triggerBlobDownload()`, `asRecord()`, `Strict`, filename sanitizers, upload limits, CAD format allowlists, physical constants) were duplicated 3–12 times, causing real bugs (UTF-16 byte length mismatch in `geometryInspect.ts`, unvalidated `WEBVSP_AGENT_WORKERS`, missing `allow_inf_nan=False`, missing `bem` export format).

**Decision:** Centralize all backend application env vars in `app/config.py` (allowing only standard HTTP proxy vars in `models/proxy.py`), centralize backend shared primitives in `app/primitives.py` and physical constants in `app/engineering/atmosphere.py`, centralize frontend browser utilities in `web/frontend/src/lib/` and workspace path guards in `web/frontend/src/api/workspacePath.ts`, and enforce config SSOT via AST gate.

## ADR-006 — Compute execution belongs in `app/compute/`, not `app/agent3/` (accepted 2026-12-09)

**Context:** The native Linux OpenVSP sidecar client (`native_executor.py`) and dual-executor router (`engine_executor.py`) lived inside `app/agent3/`, forcing `api/routers/health.py` and `api/routers/native_export.py` to import from `agent3` and duplicating snapshot compaction/retry across executors.

**Decision:** Move `native_executor.py` and `export_verify.py` to `app/compute/`, bound the per-host snapshot LRU cache, keep `app/compute/` independent of `app/agent3/`, and let `app/agent3/engine_executor.py` compose `app/compute/native_executor.py` with the browser host executor.

## ADR-007 — Centralized SQLite schema authority & connection PRAGMAs (accepted 2026-12-09)

**Context:** Previously, 48 SQLite tables were declared across 7 files, causing ad-hoc tables to be forgotten by cascade deletes and bundle export/import, and causing raw `sqlite3.connect()` calls in bundle routers to bypass WAL/busy_timeout/foreign_keys PRAGMAs.

**Decision:** Declare all `a3_*` tables centrally in `app/agent3/persistence/schema.py`, route every SQLite connection (including checkpoint DB reads/writes during bundle export/import) through `app/store/connection.py`, and narrow exception handlers so `database is locked` or corrupt JSON remapping is never silently swallowed.

## ADR-008 — Machine-enforced cross-language & multi-runtime contracts (accepted 2026-12-09)

**Context:** `EventType` vs `AGENT_EVENT_TYPES`, `nginx.conf` CSP vs `sandbox-policy.mjs`, `vspkit*.py` vs `pythonWorker.ts`/`vspkit.py` (`_VSPKIT_MODULES`)/`apiCatalog.generated.ts`, and dual-executor op/format registries previously drifted silently (e.g. `add_boom` missing from completions, `bem` missing from `native_export.py`, `links_total` crashing `InspectionReceipt`).

**Decision:** Add `scripts/check-contracts.py` and wire it into CI alongside `gen-python-completions.mjs --check`, `oxlint --deny-warnings`, expanded Ruff rules (`E9, F, B, I, UP`), and `docker compose config -q`.

## ADR-009 — Lean, general aircraft agent baseline (accepted 2026-12-16)

**Context:** Scenario-specific evaluation patches accumulated across prompts, runtime skills, backend loop guards, Chinese natural-language regex parsers, duplicate TypeScript mesh audits, and historical evolution dumps, increasing prompt/schema overhead and coupling production code to individual test prompts.

**Decision:** Remove all scenario-specific heuristics, natural-language regex tool restrictions, synthetic save injections, loop spin/duplicate blockers, dead pre-v5 bridges, prior-pack verification ceremony, and historical evolution dumps. Maintain the 8-tool agent contract, lean prompts and skills, preserved public HTTP/browser hooks, and physics V&V gates documented in [agent-baseline.md](agent-baseline.md).
