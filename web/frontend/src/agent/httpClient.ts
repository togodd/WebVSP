/** Shared Agent transport, including streaming binary fetches, multipart uploads, and structured API errors. */
import { readStorage } from '../lib/storage'

const BASE_KEY = 'webvsp.agent.base'
const DEFAULT_BASE = 'http://127.0.0.1:8765'

export function resolveSameOriginBase(pageHref: string): string {
  return new URL('.', pageHref).href.replace(/\/$/, '')
}

export function resolveHostSocketUrl(baseHref: string, pageHref: string): string {
  const base = new URL(baseHref, pageHref)
  base.protocol = base.protocol === 'https:' ? 'wss:' : 'ws:'
  return new URL('ws/host', `${base.href.replace(/\/$/, '')}/`).href
}

function defaultAgentBase(): string {
  return import.meta.env.VITE_WEBVSP_AGENT_SAME_ORIGIN === '1' && typeof window !== 'undefined'
    ? resolveSameOriginBase(window.location.href) : DEFAULT_BASE
}

export function agentBase(): string {
  const fallback = defaultAgentBase()
  const saved = readStorage(BASE_KEY)
  return saved && !(fallback !== DEFAULT_BASE && /^http:\/\/(localhost|127\.0\.0\.1):8765\/?$/.test(saved)) ? saved : fallback
}

export class AgentHttpError extends Error {
  readonly status: number
  readonly detail: unknown
  constructor(status: number, detail: unknown, fallback: string) {
    const rawMessage =
      typeof detail === 'string' && detail
        ? detail
        : detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string' && detail.message
          ? detail.message
          : detail !== undefined && detail !== null && detail !== ''
            ? JSON.stringify(detail)
            : ''
    super(rawMessage || fallback || `HTTP ${status}`)
    this.name = 'AgentHttpError'
    this.status = status
    this.detail = detail
  }
}

/** Low-level Agent backend fetch sharing the canonical base URL resolution. */
export function agentFetch(path: string, init?: RequestInit): Promise<Response> {
  return fetch(`${agentBase()}${path}`, init)
}

/** Stream raw bytes from the Agent backend with a strict upper bound and guaranteed stream cancellation. */
export async function fetchBoundedBytes(
  path: string,
  maxBytes: number,
  init?: RequestInit,
  limitMessage = 'Response exceeds byte limit',
): Promise<Uint8Array<ArrayBuffer>> {
  const response = await agentFetch(path, { cache: 'no-store', redirect: 'error', ...init })
  if (!response.ok) {
    throw new AgentHttpError(response.status, response.statusText || `HTTP ${response.status}`, `HTTP ${response.status}`)
  }
  if (!response.body) {
    throw new AgentHttpError(response.status, `Empty response body (HTTP ${response.status})`, `HTTP ${response.status}`)
  }
  const reader = response.body.getReader()
  const chunks: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > maxBytes) throw new Error(limitMessage)
      chunks.push(value)
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
  const bytes = new Uint8Array(new ArrayBuffer(size))
  let offset = 0
  for (const chunk of chunks) {
    bytes.set(chunk, offset)
    offset += chunk.byteLength
  }
  return bytes
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (!(init?.body instanceof FormData) && !headers.has('content-type')) headers.set('content-type', 'application/json')
  const response = await agentFetch(path, { ...init, headers })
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
  const sep = path.includes('?') ? '&' : '?'
  return request<T>(`${path}${query ? `${sep}${query}` : ''}`, { method: 'POST', body })
}
