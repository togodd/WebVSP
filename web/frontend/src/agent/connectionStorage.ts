/** Browser pointers to server-owned records; storage may be unavailable. */
export const PROJECT_KEY = 'webvsp.agent.project'
export const THREAD_KEY = 'webvsp.agent3.thread'

export function storedConnection(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

export function saveConnection(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch { /* The connection still works without persistence. */ }
}
