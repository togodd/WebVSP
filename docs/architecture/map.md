# Repository and ownership map

Survey baseline: `70b85beb` (9,505 tracked files: 8,777 in `src/`, 339 in `web/`, 165 in `agent/`, 116 in `examples/`, 39 in `Libraries/`, 38 in `docs/`, plus release and root assets). Counts are inventory, not a deletion target. Scope was checked through tracked references, static module imports, executable entry points, build inputs and focused interface reviews; generated contracts, dynamic registration and external consumers require their own reachability checks.

## Runtime dependency direction

```text
                                       ┌─ Pyodide console / Python compatibility facade
Browser / React ─ UI and projections ──┼─ live OpenVSP WASM job queue ─ owning pthread
                                       └─ candidate worker ─ isolated WASM ─ VSPAERO worker
       │ HTTP + SSE                                    ▲
       ▼                                               │ host WebSocket / scoped Agent calls
FastAPI ─ projects, artifacts & jobs ─ Agent3 registry/turns ─ host transport
       │                               │
       └──── SQLite + artifact files ──┴─ LangGraph checkpoints (separate SQLite by default)
```

The two browser connections have different purposes: SSE reports Agent run events; the host WebSocket executes operations in the tab that owns the model. Browser candidates and analyses use frozen `.vsp3` bytes, not a second live-model authority. A preview, model apply and durable save are different effects. Do not merge their checks or retries merely because both may handle the same bytes.

| Area | Responsibility and contract entry |
|---|---|
| Native OpenVSP | [CMake root](../../CMakeLists.txt), [native build](../../src/CMakeLists.txt), geometry core and [public OpenVSP API declaration](../../src/geom_api/VSP_Geom_API.h). Preserve desktop/API behavior and upstream fixtures; track the web delta separately. |
| Browser engine and FLTK mirror | [Engine queue](../../web/wasm/engine/engine.cpp) owns native dispatch and revision/epoch checks. [WebMirror](../../src/gui_and_draw/WebMirror.cpp) projects FLTK windows and accepts their input; TS renders those windows, not a second implementation of their business logic. [WASM build](../../web/wasm/build_wasm.ps1) and [instructions](../../web/wasm/README.md) own native artifact assembly. |
| Browser API and modeling | [WASM transport](../../web/frontend/src/api/wasmEngine.ts), [UI-facing convenience API](../../web/frontend/src/api/client.ts), [modeling service entry](../../web/frontend/src/modeling/index.ts). Guarded operations bind model epoch at execution; retain compatibility callers of scalar/raw APIs unless separately retired. [Generated live API process](../../web/wasm/engine/gen_live_api.py) owns generated dispatch/table; Python handwritten facade provides adapters for signatures the generator cannot express. |
| React UI | [App composition](../../web/frontend/src/App.tsx), [tool dock](../../web/frontend/src/RightToolDock.tsx), [viewport](../../web/frontend/src/viewport/Viewport.tsx), [mirror store](../../web/frontend/src/mirror/store.ts), [workspace panel](../../web/frontend/src/workspace/WorkspacePanel.tsx), and [Agent Workbench](../../web/frontend/src/agent/workbench/Workbench.tsx). CSS and shell governance must preserve FLTK layout and input contracts. |
| Agent/HTTP | [FastAPI composition](../../agent/backend/app/api/main.py), [Agent3 router](../../agent/backend/app/agent3/api.py), [tool registry](../../agent/backend/app/agent3/tools_impl.py), [runtime](../../agent/backend/app/agent3/langchain_engine.py), [host transport](../../agent/backend/app/compute/websocket_host.py). Retain public HTTP routes and the legacy/unbound registry while there is a documented consumer; lack of a current UI button is not a contract retirement. |
| Release and fixtures | [Pages](../../.github/workflows/pages.yml) publishes static frontend/WASM. [Compose](../../compose.yaml) deploys both the web service and Agent backend; [Dockerfile](../../Dockerfile) builds the frontend/engine and [agent Dockerfile](../../deploy/docker/agent.Dockerfile) handles the service. [Agent regression](../../.github/workflows/agent-regression.yml) is a separate verification pipeline. Trace scripts and fixtures under [trace observability](../trace-observability/README.md) have executable consumers as well as historical prose. |

## State ownership

| Concept | Authority and read models |
|---|---|
| Live model, parameters, selection | OpenVSP owns values and the selection. [Browser model store](../../web/frontend/src/store.ts) projects engine events for rendering and invalidates mesh views. Model reference binding is project/session/epoch scoped; it is not a saved revision or serialized model. |
| Workspace files and conflict | Engine `/work` is the live view. [Workspace persistence](../../web/frontend/src/api/workspacePersistence.ts) owns tab-local checkpoint/restore and detects conflicting revisions; durable receipt means independently verified persisted bytes, not a live FS read. [Workspace model association](../../web/frontend/src/workspace/modelAssociation.ts) tracks the UI's explicit path and identity. [Draft autosave](../../web/frontend/src/api/autosave.ts) is a different restore policy, not the file store. |
| Candidate and analysis evidence | Content-addressed artifact bytes and metadata plus task/solver provenance. [Isolated jobs](../../agent/backend/app/agent3/isolated_jobs.py) check effective inputs/result identity and record evidence. [Candidate preview](../../web/frontend/src/agent/candidateView.ts) is a disposable presentation state. |
| Project/revisions/jobs vs. Agent conversation | [Domain database](../../agent/backend/app/store/sqlite_store.py) owns project records and domain jobs. [AgentStore](../../agent/backend/app/agent3/store.py) owns runs, turns, approvals and event/audit rows in the same database file. Engineering tasks use the AgentStore connection. LangGraph checkpoints have separate semantics and use a separate SQLite file by default, with in-memory fallback. Do not combine migrations without durable fixture/recovery tests. |
| Agent resource and workspace actions | [Agent task state](../../agent/backend/app/agent3/task_state.py) persists planning, answers and budget. [Workspace changes](../../web/frontend/src/api/workspaceChanges.ts) own versioned, reversible Agent actions; the human workspace UI has deliberately different deletion semantics. |
| Provider settings | Agent environment defaults and optional persisted overrides; fixed mode prevents switching. [Configuration](../../agent/backend/app/config.py) owns environment file and home resolution, while [backend composition](../../agent/backend/app/api/main.py) applies provider policy. Startup precedence defects are tracked, not papered over in docs. |
| UI preferences and transient state | [Tool dock](../../web/frontend/src/RightToolDock.tsx) owns active/visited panels and reads legacy preference keys for migration. Browser shell and workbench own view preferences and optimistic state separately from persisted domain state. [Locale](../../web/frontend/src/i18n/index.ts) is an app preference; native labels retain their own mirror/layout constraints. |

## Dependency observations

A static audit of 74 tracked backend Python modules found no strongly connected component among resolved application imports, including nested imports. A TS AST inventory of 110 tracked production modules identified a runtime cycle between [Widgets](../../web/frontend/src/mirror/Widgets.tsx) and [Custom](../../web/frontend/src/mirror/Custom.tsx); the apparent `client`/`wasmEngine` back edge is type-only. Static imports do not cover dynamic routes, registries or resource loading. Treat these numbers as initial audit evidence; add a baseline-aware graph check when breaking a real cycle, rather than an allow-all or unverified zero-cycle rule.

## Documentation authority

Behavior is decided by runtime code, executable configs and verified contracts. [Root README](../../README.md) routes audiences, [AGENTS](../../AGENTS.md) describes contributor boundaries, [web README](../../web/README.md) owns frontend development, [WASM README](../../web/wasm/README.md) the engine runbook, [Docker README](../../deploy/docker/README.md) deployment, and [Agent3 guide](../../agent/docs/agent3.md) the Agent contract. Upstream [CHANGELOG](../../CHANGELOG.md), fork [CHANGES](../../CHANGES.md) and trace evidence are historical/reference material, not operational configuration. Several still contain old behavior and are listed in the task pool.
