/** Agent 3.0 client: durable threads, event stream, approvals and resources. */
import { agentBase } from '../api'

export interface A3Event {
  thread_id: string
  seq: number
  type: string
  payload: Record<string, unknown>
  run_id: string | null
  created_at: string
}

export interface A3Thread {
  id: string
  project_id: string
  title: string
  status: string
  last_seq: number
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${agentBase()}${path}`, {
    ...init,
    headers: { 'content-type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!response.ok) {
    let detail: unknown = response.statusText
    try { detail = (await response.json()).detail ?? detail } catch { /* not json */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return response.json() as Promise<T>
}

export const agent3 = {
  createThread: (projectId: string, title: string) =>
    request<A3Thread>('/api/agent3/threads', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, title }),
    }),
  threads: (projectId: string) =>
    request<A3Thread[]>(`/api/agent3/threads?project_id=${encodeURIComponent(projectId)}`),
  thread: (threadId: string) =>
    request<{ thread: A3Thread; events: A3Event[] }>(`/api/agent3/threads/${threadId}`),
  turn: (threadId: string, text: string) =>
    request<{ run: { id: string }; thread_id: string; status: string }>(
      `/api/agent3/threads/${threadId}/turns`,
      { method: 'POST', body: JSON.stringify({ text }) },
    ),
  run: (runId: string) =>
    request<{ id: string; status: string }>(`/api/agent3/runs/${runId}`),
  rename: (threadId: string, title: string) =>
    request<A3Thread>(`/api/agent3/threads/${threadId}`, {
      method: 'PATCH', body: JSON.stringify({ title }),
    }),
  remove: (threadId: string) =>
    request<{ deleted: string }>(`/api/agent3/threads/${threadId}`, { method: 'DELETE' }),
  resume: (threadId: string) =>
    request<{ run: { id: string }; status: string }>(`/api/agent3/threads/${threadId}/resume`,
      { method: 'POST' }),
  stop: (threadId: string) =>
    request<{ status: string }>(`/api/agent3/threads/${threadId}/stop`, { method: 'POST' }),
  decide: (approvalId: string, approved: boolean, scope: 'once' | 'thread' | 'project' = 'once') =>
    request<{ approval: { status: string }; grant: { id: string } | null }>(
      `/api/agent3/approvals/${approvalId}`,
      { method: 'POST', body: JSON.stringify({ approved, scope }) },
    ),
  grants: (projectId: string) =>
    request<{ id: string; tool: string; scope: string; thread_id: string }[]>(
      `/api/agent3/grants?project_id=${encodeURIComponent(projectId)}`),
  revokeGrant: (grantId: string) =>
    request<{ deleted: string }>(`/api/agent3/grants/${grantId}`, { method: 'DELETE' }),
  streamUrl: (threadId: string, after: number) =>
    `${agentBase()}/api/agent3/threads/${threadId}/events?after=${after}`,
  ingest: (projectId: string, path: string, collection = 'default') =>
    request<{ source_id: string; chunks: number; path: string }>('/api/agent3/knowledge/ingest', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, collection, path }),
    }),
  search: (projectId: string, query: string) =>
    request<{
      results: { id: string; source_path: string; page: number | null; text: string; score: number; generation: number | null }[]
      citations: { chunk_id: string; source_path: string; page: number | null; heading: string; generation: number | null; quote: string }[]
    }>('/api/agent3/knowledge/search',
      { method: 'POST', body: JSON.stringify({ project_id: projectId, query }) }),
  usage: (projectId: string) =>
    request<{ calls: number; prompt_tokens: number; completion_tokens: number; errors: number;
              cost: number; latency_p50_ms: number | null; latency_p95_ms: number | null }>(
      `/api/agent3/usage?project_id=${encodeURIComponent(projectId)}`),
  verifier: (projectId: string) =>
    request<{ items: { name: string; status: string; detail: string }[]; ready: boolean }>(
      `/api/agent3/verifier?project_id=${encodeURIComponent(projectId)}`),
  report: (projectId: string) =>
    request<{ html_artifact_id: string; pdf_artifact_id: string | null; verified: boolean }>(
      `/api/agent3/report?project_id=${encodeURIComponent(projectId)}`, { method: 'POST' }),
  embedder: () =>
    request<{ provider: string; dim: number; vectors: boolean; rebuilt: boolean }>(
      '/api/agent3/knowledge/embedder'),
  reindex: (projectId: string) =>
    request<{ chunks: number }>(`/api/agent3/knowledge/reindex?project_id=${encodeURIComponent(projectId)}`,
      { method: 'POST' }),
  sources: (projectId: string) =>
    request<{ id: string; collection: string; path: string; status: string; generation: number }[]>(
      `/api/agent3/knowledge/sources?project_id=${encodeURIComponent(projectId)}`),
  removeSource: (sourceId: string) =>
    request<{ status: string }>(`/api/agent3/knowledge/remove?source_id=${encodeURIComponent(sourceId)}`,
      { method: 'POST' }),
  skills: (projectId: string) =>
    request<{ id: string; name: string; enabled: number; version: string; path: string;
              state: string; digest: string; permissions: string[] }[]>(
      `/api/agent3/skills?project_id=${encodeURIComponent(projectId)}`),
  installSkill: (projectId: string, path: string) =>
    request<{ id: string; name: string; enabled: boolean; state: string; allowed_tools: string[] }>(
      '/api/agent3/skills/install',
      { method: 'POST', body: JSON.stringify({ project_id: projectId, path }) }),
  trialSkill: (projectId: string, name: string) =>
    request<{ passed: boolean; fixtures: { fixture: string; expected: string }[] }>(
      '/api/agent3/skills/trial',
      { method: 'POST', body: JSON.stringify({ project_id: projectId, name }) }),
  diffSkill: (projectId: string, name: string) =>
    request<{ added_permissions: string[]; removed_permissions: string[]; installed: { version: string }; enabled: { version: string } | null }>(
      '/api/agent3/skills/diff',
      { method: 'POST', body: JSON.stringify({ project_id: projectId, name }) }),
  enableSkill: (projectId: string, name: string) =>
    request<{ enabled: boolean }>('/api/agent3/skills/enable',
      { method: 'POST', body: JSON.stringify({ project_id: projectId, name }) }),
  revokeSkill: (projectId: string, name: string) =>
    request<{ enabled: boolean }>('/api/agent3/skills/revoke',
      { method: 'POST', body: JSON.stringify({ project_id: projectId, name }) }),
  assets: (projectId: string) =>
    request<{ id: string; name: string; revision: number; units: string }[]>(
      `/api/agent3/assets?project_id=${encodeURIComponent(projectId)}`),
  assetFromProject: (projectId: string, name = '') =>
    request<{ id: string; name: string; revision: number }>('/api/agent3/assets/from-project', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, name }),
    }),
  provider: () =>
    request<{ configured: boolean; base_url: string; model: string; key_present: boolean }>(
      '/api/agent3/provider'),
  testProvider: () =>
    request<{ ok: boolean; content: string; latency_ms: number }>('/api/agent3/provider/test',
      { method: 'POST', body: JSON.stringify({}) }),
  switchProvider: (model: string) =>
    request<{ model: string }>('/api/agent3/provider/switch',
      { method: 'POST', body: JSON.stringify({ model }) }),
  forgetMemory: (id: string) =>
    request<{ ok: boolean }>(`/api/agent3/memory/${id}/forget`, { method: 'POST' }),
  memory: (projectId: string) =>
    request<{ id: string; text: string; kind: string; status: string }[]>(
      `/api/agent3/memory?project_id=${encodeURIComponent(projectId)}`),
  decideMemory: (id: string, approved: boolean) =>
    request<{ ok: boolean }>(`/api/agent3/memory/${id}/decide`, {
      method: 'POST', body: JSON.stringify({ approved }),
    }),
}
