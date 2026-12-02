// Console store helper: one persistent Python session created through the same
// bridge as script mode, so Python calls reach the page engine identically.
import { startConsoleSession, type ConsoleResult, type ConsoleSession } from '../python/pythonBridge'

let session: ConsoleSession | null = null
let starting: Promise<ConsoleSession> | null = null
let generation = 0

async function ensureSession(): Promise<ConsoleSession> {
  if (session) return session
  if (!starting) {
    const current = generation
    starting = startConsoleSession().then((s) => {
      if (current !== generation) {
        s.close()
        throw new Error('Python console session was reset during startup')
      }
      session = s
      return s
    }).catch((error) => {
      starting = null
      throw error
    })
  }
  return starting
}

export function resetSession(): void {
  generation += 1
  session?.close()
  session = null
  starting = null
}

export type ConsoleRun = ConsoleResult

export async function runInConsole(code: string, profile = false): Promise<ConsoleRun> {
  const active = await ensureSession()
  return active.run(code, profile)
}
