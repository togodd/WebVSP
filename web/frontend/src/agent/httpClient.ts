/** Shared Agent transport, including multipart uploads and structured API errors. */
const BASE_KEY = 'webvsp.agent.base'
const DEFAULT_BASE = 'http://127.0.0.1:8765'

function defaultAgentBase(): string {
  return import.meta.env.VITE_WEBVSP_AGENT_SAME_ORIGIN === '1' && typeof window !== 'undefined'
    ? window.location.origin : DEFAULT_BASE
}

export function agentBase(): string {
  const fallback = defaultAgentBase()
  try {
    const saved = localStorage.getItem(BASE_KEY)
    return saved && !(fallback !== DEFAULT_BASE && /^http:\/\/(localhost|127\.0\.0\.1):8765\/?$/.test(saved)) ? saved : fallback
  } catch { return fallback }
}

export class AgentHttpError extends Error {
  readonly status: number
  readonly detail: unknown
  constructor(status: number, detail: unknown, fallback: string) {
    const message = typeof detail === 'string' ? detail
      : detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string'
        ? detail.message : JSON.stringify(detail) ?? fallback
    super(message)
    this.name = 'AgentHttpError'
    this.status = status
    this.detail = detail
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (!(init?.body instanceof FormData) && !headers.has('content-type')) headers.set('content-type', 'application/json')
  const response = await fetch(`${agentBase()}${path}`, { ...init, headers })
  if (!response.ok) {
    let detail: unknown = response.statusText
    try { const payload = await response.json(); detail = payload.detail ?? detail } catch { /* non-JSON response */ }
    throw new AgentHttpError(response.status, detail, response.statusText)
  }
  return response.json() as Promise<T>
}

export async function upload<T>(path: string, file: File, params: Record<string, string> = {}): Promise<T> {
  const query = new URLSearchParams(params).toString()
  const body = new FormData()
  body.append('file', file)
  return request<T>(`${path}${query ? `?${query}` : ''}`, { method: 'POST', body })
}
