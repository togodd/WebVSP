# WebVSP Phase A · M1 Baseline Measurement Report (E1)

> **Recorded**: 2026-12-07 (`refactor/agent-v2-native`, isolated 3-service Docker stack on `http://127.0.0.1:18090` using real Chromium + real OpenVSP 3.55.0 WASM + real Agent backend + real hardened `vsp-worker` with STEPCode AP203; zero mocks).
>
> **Protocol**: [Core Tasks T1–T4](core-tasks-t1-t4.md) · **Active CI Harness**: [e2e-studio-workbench.mjs](../../web/frontend/scripts/e2e/e2e-studio-workbench.mjs) (deterministic M1–M4 Studio & Engineering Deck regression running in `.github/workflows/docker-smoke.yml`, superseding the historical M1 prototype harness)

---

## 1. Environment & Stack Proof

| Component | Configuration / Measured Proof |
| --- | --- |
| Frontend + Proxy | Nginx 1.27 (`deploy/docker/nginx.conf`, COOP/COEP + same-origin `/api` & `/ws/host`) + production `web/frontend/dist` + rebuilt OpenVSP 3.55.0 WASM (`ParmMgr` dual-layer undo) |
| Native Sidecar (`vsp-worker`) | Default enabled (`WEBVSP_ENGINE_EXECUTOR=auto`), OpenVSP `3.55.0`, `openmp_threads=4`, `max_concurrency=2`, `cache_max_bytes=2147483648` (2 GiB LRU), `step_export=true` (STEPCode AP203), `/app` & `/opt` read-only |
| HTTP Smoke (`deploy/docker/smoke.sh`) | `PASS` (`http://127.0.0.1:18090`, verified `native_worker.healthy=true` & `step_export=true`) |
| Uncaught Browser Errors (`pageerror`) | **0** across all tasks and clean-browser restore |

---

## 2. Core Tasks T1–T4 Measured Baseline

| Task | Scope Exercised | Status | Wall-Clock (ms) | User Steps | Errors | Independent Artifact / Invariant Proof |
| --- | --- | --- | ---: | ---: | ---: | --- |
| **T1** | Build Wing + Fuselage, 3× `TotalSpan` edits (`18 → 12 → 14 → 16`), 3× `Ctrl+Z` + 1× `Ctrl+Shift+Z`, upload `/work/t1_baseline.txt` | **PASS** | `3,441` | `12` | `0` | Undo trace `[14, 12, 18]` exact; Redo `12`; `modelEpoch="0"` unchanged; Wing selection survived; `/work/t1_baseline.txt` persisted |
| **T2** | Create 2nd isolated project (`M1 Multi-Project Beta`), create & search 11 threads (no 8-item cap), dirty reload `beforeunload` guard, `+ Folder`, inline Rename, Delete confirmation cancel | **PASS** | `1,868` | `16` | `0` | `visible_threads=11`; `Aero Sweep Case 10` searchable; `beforeunload_guarded=true`; `/work/trade_runs` created; `t1_baseline.txt → t1_renamed.txt`; delete confirmation intercepted & preserved file |
| **T3** | Manual checkpoint capture, wing span sweep `[12, 15, 18] m` vs BBox Y-span oracle, structural topology add (`+POD`, `2 → 3` geoms), checkpoint restore | **PASS** | `1,438` | `8` | `0` | Monotonic BBox Y-span `[12.0, 15.0, 18.0] m`; topology restore recovered `geoms=2` cleanly |
| **T4** | UI CAD Export **STEP AP203** (`.stp`, mm units) via `vsp-worker` + Unified **Project Bundle `.zip`** export & import into 100% clean browser context | **PASS** | `1,976` | `9` | `0` | `m1_handoff.stp`: `286,168 B`, `ISO-10303-21;`, `20` `B_SPLINE_SURFACE_WITH_KNOTS` NURBS surfaces, `MILLI` units, `END-ISO-10303-21;`; `M1_Multi-Project_Beta_bundle.zip`: `34,156 B`; clean browser restored `2` geoms, `/work/t1_renamed.txt`, and `11` threads |

---

## 3. Sidecar Hardening & Offline Degradation Verification (A5 / A6)

| Check | Result | Measured Evidence |
| --- | --- | --- |
| Read-only `/app` & `/opt` isolation (`webvsp` uid 1000) | **PASS** | Write attempts under `/app` and `/opt/openvsp` rejected with `PermissionError` |
| STEP AP203 Untrimmed & Split/Stitch B-Rep | **PASS** | Untrimmed `286,099 B` (`B_SPLINE_SURFACE_WITH_KNOTS`, `MILLI`, geom names); Split&Stitch `337,142 B` (`ADVANCED_FACE` B-Rep) |
| Concurrency semaphore (`WEBVSP_NATIVE_MAX_CONCURRENCY=2`) | **PASS** | 4 simultaneous requests capped at `peak_active=2` |
| Timeout process-group kill (`os.killpg(..., SIGKILL)`) | **PASS** | Child solver terminated immediately on timeout; `0` orphan processes, `0` residual `/tmp/vsp-worker-runs/job-*` directories |
| Cache LRU eviction (`WEBVSP_NATIVE_CACHE_MAX_BYTES=1 MiB` test) | **PASS** | Evicted down to `1,002,114 B <= 1,048,576 B` while protecting in-flight SHAs |
| Offline Sidecar Graceful Degradation (`vsp-worker` stopped) | **PASS** | `/api/health` returned `200 ok` with `native_worker.healthy=false`; UI pill updated to `Sidecar Offline · Browser WASM`; STEP surfaced actionable error; IGES transparently fell back to browser WASM (`offline_wing.igs`, `133,488 B`, valid `S 1`/`G 1` IGES headers, `0` page errors) |

---

## 4. Regression & Quality Gates (Historical M1 Snapshot)

> **Current CI note**: The prototype `e2e-studio-agent-contracts.mjs` and `e2e-m1-baseline.mjs` harnesses have since been consolidated into the 4 CI-gated Golden E2Es in `.github/workflows/docker-smoke.yml` (`e2e-modeling-interop.mjs`, `e2e-studio-workbench.mjs`, `e2e-aero-mdo-ledger.mjs`, `e2e-dual-executor-resilience.mjs`), with current budgets of `9` Agent tools / `8,914 B <= 9,000 B`, `27` backend pytest (incl. `22` V&V benchmarks), `186` Python / `240` TS production modules (`0` cycles), and `10` frontend vitest tests.

- **M1 Studio v4.1 × Agent Layer A Contracts (historical)**: **ALL PASSED** in `106.8 s` against the isolated M1 stack (including 16-phase SSOT, 52-part industrial AdvLink cascade `HTail=5.74 / TipPod_L=8.20`, Relay `484 B <= 496 B`, 700+ `tool_progress` folding, Contract B approval reject rollback, `ask_user`, Esc Stop, DeliverableStrip, Split FLTK, and Settings persistence).
- **WASM Engine & Production Guards**: `vsp_wasm_smoke.js` PASS; `web/wasm/tests/production_guard/run.cmake` PASS; `audit_live_api.py` (`780` functions, `0` problems); `queue_turn_test.py` PASS.
- **Backend & Schema Budget**: `ruff check` PASS; `check-python-cycles.py` (`159` modules, `0` cycles); `pytest` (`5/5` PASS); clean-instance Project Bundle round-trip (zero API-key leakage, zero PK collision on double import) PASS; `measure_tool_schemas.py` = `8,926 B <= 9,000 B`.
- **Frontend**: `tsc -b` (`0` errors); `check:cycles` (`220` modules, `0` cycles); `oxlint` (`0` errors); `vitest` (`33/33` PASS).
- **Self-Critique Bugs Caught & Fixed During M1 Verification**:
  1. Upstream `src/cmake/extLibraryFind.cmake` unconditionally forced `-DVSP_NO_STEP` → restored upstream OpenVSP 3.55.0 STEPCode AP203 cleanly inside `vsp-worker.Dockerfile` (keeping WASM `-DVSP_NO_STEP` untouched).
  2. `artifacts` / `tasks` / `approvals` / `design_ledgers` tables duplicate IDs/paths inside JSON `payload` columns → updated `project_bundle.py` to remap embedded JSON fields on import so `/artifacts/{id}/raw` resolves cleanly on fresh instances.
  3. Browser WASM IGES/STL offline fallback in `web/frontend/src/agent/isolated/analyses.ts` called nonexistent `FindParm` via `api()` and passed parm ID to `liveParmSet` → caught by live offline degradation test and fixed to `liveParmFind` + `liveParmSetById`.
  4. Dirty-open `.vsp3` confirmation banner (B2) intercepted automated `.file-row` clicks in existing contracts E2E → added `data-testid="file-open-dirty-confirm-btn"` and restored the explicit `+ New design thread` menu row in `WorkspaceMenu`.

---

## 5. Target Improvements for M2–M4

- **M2**: Cut geometry/analysis inspection friction (inline SVG FLTK plots + CSV export, 3D Measure raycast, live `ClippingMgr` cross-section planes, 5-field `.adb` Cp/Cf/Mach/dCp/Vorticity visualization, starter aircraft library, Python IDE abort/save/autocomplete).
- **M3**: Enable zero-AI interactive Design Ledger panels (Requirements, Mission, Constraints, Sizing, Tradeoff) and verify **T1–T3** dual-path completion time & V&V reference benchmarks (NACA 0012 / Cessna 172 / ONERA M6 / B737-800).
- **M4**: Verify multi-model Agent generalization across fixed-wing, eVTOL, flying wing, and high-speed configurations with real LLM evaluation.
