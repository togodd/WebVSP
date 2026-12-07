// Console store helper: one persistent Python session created through the same
// bridge as script mode, so Python calls reach the page engine identically.
import { startConsoleSession, type ConsoleResult, type ConsoleSession } from '../python/pythonBridge'

let session: ConsoleSession | null = null
let starting: Promise<ConsoleSession> | null = null
let startAbort: AbortController | null = null
let activeRun: Promise<ConsoleResult> | null = null
let generation = 0

async function ensureSession(): Promise<ConsoleSession> {
  if (session && !session.isClosed()) return session
  if (session?.isClosed()) session = null
  if (!starting) {
    const current = generation
    const controller = new AbortController()
    startAbort = controller
    starting = startConsoleSession(controller.signal).then((s) => {
      if (current !== generation || s.isClosed()) {
        s.close()
        throw new Error('Python console session was reset during startup')
      }
      session = s
      starting = null
      if (startAbort === controller) startAbort = null
      return s
    }).catch((error) => {
      if (current === generation) {
        starting = null
        if (startAbort === controller) startAbort = null
      }
      throw error
    })
  }
  return starting
}

export function resetSession(): void {
  generation += 1
  startAbort?.abort()
  startAbort = null
  session?.close()
  session = null
  starting = null
  activeRun = null
}

/**
 * Stop the currently executing console cell. First attempts a soft SIGINT via
 * Pyodide's SharedArrayBuffer interrupt buffer (preserving variables and warm
 * interpreter state). If the worker does not unwind within 400 ms (for example,
 * blocked inside native/C code or Atomics.wait), terminates and resets it.
 */
export async function stopConsoleExecution(): Promise<'interrupted' | 'terminated' | 'idle'> {
  if (starting && !session) {
    resetSession()
    return 'terminated'
  }
  const current = session
  const running = activeRun
  if (!current || current.isClosed()) {
    if (running) resetSession()
    return running ? 'terminated' : 'idle'
  }
  if (!running) return 'idle'
  current.interrupt()
  let settled = false
  const wait = running.then(() => { settled = true }, () => { settled = true })
  await Promise.race([wait, new Promise<void>((r) => setTimeout(r, 400))])
  if (settled && !current.isClosed()) return 'interrupted'
  resetSession()
  return 'terminated'
}

export type ConsoleRun = ConsoleResult

export async function runInConsole(code: string, profile = false): Promise<ConsoleRun> {
  const active = await ensureSession()
  const runPromise = active.run(code, profile)
  activeRun = runPromise
  try {
    return await runPromise
  } finally {
    if (activeRun === runPromise) activeRun = null
    if (session?.isClosed()) session = null
  }
}
