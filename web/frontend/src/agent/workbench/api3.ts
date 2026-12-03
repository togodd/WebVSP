/** Agent 3.0 client: durable threads, event stream, approvals and resources. */
import { getEngineSessionId } from '../../api/wasmEngine'
import { agentBase, request, upload } from '../httpClient'
import type { UiContext } from './browserContext'
import type { ReasoningEffort } from './reasoning'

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
  updated_at?: string
}

export type TaskStageStatus = 'pending' | 'in_progress' | 'completed'

export interface A3TaskStage {
  content: string
  status: TaskStageStatus
}

export interface A3TaskBudget {
  analysis_limit: number
  analysis_used: number
  model_limit?: number
  model_used?: number
}

export interface A3Task {
  id: string
  thread_id: string
  version?: number
  objective: string
  status: string
  stages: A3TaskStage[]
  budget: A3TaskBudget
  constraints?: unknown
  checkpoint?: unknown
  updated_at: string
}

export interface A3QuestionOption {
  id: string
  label: string
  description?: string
  recommended?: boolean
}

export interface A3Question {
  question_id: string
  question: string
  options: A3QuestionOption[]
  multi_select?: boolean
  allow_custom: boolean
  required: boolean
  unit?: string | null
  task_id?: string
  task_version?: string | number
  interrupt_id?: string
}

export interface A3QuestionAnswer {
  selected: string[]
  custom?: string
}

export interface A3Attachment {
  attachment_id: string
  name: string
  kind: string
  content_type: string
  size_bytes?: number
  sha256?: string
  width?: number
  height?: number
  text?: string
}

export interface A3Skill {
  id: string
  name: string
  version: string
  path: string
  state: string
  digest: string
  permissions: string[]
  shared?: boolean
  builtin?: boolean
  readonly?: boolean
  source?: 'builtin' | 'custom'
  enabled: boolean | number
  description?: string
  scripts?: string[]
  references?: string[]
  created_at?: string
  message?: string
}

export interface A3Grant {
  id: string
  tool: string
  scope: string
  thread_id: string
}

export interface ProviderModel { id: string; label: string; default: boolean }

export interface ProviderInfo {
  configured: boolean
  base_url: string
  model: string
  key_present: boolean
  key_hint: string
  retry: 'default' | 'never' | 'always'
  persisted: boolean
  fixed?: boolean
  models: ProviderModel[]
}

export interface ProviderDraft {
  base_url: string
  model: string
  api_key?: string
  retry: 'default' | 'never' | 'always'
  models: { id: string; label: string }[]
}

export type MemoryKind = 'preference' | 'decision' | 'assumption' | 'fact'
export interface A3Memory {
  id: string
  text: string
  kind: string
  status: string
  source_thread_title?: string | null
  created_at?: string
}

export type TraceKind = 'llm' | 'tool' | 'solver' | 'guard' | 'error'
export interface TraceStep {
  id: string
  seq: number
  kind: TraceKind
  title: string
  tool: string | null
  status: string
  duration_ms: number
  tokens: number
  cached_tokens: number
  input: unknown
  output: unknown
  context: Record<string, unknown>
}
export interface TraceTurn {
  index: number
  run_id: string | null
  user_text: string
  started_at: string
  duration_ms: number
  llm_calls: number
  tool_calls: number
  solver_calls: number
  steps: TraceStep[]
}
export interface TraceSummary {
  total_duration_ms: number
  turn_count: number
  step_count: number
  prompt_tokens: number
  completion_tokens: number
  cached_tokens: number
  cache_hit_rate: number
}
export interface ThreadTrace {
  thread_id: string
  last_seq: number
  turns: TraceTurn[]
  summary: TraceSummary
}
export interface CatalogModel { id: string; label: string; capabilities: string[] }
export interface ProviderCatalogItem {
  id: string
  name: string
  kind: 'openai_compat' | 'ollama'
  base_url: string
  default_model: string
  enabled: boolean
  active: boolean
  key_present: boolean
  key_hint: string
  models: CatalogModel[]
  fixed: boolean
}
export type NamedProviderDraft = Pick<ProviderCatalogItem, 'name' | 'kind' | 'base_url' | 'default_model' | 'enabled'> & {
  api_key?: string
  models?: CatalogModel[]
  activate?: boolean
}
export type EmbedderMode = 'openai_compat' | 'ollama' | 'lexical'
export interface EmbedderDraft {
  mode: EmbedderMode
  base_url: string
  model: string
  dim?: number
  api_key?: string
  reuse_provider_id?: string
}
export interface EmbedderConfig extends Omit<EmbedderDraft, 'api_key' | 'reuse_provider_id'> {
  dim: number
  key_present: boolean
  key_hint: string
  active_provider: string
  vectors: boolean
  reindex_recommended?: boolean
}
export type PolicyChoice = 'allow' | 'ask' | 'deny'
export interface PolicyDraft {
  project_id: string
  readonly_compute: 'allow'
  isolated_modeling: 'allow' | 'ask'
  workspace_write: PolicyChoice
  live_model_edit: PolicyChoice
}
export type PermissionDomain = Exclude<keyof PolicyDraft, 'project_id'>
export interface PermissionPolicy extends PolicyDraft {
  domains: Record<PermissionDomain, { zh: string; en: string; capabilities: { zh: string[]; en: string[] } }>
  grants_count: number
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
  engineeringTask: (threadId: string) =>
    request<{ task: A3Task | null }>(`/api/agent3/threads/${threadId}/engineering-task`),
  updateTaskBudget: (threadId: string, budget: { expected_version: number; analysis_limit: number; model_limit: number }) =>
    request<{ task: A3Task }>(`/api/agent3/threads/${threadId}/engineering-task/budget`, {
      method: 'PATCH', body: JSON.stringify(budget),
    }),
  turn: (threadId: string, text: string, clientMessageId?: string, attachmentIds: string[] = [], uiContext?: UiContext, reasoningEffort?: ReasoningEffort) =>
    request<{ run: { id: string }; thread_id: string; status: string; message?: A3Event }>(
      `/api/agent3/threads/${threadId}/turns`,
      { method: 'POST', body: JSON.stringify({ text, browser_session_id: getEngineSessionId(), client_message_id: clientMessageId, attachment_ids: attachmentIds, ui_context: uiContext, reasoning_effort: reasoningEffort }) },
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
      { method: 'POST', body: JSON.stringify({ browser_session_id: getEngineSessionId() }) }),
  stop: (threadId: string, mode: 'pause' | 'stop' = 'stop') =>
    request<{ status: string }>(`/api/agent3/threads/${threadId}/stop${mode === 'stop' ? '' : `?mode=${mode}`}`, { method: 'POST' }),
  answerQuestion: (questionId: string, answer: A3QuestionAnswer) =>
    request<{ status: 'accepted' | 'resumed' | string; thread_id?: string; run?: { id: string } }>(
      `/api/agent3/questions/${encodeURIComponent(questionId)}/answer`,
      { method: 'POST', body: JSON.stringify({ selected: answer.selected, custom: answer.custom ?? '', browser_session_id: getEngineSessionId() }) },
    ),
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
  uploadKnowledge: (projectId: string, file: File, collection = 'default') =>
    upload<{ source_id: string; chunks: number; path: string }>(
      '/api/agent3/knowledge/upload', file, { project_id: projectId, collection }),
  uploadSkill: (projectId: string, file: File, autoEnable = true) =>
    upload<A3Skill>(
      `/api/agent3/skills/upload?auto_enable=${autoEnable ? 'true' : 'false'}`,
      file, { project_id: projectId }),
  uploadAsset: (projectId: string, file: File) =>
    upload<{ id: string; name: string; revision: number }>(
      '/api/agent3/assets/upload', file, { project_id: projectId }),
  attach: (threadId: string, file: File) =>
    upload<A3Attachment>(`/api/agent3/threads/${threadId}/attachments`, file),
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
  reindex: (projectId?: string) =>
    request<{ chunks: number }>(`/api/agent3/knowledge/reindex${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''}`,
      { method: 'POST' }),
  sources: (projectId: string) =>
    request<{ id: string; project_id?: string; collection: string; path: string; status: string; generation: number }[]>(
      `/api/agent3/knowledge/sources?project_id=${encodeURIComponent(projectId)}&include_reference=true&include_inactive=false`),
  sourceContent: (projectId: string, sourceId: string) =>
    request<{ id: string; name: string; body: string; truncated: boolean }>(
      `/api/agent3/knowledge/sources/${encodeURIComponent(sourceId)}/content?project_id=${encodeURIComponent(projectId)}`),
  removeSource: (sourceId: string) =>
    request<{ status: string }>(`/api/agent3/knowledge/remove?source_id=${encodeURIComponent(sourceId)}`,
      { method: 'POST' }),
  skills: (projectId: string, includeArchived = false) =>
    request<A3Skill[]>(
      `/api/agent3/skills?project_id=${encodeURIComponent(projectId)}&include_archived=${includeArchived ? 'true' : 'false'}`),
  createSkill: (projectId: string, input: {
    name: string; description: string; body: string; auto_enable?: boolean
  }) =>
    request<A3Skill>('/api/agent3/skills/create', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId, ...input }),
    }),
  skillContent: (projectId: string, skillId: string) =>
    request<{ id: string; name: string; version: string; builtin: boolean; readonly: boolean;
              description: string; body: string; references: string[]; raw_bytes: number }>(
      `/api/agent3/skills/${encodeURIComponent(skillId)}/content?project_id=${encodeURIComponent(projectId)}`),
  skillReference: (projectId: string, skillId: string, path: string) =>
    request<{ path: string; body: string; bytes: number; sha256: string }>(
      `/api/agent3/skills/${encodeURIComponent(skillId)}/reference?${new URLSearchParams({ project_id: projectId, path })}`),
  toggleSkill: (projectId: string, skillId: string, enabled: boolean) =>
    request<A3Skill>(`/api/agent3/skills/${encodeURIComponent(skillId)}/toggle`, {
      method: 'POST', body: JSON.stringify({ project_id: projectId, enabled }),
    }),
  deleteSkill: (projectId: string, skillId: string) =>
    request<{ deleted: string; name: string }>(
      `/api/agent3/skills/${encodeURIComponent(skillId)}?project_id=${encodeURIComponent(projectId)}`,
      { method: 'DELETE' }),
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
  provider: () => request<ProviderInfo>('/api/agent3/provider'),
  saveProvider: (draft: ProviderDraft) =>
    request<ProviderInfo>('/api/agent3/provider',
      { method: 'PUT', body: JSON.stringify(draft) }),
  testProvider: (draft: Partial<Pick<ProviderDraft, 'base_url' | 'model' | 'api_key'>> & { reasoning_effort?: ReasoningEffort; provider_id?: string } = {}) =>
    request<{ ok: boolean; latency_ms: number; model: string; reasoning_effort: string; via_proxy: boolean }>(
      '/api/agent3/provider/test', { method: 'POST', body: JSON.stringify(draft) }),
  switchProvider: (model: string) =>
    request<Partial<ProviderInfo> & { model: string }>('/api/agent3/provider/switch',
      { method: 'POST', body: JSON.stringify({ model }) }),
  forgetMemory: (id: string) =>
    request<{ ok: boolean }>(`/api/agent3/memory/${id}/forget`, { method: 'POST' }),
  memory: (projectId: string) =>
    request<A3Memory[]>(
      `/api/agent3/memory?project_id=${encodeURIComponent(projectId)}`),
  addMemory: (projectId: string, kind: string, text: string) =>
    request<{ id: string; text: string; kind: string; status: string }>('/api/agent3/memory', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId, kind, text, auto_approve: true }),
    }),
  decideMemory: (id: string, approved: boolean, edits?: { text: string; kind: MemoryKind }) =>
    request<{ ok: boolean }>(`/api/agent3/memory/${id}/decide`, {
      method: 'POST', body: JSON.stringify({ approved, ...edits }),
    }),
  trace: (threadId: string) =>
    request<ThreadTrace>(`/api/agent3/threads/${threadId}/trace`),
  extractMemory: (threadId: string) =>
    request<{ created: A3Memory[]; skipped: number }>(`/api/agent3/threads/${threadId}/extract-memory`, { method: 'POST' }),
  providers: () => request<ProviderCatalogItem[]>('/api/agent3/providers'),
  saveNamedProvider: (id: string, input: NamedProviderDraft) =>
    request<ProviderCatalogItem>(`/api/agent3/providers/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(input) }),
  fetchModels: (input: { provider_id?: string; base_url?: string; api_key?: string }) =>
    request<{ models: CatalogModel[] }>('/api/agent3/provider/fetch-models', { method: 'POST', body: JSON.stringify(input) }),
  embedderConfig: () => request<EmbedderConfig>('/api/agent3/embedder/config'),
  saveEmbedder: (input: EmbedderDraft) =>
    request<EmbedderConfig>('/api/agent3/embedder/config', { method: 'PUT', body: JSON.stringify(input) }),
  testEmbedder: (input: EmbedderDraft) =>
    request<{ ok: boolean; dim: number; latency_ms: number; mode: EmbedderMode; model: string }>(
      '/api/agent3/embedder/test', { method: 'POST', body: JSON.stringify(input) }),
  permissions: (projectId: string) =>
    request<PermissionPolicy>(`/api/agent3/permissions?project_id=${encodeURIComponent(projectId)}`),
  savePermissions: (input: PolicyDraft) =>
    request<PermissionPolicy>('/api/agent3/permissions', { method: 'PUT', body: JSON.stringify(input) }),
  resetPermissions: (projectId: string, clearGrants = false) =>
    request<PermissionPolicy>(`/api/agent3/permissions/reset?project_id=${encodeURIComponent(projectId)}&clear_grants=${clearGrants}`, { method: 'POST' }),

}
