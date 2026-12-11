# Repository, layer and state ownership map

Wave 2 converged state (`refactor/arch-governance-202612`, 2026-12-09) — **259** production frontend TS/TSX modules (`web/frontend/src/`, 278 total `.ts`/`.tsx`/`.css` files), **185** backend modules (`agent/backend/app/`), **15** native worker modules (`agent/native_worker/`), **11** `vspkit` modules (`web/frontend/src/python/python/vspkit*.py`), and **23** core WASM engine C++/H files (`web/wasm/engine/`: 21 TUs + 2 headers). Upstream `src/` and `Libraries/` (OpenVSP 3.55.0) remain read-only except targeted browser adaptations.

The contributor file index and command reference live in [AGENTS](../../AGENTS.md). This document owns **layer directions**, **state ownership**, and **cross-boundary contracts**.

## Canonical layer architecture

### Frontend (`web/frontend/src/`)

Dependency arrows point strictly downward; cycles and upward arrows are forbidden and enforced by `npm run check:cycles`:

```mermaid
flowchart TD
    Shell["shell/ (StudioApp, StudioShell, StudioTopbar, keymap)"] --> Features["features/* (isolated feature slices; no feature->feature imports)"]
    Features --> Domain["domain/* (agent, ledger, history, relay, console, units, projection)"]
    Features --> Design["design-system/ (tokens, primitives, shared badges)"]
    Features --> Viewport["viewport/ & mirror/ & viewer/"]
    Domain --> AgentCore["agent/ (httpClient, isolated worker pool, WS bridge, transport)"]
    Domain --> Workspace["workspace/ (file store, modelAssociation, open/autosave)"]
    Viewport --> Api["api/ (WASM engine ABI, VSPM codec, workspacePath, programRunner)"]
    Mirror["mirror/ (FLTK window/widget mirror)"] --> Api
    Workspace --> Api
    AgentCore --> Api
    Python["python/ (Pyodide runtime, sharedFsMount, vspkit)"] --> Api
    Api --> Lib["lib/ & i18n/ (pure leaf utilities: packet, crypto, download, storage, i18n)"]
    Design --> Lib
```

### Backend & Native Worker (`agent/backend/app/`, `agent/native_worker/`)

```mermaid
flowchart TD
    Bootstrap["bootstrap.py (composition root, lifespan)"] --> Api["api/routers/ (HTTP/WS edge, deps)"]
    Bootstrap --> Agent3["agent3/ (runs, graph, engine_executor, tools, design, ledger, routes)"]
    Api --> Agent3
    Api --> Compute["compute/ (WS host registry, native sidecar & export verify)"]
    Api --> Store["store/ & artifacts/ (SQLite authority, migrations, blob store)"]
    Agent3 --> Compute
    Agent3 --> Engineering["engineering/ (conceptual physics, sizing, V&V, fidelity)"]
    Agent3 --> Models["models/ (LLM client, reasoning, proxy, vision capability)"]
    Agent3 --> Store
    Compute --> Config["config.py & primitives (env SSOT, Strict, IDs, sanitizers, Cancelled)"]
    Models --> Config
    Store --> Config
    Engineering --> Config
```

## State ownership map

| Concept | Authoritative owner | Read models / constraints |
|---|---|---|
| Live 3D model, parameters, selection | OpenVSP WASM engine (`web/wasm/engine/`) | `web/frontend/src/store.ts` projects engine events and bumps mesh/value/schema revisions. Native selection is authoritative. |
| Workspace files (`/work`) & conflict | Engine `/work` live FS + `api/workspacePersistence.ts` (IndexedDB checkpoints) | `workspace/modelAssociation.ts` tracks open `.vsp3` path (updated on open, save, rename, delete). `workspace/autosave.ts` owns crash-recovery draft restore. Canonical path validation lives in `api/workspacePath.ts`. |
| Candidate snapshots & analysis evidence | Content-addressed `app/artifacts/store.py` + `agent/snapshotStore.ts` (48 MiB browser LRU) | `agent/candidateView.ts` is disposable preview state. Native OpenMP sidecar `agent/native_worker/` caches `.vsp3` inputs in 1 GiB LRU (`/tmp/vsp-worker-cache`). |
| Domain projects/artifacts vs Agent runs | `app/store/sqlite_store.py` (versioned migrations, backup-before-upgrade) + `app/agent3/persistence/schema.py` (centralized `a3_*` schema) on `agent.db` | All SQLite connections go through `app/store/connection.py` (`connect` / `open_persistent` with `WAL`, `foreign_keys=ON`, `busy_timeout=10000`). Agent message history (`a3_messages`) and events (`a3_events`) live directly in `agent.db` (zero `checkpoints.db`). |
| Agent execution & thread streaming | `app/agent3/runs.py` (`RunService`) + `web/frontend/src/domain/agent/agentStore.ts` | Canonical `EventType` (`app/agent3/models.py`) === `AGENT_EVENT_TYPES` (`web/frontend/src/agent/workbench/eventTypes.ts`), enforced by `scripts/check-contracts.py`. |
| Dual compute execution (WASM vs Native) | `app/agent3/engine_executor.py` + `app/compute/{native_executor,export_verify}.py` + `agent/native_worker/` | Native sidecar owns headless OpenVSP 3.55.0 + OpenMP VSPAERO + STEP AP203 + Phase 5 4-view renderer (`ops_render.py` + `render_{audit,raster,extract}.py`). Browser isolated worker (`agent/isolated/`) is fallback & interactive preview executor. |
| Engineering ledger & conceptual physics | `app/agent3/ledger/service.py` + `app/engineering/` | Physical constants single-sourced in `app/engineering/atmosphere.py`. Public V&V suite in `agent/backend/tests/vv/`. |
| Runtime configuration & env vars | `agent/backend/app/config.py` (backend SSOT); `agent/native_worker/config.py` (worker config) | Direct `os.environ`/`os.getenv` reads outside config modules (except standard HTTP proxy env vars in `models/proxy.py` and whitelisted subprocess env forwarding in `native_worker/server.py`) are forbidden by automated AST check. |
| UI layout, modals, keymap & i18n | `shell/layoutStore.ts` + `i18n/index.ts` (`src/i18n/dicts/*`, gated by `check:i18n`) | Global modal chrome belongs in `design-system/`, never imported implicitly from feature CSS. |
| `vspkit` Python SDK | `web/frontend/src/python/python/vspkit*.py` (single git-tracked source) | Consumed by Pyodide (`pythonWorker.ts`), backend AST introspection (`python_api.py`), completions generator (`gen-python-completions.mjs`), and native worker (`/opt/vspkit`). Parity enforced by `scripts/check-contracts.py`. |

## Cross-boundary contracts (machine-enforced)

1. **Event vocabulary**: `app/agent3/models.py:EventType` === `web/frontend/src/agent/workbench/eventTypes.ts:AGENT_EVENT_TYPES`.
2. **Sandbox CSP**: `deploy/docker/nginx.conf` === `web/frontend/scripts/build/sandbox-policy.mjs`.
3. **`vspkit` manifest & completions**: `vspkit*.py` on disk === `pythonWorker.ts` imports === `vspkit.py` `_VSPKIT_MODULES` === `apiCatalog.generated.ts` freshness.
4. **Native worker op/analysis & CAD format parity**: `app/primitives.py` === `agent/native_worker/{ops_analysis,vsp_runner}.py` === `web/frontend/src/agent/isolated/{analyses,types}.ts` (and `cadExportClient.ts` ⊆ backend SSOT).
5. **Upstream Python & Live API parity**: `check-native-modules.mjs` (byte-identical vendored modules) and `web/wasm/engine/audit_live_api.py` (780 functions / 122 shapes).
6. **C++ production macro guard**: `web/wasm/tests/production_guard/run.cmake` across all 21 engine TUs + `Parm.cpp` + `ScriptMgr.cpp`.
