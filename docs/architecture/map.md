# State ownership

When two views disagree, start with the writer. The browser can display a change before it is durable.

| Question | Authority | What can disagree |
|---|---|---|
| Which geometry and selection are live? | [Engine](../../web/wasm/engine/engine.cpp) and [watcher](../../web/wasm/engine/model_watcher.cpp) | A stale mesh or mirror selection can lag a completed edit. |
| Will the edit survive a reload? | [Workspace checkpoints](../../web/frontend/src/api/workspacePersistence.ts) | A successful live delete can coexist with a failed checkpoint. Show both outcomes. |
| Which aircraft was analyzed? | [Stored artifacts](../../agent/backend/app/artifacts/store.py) and the run receipt | A preview, the active model and the saved file can be different revisions. |
| What happened before reconnect? | [Thread history](../../agent/backend/app/agent3/persistence/threads_repo.py) | Stream delivery alone does not establish that a message was saved. |
| Which evidence supports a conclusion? | [Engineering ledger](../../agent/backend/app/agent3/ledger/service.py) | Equal output labels need not mean equal reference dimensions, units or conditions. |

## Boundaries

- [Browser layers](../../web/frontend/scripts/build/check-module-cycles.mjs) and [backend layers](../../scripts/check-python-cycles.py)
- [Shared contracts](../../scripts/check-contracts.py) and [engine production checks](../../web/wasm/tests/production_guard/run.cmake)
- [Design decisions](decisions.md) and [native parity](native-parity-matrix.md)
