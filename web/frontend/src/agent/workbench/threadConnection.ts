import { AgentHttpError } from '../httpClient'
import { THREAD_KEY, storedConnection, saveConnection } from '../connectionStorage'
import { agent3, type A3Event, type A3Thread } from './api3'

type ThreadConnection = { thread: A3Thread; events: A3Event[]; threads: A3Thread[] }
const pending = new Map<string, Promise<ThreadConnection>>()

/** Share bootstrap across StrictMode effects; only a confirmed 404 discards a pointer. */
export function ensureThread(projectId: string): Promise<ThreadConnection> {
  const existing = pending.get(projectId)
  if (existing) return existing
  const load = async (): Promise<ThreadConnection> => {
    const saved = storedConnection(THREAD_KEY)
    if (saved) {
      try {
        const loaded = await agent3.thread(saved)
        if (loaded.thread.project_id === projectId) {
          return { ...loaded, threads: await agent3.threads(projectId) }
        }
      } catch (error) {
        if (!(error instanceof AgentHttpError) || error.status !== 404) throw error
      }
      saveConnection(THREAD_KEY, null)
    }
    const threads = await agent3.threads(projectId)
    if (threads.length) {
      const loaded = await agent3.thread(threads[0].id)
      saveConnection(THREAD_KEY, loaded.thread.id)
      return { ...loaded, threads }
    }
    const thread = await agent3.createThread(projectId, '工程会话')
    saveConnection(THREAD_KEY, thread.id)
    return { thread, events: [], threads: [thread] }
  }
  const promise = load().finally(() => pending.delete(projectId))
  pending.set(projectId, promise)
  return promise
}
