# Repository and ownership map

Survey baseline: `70b85beb` (9,505 tracked files: 8,777 in `src/`, 339 in `web/`, 165 in `agent/`, 116 in `examples/`, 39 in `Libraries/`, 38 in `docs/`, plus release and root assets). Counts are inventory, not a deletion target. Scope was checked through tracked references, static module imports, executable entry points, build inputs and focused interface reviews; generated contracts, dynamic registration and external consumers require their own reachability checks.

## Module ownership

The contributor module map and command reference live in [AGENTS](../../AGENTS.md).
This document owns state boundaries and architectural constraints rather than a second file inventory.
The [task pool](backlog.md) records acceptance; the [execution log](../REFACTOR_PROGRESS.md)
records this refactor's measured results. Executable evaluation fixtures are in
[agent/evals](../../agent/evals/README.md); historical traces are indexed
[separately](../trace-observability/README.md).

## State ownership

| Concept | Authority and read models |
|---|---|
| Live model, parameters, selection | OpenVSP owns values and the selection. [Browser model store](../../web/frontend/src/store.ts) projects engine events for rendering and invalidates mesh views. Model reference binding is project/session/epoch scoped; it is not a saved revision or serialized model. |
| Workspace files and conflict | Engine `/work` is the live view. [Workspace persistence](../../web/frontend/src/api/workspacePersistence.ts) owns tab-local checkpoint/restore and detects conflicting revisions; durable receipt means independently verified persisted bytes, not a live FS read. [Workspace model association](../../web/frontend/src/workspace/modelAssociation.ts) tracks the UI's explicit path and identity. [Draft autosave](../../web/frontend/src/api/autosave.ts) is a different restore policy, not the file store. |
| Candidate and analysis evidence | Content-addressed artifact bytes and metadata plus task/solver provenance. [Native analysis](../../agent/backend/app/agent3/design/analysis_tool.py) binds effective inputs and immutable results to frozen snapshots. [Candidate preview](../../web/frontend/src/agent/candidateView.ts) is a disposable presentation state. |
| Project/revisions/jobs vs. Agent conversation | [Domain database](../../agent/backend/app/store/sqlite_store.py) owns project records and domain jobs. [AgentStore](../../agent/backend/app/agent3/store.py) owns runs, turns, approvals and event/audit rows in the same database file. Engineering tasks use the AgentStore connection. LangGraph checkpoints have separate semantics and use a separate SQLite file by default, with in-memory fallback. Do not combine migrations without durable fixture/recovery tests. |
| Agent resource and workspace actions | [Agent task state](../../agent/backend/app/agent3/task_state.py) persists planning, answers and budget. [Workspace changes](../../web/frontend/src/api/workspaceChanges.ts) own versioned, reversible Agent actions; the human workspace UI has deliberately different deletion semantics. |
| Provider settings | Agent environment defaults and optional persisted overrides; fixed mode prevents switching. [Configuration](../../agent/backend/app/config.py) owns environment file and home resolution, while [backend composition](../../agent/backend/app/bootstrap.py) applies provider policy. Explicit Compose overrides remain opt-in. |
| UI preferences and transient state | [Studio layout store](../../web/frontend/src/shell/layoutStore.ts), [StudioShell](../../web/frontend/src/shell/StudioShell.tsx), [FltkInspectorHost](../../web/frontend/src/features/inspector/FltkInspectorHost.tsx), and [ShortcutsModal](../../web/frontend/src/features/workspace-menu/ShortcutsModal.tsx) own workspace modes, panel widths, dual-pane horizontal/vertical FLTK dock splits, bottom engineering deck, three keymap profiles (`studio` / `openvsp` / `blender`), searchable shortcuts, and 4-mode 3D viewport layout separately from persisted domain state. [History store](../../web/frontend/src/domain/history/historyStore.ts) bridges native `ParmMgr` undo/redo and structural checkpoints. [Locale & typed i18n dictionaries](../../web/frontend/src/i18n/index.ts) (`src/i18n/dicts/*`, gated by `check:i18n`) own all page UI strings; native labels retain their own mirror/layout constraints. |
| Conceptual physics & V&V | [Engineering ledger service](../../agent/backend/app/agent3/ledger/service.py) owns project specs, missions, applicability checks, 2D parameter sweeps ([parameter_sweep.py](../../agent/backend/app/engineering/parameter_sweep.py)), and conceptual physics outputs ([performance.py](../../agent/backend/app/engineering/performance.py), [performance_helicopter.py](../../agent/backend/app/engineering/performance_helicopter.py), [performance_ext.py](../../agent/backend/app/engineering/performance_ext.py), [fidelity.py](../../agent/backend/app/engineering/fidelity.py)). Public reference aircraft V&V numerical benchmarks — including Flying-Wing/BWB, pure multi-rotor, and real 3D OpenVSP/VSPAERO wind-tunnel polar checks — live in [tests/vv](../../agent/backend/tests/vv/test_vv_subsonic_fixed_wing.py) and run automatically in CI (`agent-regression.yml` and `docker-smoke.yml`). |

## Dependency observations

The Python import checker resolves runtime imports, including nested imports, and excludes
`TYPE_CHECKING` branches. The TypeScript AST checker excludes type-only and lazy dynamic
imports. Their current counts and results are in the execution log. Neither proves reachability
through registries or external consumers; use contract evidence before removal.

## Documentation authority

Behavior is decided by runtime code, executable configs and verified contracts. [Root README](../../README.md) routes audiences, [AGENTS](../../AGENTS.md) describes contributor boundaries, [web README](../../web/README.md) owns frontend development, [WASM README](../../web/wasm/README.md) the engine runbook, [Docker README](../../deploy/docker/README.md) deployment, and [Agent3 guide](../../agent/docs/agent3.md) the Agent contract. Fork [CHANGES](../../CHANGES.md) and trace evidence are historical/reference material, not operational configuration. Several still contain old behavior and are listed in the task pool.
