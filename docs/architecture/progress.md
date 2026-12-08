# Governance progress (Wave 2)

> Wave 1 (`70b85beb` → `80902c84`, 2026-11-29, batches `G-01`..`G-17` & `WP-01`..`WP-24`) is archived in [REFACTOR_PROGRESS.md](../REFACTOR_PROGRESS.md).

## Wave 2 baseline (`ec30ab1c`, 2026-12-09)

- **Worktree:** `/home/togo/WebVSP-arch-governance` on branch `refactor/arch-governance-202612`.
- **Parallel read-only audit completed across 4 domains:** Frontend (279 hand-written files), Backend/Agent (186 modules / 33,063 LOC), Native Worker + Python Bridge + WASM Engine (11 worker modules / 22 engine C++ files / 11 `vspkit` modules), and Tooling/CI/Docker/Scripts/Docs.
- **Baseline verification gates (all passing before edits):**
  - Frontend: `typecheck` pass, `check:cycles` (253 modules, 0 cycles), `check:i18n` (1368 EN/ZH keys, 233 files), `oxlint` (0 errors, **77 warnings**), `vitest` (3 files, 10 passed), `test:python-live` (all passed), `vite build` (509ms, **8 `INEFFECTIVE_DYNAMIC_IMPORT` warnings**).
  - Backend & Repo: `ruff` (`E9, F` only) pass, `check-python-cycles.py` (186 modules, 0 cycles), `pytest` (30 passed, 3 skipped), `audit_live_api.py` (780 functions, 122 shapes, 0 problems), `check-native-modules.mjs` pass, `check-doc-links.py` (66 files, 0 missing), C++ `production_guard` matrix (all 23 files × 4 macros pass).

## Completed Wave 2 batches

- **AG-00 (Baseline docs):** Updated `docs/architecture/{README,map,decisions,backlog,progress}.md` with the Wave 2 audit map, ADRs (`ADR-002`–`ADR-008`), prioritized batch plan (`AG-01`–`AG-12`), and deferred product decisions (`PD-01`–`PD-05`).
- **AG-01 (Backend P0 crash & SQLite integrity):** Fixed `projects.py:88` `current.a3runs.graph_lock(th.id)` crash; centralized `a3_vision_rounds` DDL & `vision_round_scope()` in `persistence/schema.py` and wired shared-hash-safe cleanup (`threads_repo.py`) + remapped bundle roundtrip (`bundle_export.py`, `bundle_import.py`); routed checkpoint fallback SQLite connections through `store/connection.py`; replaced 4 silent `except Exception: pass` blocks in `bundle_import.py` with explicit JSON-error logging; narrowed `OperationalError` catches in `threads_repo.py` to missing tables only; unified raw artifact security headers & MIME mapping in `artifacts.py`. Independent `arch-reviewer` caught a P1 shared-hash deletion bug + P2 test gaps on round 1; fixed and passed round 2 (`VERDICT: PASS`; `38 passed, 3 skipped`, `ruff` pass, 0 cycles).
