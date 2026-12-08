# AGENTS.md — WebVSP contributor guide

WebVSP forks OpenVSP 3.55.0. OpenVSP, its FLTK GUI and VSPAERO run in the browser as
WebAssembly. The page mirrors real FLTK widgets; it never reimplements an OpenVSP screen.
Fix GUI discrepancies in the mirror, keeping desktop/native OpenVSP behavior intact.

User setup: [README](README.md), [web](web/README.md), [WASM](web/wasm/README.md),
[Docker](deploy/docker/README.md). Module ownership and decisions:
[architecture](docs/architecture/README.md). Refactor scope and evidence:
[plan](docs/REFACTOR_PLAN.md), [progress](docs/REFACTOR_PROGRESS.md).

## Runtime and ownership

The main page owns React, the three.js view, GUI mirror and results viewer. The engine owns
the model and GUI on its `PROXY_TO_PTHREAD` thread. Browser calls queue jobs; only the engine
thread invokes model operations. `take()` and `takeBinary()` return results, events and GUI
changes. VSPAERO/vsploads run in a fresh `program.worker.js` per invocation.

| Path | Responsibility |
| --- | --- |
| `src/`, `Libraries/` | Upstream model, GUI, solvers and native build; targeted browser adaptations only |
| `web/wasm/engine/engine.cpp` | Engine entry, request preflight/dispatch, bounded queue turn, exported bindings |
| `web/wasm/engine/engine_state.h`, `engine_state.cpp` | Internal shared declarations, queues, result mutex and state |
| `mesh_vspm.cpp`, `model_serialization.cpp`, `model_watcher.cpp` | Native tessellation, JSON model, fingerprints and change events |
| `write_guard.cpp`, `write_preflight.cpp`, `modeling_ops.cpp` | Scoped writes, script-reentry guard lifetime, ownership validation |
| `geometry_inspection.cpp` | Bounded native geometry/parameter inspection |
| `live_api_bridge.cpp`, `live_results.cpp`, `*_ops.cpp`, `model_*.cpp` | Native API, results codecs and request families |
| `test_hooks.cpp` | Fixed diagnostic fixtures, compiled only behind test macros |
| `web/frontend/src/lib/` | Zero-upward-dependency pure browser primitives (`packet`, `crypto`, `download`, `records`, `storage`, `fltkLabel`, `programOutputGuard`) |
| `web/frontend/src/api/wasmEngine.ts` | Page engine lifetime, request submission and result polling |
| `api/engineTypes.ts`, `api/workspacePath.ts`, `api/programRunner.ts` | ABI/error types, canonical `/work` path validation, and injected process effects; zero upward imports in `src/api/` |
| `web/frontend/src/api/{moduleLoader,requestBridge,workspaceFs,programRunner}.ts` | Engine loading, route conversion, workspace files and child programs |
| `src/python/` | Pyodide runtime: `pythonBridge.ts`, `pythonSession.ts`, `pythonWorker.ts`, shared FS and native facades (`vspkit*.py`) |
| `src/design-system/` | Tokens, primitives, shared modal chrome, and `FidelityDisclosure` |
| `src/mirror/Widgets.tsx`, `mirror/widgets/` | Widget dispatch, layout, input, selectors and list/table rendering |
| `mirror/widgets/childRenderer.tsx` | Recursive renderer context, avoiding container-to-dispatch runtime cycles |
| `src/viewport/` & `src/features/viewport/` | `StudioViewport.tsx`, `PaneCanvas`, `GeomMesh`, `GroundGrid`, `MoveGizmo`, `Overlay`, `CpFieldOverlay`, `Background3DPlanes`, camera and transforms |
| `src/workspace/` & `src/features/outliner/` | File store, `openWorkspaceModel`, `autosave`, `BranchFilesList` (breadcrumbs, mkdir, rename, confirmed delete), preview and model association |
| `src/shell/`, `src/domain/`, `src/features/` | Studio shell (`StudioApp`, `StudioShell`, `StudioTopbar`, `layoutStore`, `blenderKeys`, `programHost`), dual-layer `historyStore` (native `ParmMgr` undo/redo + checkpoints), `agentStore`, `ledgerStore`, `relayStore`, `consoleStore`, `ShortcutsModal`, `CadExportModal`, `projectBundleClient`, `features/console/` (`PythonEditor`), `features/engineering-deck/` (`ClosureChecklistBar`, `PerformancePane`, `PerformanceC4Charts`, `ConstraintsPolarPane`, `EnvelopesModesPane`, `charts/`), `CopilotTokenStrip`, `PinParamPicker` |
| `src/agent/isolated/` | Pooled non-GUI engine Worker, model queries, inspection, measurements, candidate construction and sweep validation |
| `agent/native_worker/` | Default Linux headless OpenVSP 3.55.0 + OpenMP + STEPCode AP203 sidecar (`config.py`, `requirements.txt`, `render_{audit,raster,extract}.py`, bounded concurrency, process-group timeout kill, 1 GiB default LRU cache, read-only `/app`) |
| `agent/backend/app/bootstrap.py`, `app/primitives.py`, `app/config.py` | Resource construction/shutdown, zero-upward-dependency shared primitives, and env-var SSOT |
| `app/compute/`, `app/api/deps.py`, `app/api/routers/`, `app/agent3/routes/` | Native sidecar executor (`native_executor.py`, `export_verify.py`), shared FastAPI deps, project CRUD/archiving, unified project bundle `.zip`, native CAD export, health and durable Agent endpoints |
| `app/agent3/design/`, `app/agent3/persistence/`, `app/store/connection.py` | Tool contracts and services, centralized `a3_*` schema (`schema.py`), thread/resource/audit repositories, and unified SQLite connection factory (`connect`, `open_persistent`) |
| `app/agent3/evidence.py`, `app/engineering/` | Read-only project evidence plus shared units, sizing, Pareto optimization, airfoil 2D/CST, Class II weights/V-n, 4-DOF dynamics, cross-configuration performance (`performance.py`, `atmosphere.py`, `performance_*.py`) and structured fidelity cards (`fidelity.py`) |
| `agent/backend/tests/vv/`, `agent/evals/`, `web/frontend/scripts/e2e/` | Public reference aircraft V&V numerical benchmarks (CI-gated), evaluation tools and zero-mock browser checks |

## Contracts to preserve

- **Mirror, never replace screens.** `WebMirror.cpp` walks FLTK windows, emits diffs and applies
  widget input. `Widgets.tsx` renders original rectangles. Dock resizing resizes real FLTK
  windows. Plot SVG background and the CSS image filter must stay consistent.
- **Thread ownership.** Never invoke OpenVSP from the page/main thread; queue jobs. The queue
  turn is bounded between requests; individual native operations still run to completion.
  Preserve script guard preflight → mutation → readback → Watch → final guard check ordering.
- **Model updates.** The watcher fingerprints geoms including parents. `model_changed` bumps
  mesh revisions; native selection remains the authority. Mirror picks update the Geom Browser.
- **Meshes.** VSPM is written by `MeshBytes` in `mesh_vspm.cpp` and decoded by `api/mesh.ts`.
  Change both ends together. Preserve grids/triangles, feature lines, tag colors/edges, disk
  flags and symmetric-copy transforms. Results binary formats likewise require paired changes.
- **Workspace.** Files live under `/work`; uploads are copies, downloads explicit. IndexedDB
  checkpoints use a revision transaction. A conflicting tab becomes read-only. Live deletion
  and durable checkpoint failure are distinct: refresh the live listing and retain the error
  banner. Resolve canonical paths with `checkedWorkspacePath` (`api/workspacePath.ts`); reject traversal/symlinks.
- **Python FS.** `python/sharedFsMount.ts` and `api/pythonSharedFs.ts` mount engine files into
  Pyodide during a run. Ordinary Python file access and native API paths refer to the same FS.
- **Python generation.** After changing `VSP_Geom_API.h`, run the generator and audit below.
  Never hand edit `live_api_table.inc` or `src/python/python/live_api_table.py`. Four engine-only
  Mirror/clone functions remain unbound. Handwritten overload/out-param facades live in
  `openvsp_live.py`. File argument resolution is part of that contract.
- **Upstream Python.** Vendored native modules must remain byte-identical to
  `src/python_api/packages`; `scripts/build/check-native-modules.mjs` checks them and Constants.
- **Isolated jobs.** Import actual modules from the static Worker entry. Do not stringify
  functions with hidden closure dependencies. Validate solver outputs, reference dimensions,
  alpha coverage and native readbacks; successful exit alone is insufficient.
- **Persistence.** Back up before migration, preserve existing records, reject future schemas.
  Do not delete public project/evidence APIs based only on the current UI. Tests use temporary
  homes, never deployment data. Shut down workers before closing their checkpointer connection.
- **Events.** The canonical frontend event list must match backend EventType. Preserve per-thread
  cursor, deduplication, send idempotency and reconnect/history behavior.
- **Production guards.** Test macros are forbidden in production at configure and source levels.
  Any new engine translation unit must carry the same early guard and join the source matrix.

## Build and checks

For new work, use the smallest end-to-end scenario that exercises the changed
user workflow. Inspect the delivered file, numerical result, or visible failure
against an independent expectation. Reuse an existing scenario and its evidence
across handoffs. Default to zero new unit tests and skip blanket local test and
gate runs for routine changes. If an older internal unit test is invalidated by a
refactor and the same behavior is covered by the corresponding E2E, delete the stale
test rather than adding compatibility code solely to preserve it. Use a focused lower-level
check only for a specific failure that the workflow cannot reliably expose, such as a
production build accepting a test macro. Run that check when its boundary changes.

For Agent changes, exercise model decisions with a real provider when evaluating
those decisions. A provider-free browser/WASM replay can verify the native path.
For documentation-only edits, check the edited content and links. Treat shipped
Skills and sourced prior cards as runtime inputs. The [Agent platform plan](docs/agent-v2/OPENVSP_AGENT_PLATFORM_PLAN_V3.md)
records the current acceptance criteria.

The commands below are available per task or for diagnosis.
Run from repository root unless noted. Docker is the portable build/deployment path:

```sh
docker compose build
docker compose up -d --wait
./deploy/docker/smoke.sh
npm --prefix web/frontend ci
npm --prefix web/frontend run typecheck
npm --prefix web/frontend run check:cycles
npm --prefix web/frontend run check:i18n
npm --prefix web/frontend run lint
npm --prefix web/frontend test
npm --prefix web/frontend run test:python-live
python3 web/wasm/engine/audit_live_api.py
python3 scripts/check-doc-links.py
python3 scripts/check-python-cycles.py
python3 scripts/check-contracts.py
```

Backend: from `agent/backend`, `uv sync --locked --extra dev`, then `uv run ruff check app tests ../native_worker`
(Ruff enforces `E9, F, B, I, UP`; CI also lints `evals/`, `scripts/`, `web/wasm/engine/{gen_live_api,gen_enums,audit_live_api}.py`, `openvsp_live.py`, and `vspkit*.py`)
and `uv run pytest -q`. Frontend `lint` enforces `oxlint --deny-warnings`; development uses `npm --prefix web/frontend run dev` on :5173;
production build: `npm --prefix web/frontend run build`. Engine artifacts must already exist.

Native toolchain builds use PowerShell 7, emsdk and Ninja:
`pwsh -File web/wasm/build_wasm.ps1` or `-Stage vsp -Targets vsp_wasm,vsp_worker,vspaero,vsploads`.
The script stages all eight JS/WASM files into gitignored `web/frontend/public/wasm`.
Use `python3 web/wasm/engine/gen_live_api.py` to regenerate the bridge.

Run the production guard matrix from a temporary working directory using an absolute path to
`web/wasm/tests/production_guard/run.cmake`. It deliberately preserves its generated evidence.
`web/wasm/tests/queue_turn_test.py` exercises bounded queue turns. Docker engine builds also run
`vsp_wasm_smoke`, a model/tessellation/file round-trip test.

Browser console entry: `window.__webvspEngine.request('GET', '/model')`. Explicit browser test
hooks use `?python=1`; `?dualWasmProbe=1` remains a compatibility alias. Keep test contexts and
workspaces disposable. Production endpoints should be checked through the same-origin proxy.

## Release and changes

`.github/workflows/pages.yml` preserves standalone GitHub Pages publishing from `main`.
It pins Emscripten/CMake, caches libraries/FLTK and requires each JS/WASM pair. Docker ships the
web app and Agent together, preserving `agent/.data`. See the deployment guide for backup,
provider settings, rollback and host Ollama connectivity.

Use `rg` to find callers, including string registries, scripts, generated/build edges and public
hooks, before deletion. Keep changes reviewable; preserve behavior with appropriate regression
checks. Do not commit, push, publish or alter unrelated user data unless the user requests it.
