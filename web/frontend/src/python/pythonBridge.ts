import { beginPythonWorkspaceUse, persistWorkspaceNow, pythonEngineCall, workspaceEngineFs } from '../api/wasmEngine'
import { runPythonSession, type ConsoleSession, type PythonSessionEffects } from './pythonSession'
export type { ConsoleProfile, ConsoleResult, ConsoleSession } from './pythonSession'

function liveEffects(signal?: AbortSignal): PythonSessionEffects {
  return {
    call: pythonEngineCall, workspace: workspaceEngineFs,
    begin: beginPythonWorkspaceUse, persist: persistWorkspaceNow,
    createWorker: () => new Worker(new URL('./pythonWorker.ts', import.meta.url), { type: 'module' }),
    assets: new URL(`${import.meta.env.BASE_URL}pyodide/`, window.location.href).href,
    signal,
  }
}

/** Explicit user Python retains live model/workspace access and approval. */
export function runSyncScript(code: string): Promise<unknown> { return runPythonSession(liveEffects(), 'script', code) }
export function startConsoleSession(signal?: AbortSignal): Promise<ConsoleSession> {
  return runPythonSession(liveEffects(signal), 'console') as Promise<ConsoleSession>
}
