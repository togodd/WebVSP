/** Agent 3.0 client: durable threads, event stream, approvals and resources. */
import { getEngineSessionId } from '../../api/wasmEngine'
import { agentBase, request, upload } from '../httpClient'
import type { UiContext } from './browserContext'
import type { ReasoningEffort, ThreadReasoningEffort } from './reasoning'

export interface TurnBrowserContext {
  model_revision: number
  model_epoch?: string | null
  values_revision: number
  geometry_count: number
}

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
  provider_id?: string | null
  model_id?: string | null
  reasoning_effort?: ThreadReasoningEffort | null
  context_budget?: number
  binding_invalid?: boolean
  binding_error?: string | null
  resolved_provider_id?: string | null
  resolved_model_id?: string | null
  supported_reasoning_efforts?: ThreadReasoningEffort[]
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
export interface A3UsageReport {
  calls: number
  prompt_tokens: number
  completion_tokens: number
  errors: number
  cost: number
  latency_p50_ms: number | null
  latency_p95_ms: number | null
  last_prompt_tokens: number | null
  estimated_prompt_tokens?: number
  context_budget: number
}
export type ProviderCapability = 'chat' | 'tools' | 'vision' | 'reasoning' | 'embedding'
export type ProviderVisionMode = 'auto' | 'on' | 'off'
export interface CatalogModel {
  id: string
  label: string
  context_window?: number
  max_output_tokens?: number | null
  capabilities: ProviderCapability[]
  vision?: ProviderVisionMode
  enabled?: boolean
  context_window_manual?: boolean
  supported_reasoning_efforts?: ThreadReasoningEffort[]
}
export type ProviderThinkingMode = 'auto' | 'disabled' | 'enabled'
export type ProviderThinkingProtocol = 'auto' | 'openai' | 'deepseek' | 'qwen'
export type ModelTestStatus =
  | 'passed'
  | 'tools_unverified'
  | 'stream_error'
  | 'tool_call_error'
  | 'chat_error'
export interface ModelTestResult {
  ok: boolean
  status: ModelTestStatus
  chat_ok: boolean
  tools_ok: boolean
  latency_ms: number
  model: string
  reasoning_effort: string
  via_proxy: boolean
  error_code?: string | null
  detail?: string
  supported_reasoning_efforts?: ThreadReasoningEffort[]
}
export interface ProviderCatalogItem {
  id: string
  name: string
  kind: 'openai_compat' | 'ollama'
  base_url: string
  default_model: string
  enabled: boolean
  active: boolean
  builtin?: boolean
  key_present: boolean
  key_hint: string
  verify_tls?: boolean
  timeout_s?: number | null
  extra_headers?: Record<string, string>
  thinking_mode?: ProviderThinkingMode
  thinking_protocol?: ProviderThinkingProtocol
  connection_uid?: string
  models: CatalogModel[]
  fixed: boolean
}
export type NamedProviderDraft = Pick<ProviderCatalogItem, 'name' | 'kind' | 'base_url' | 'default_model' | 'enabled'> & {
  api_key?: string
  clear_api_key?: boolean
  verify_tls?: boolean
  timeout_s?: number | null
  extra_headers?: Record<string, string>
  thinking_mode?: ProviderThinkingMode
  thinking_protocol?: ProviderThinkingProtocol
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
  turn: (
    threadId: string,
    text: string,
    clientMessageId?: string,
    attachmentIds: string[] = [],
    uiContext?: UiContext,
    reasoningEffort?: ReasoningEffort,
    browserContext?: TurnBrowserContext,
  ) =>
    request<{ run: { id: string }; thread_id: string; status: string; message?: A3Event }>(
      `/api/agent3/threads/${threadId}/turns`,
      {
        method: 'POST',
        body: JSON.stringify({
          text,
          browser_session_id: getEngineSessionId(),
          client_message_id: clientMessageId,
          attachment_ids: attachmentIds,
          ui_context: uiContext,
          reasoning_effort: reasoningEffort,
          ...(browserContext ? { browser_context: browserContext } : {}),
        }),
      },
    ),
  rename: (threadId: string, title: string) =>
    request<A3Thread>(`/api/agent3/threads/${threadId}`, {
      method: 'PATCH', body: JSON.stringify({ title }),
    }),
  updateThread: (
    threadId: string,
    patch: {
      title?: string
      provider_id?: string
      model_id?: string
      reasoning_effort?: ThreadReasoningEffort
    },
  ) =>
    request<A3Thread>(`/api/agent3/threads/${threadId}`, {
      method: 'PATCH', body: JSON.stringify(patch),
    }),
  remove: (threadId: string) =>
    request<{ deleted: string }>(`/api/agent3/threads/${threadId}`, { method: 'DELETE' }),
  browserSessionId: () => getEngineSessionId(),
  resume: (threadId: string, uiContext?: UiContext) =>
    request<{ run: { id: string }; status: string }>(`/api/agent3/threads/${threadId}/resume`,
      { method: 'POST', body: JSON.stringify({ browser_session_id: getEngineSessionId(), ...(uiContext ? { ui_context: uiContext } : {}) }) }),
  stop: (threadId: string, mode: 'pause' | 'stop' = 'stop') =>
    request<{ status: string }>(`/api/agent3/threads/${threadId}/stop${mode === 'stop' ? '' : `?mode=${mode}`}`, { method: 'POST' }),
  answerQuestion: (questionId: string, answer: A3QuestionAnswer, uiContext?: UiContext) =>
    request<{ status: 'accepted' | 'resumed' | string; thread_id?: string; run?: { id: string } }>(
      `/api/agent3/questions/${encodeURIComponent(questionId)}/answer`,
      {
        method: 'POST',
        body: JSON.stringify({
          selected: answer.selected,
          custom: answer.custom ?? '',
          browser_session_id: getEngineSessionId(),
          ...(uiContext ? { ui_context: uiContext } : {}),
        }),
      },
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
      '/api/agent3/skills/upload',
      file, { project_id: projectId, auto_enable: autoEnable ? 'true' : 'false' }),
  attach: (threadId: string, file: File) =>
    upload<A3Attachment>(`/api/agent3/threads/${threadId}/attachments`, file),
  search: (projectId: string, query: string) =>
    request<{
      results: { id: string; source_path: string; page: number | null; text: string; score: number; generation: number | null }[]
      citations: { chunk_id: string; source_path: string; page: number | null; heading: string; generation: number | null; quote: string }[]
    }>('/api/agent3/knowledge/search',
      { method: 'POST', body: JSON.stringify({ project_id: projectId, query }) }),
  reindex: (projectId?: string) =>
    request<{ chunks: number }>(`/api/agent3/knowledge/reindex${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''}`,
      { method: 'POST' }),
  sources: (projectId: string) =>
    request<{ id: string; project_id?: string; collection: string; path: string; status: string; generation: number }[]>(
      `/api/agent3/knowledge/sources?project_id=${encodeURIComponent(projectId)}&include_reference=true&include_inactive=false`),
  removeSource: (sourceId: string) =>
    request<{ status: string }>(`/api/agent3/knowledge/remove?source_id=${encodeURIComponent(sourceId)}`,
      { method: 'POST' }),
  skills: (projectId: string, includeArchived = false) =>
    request<A3Skill[]>(
      `/api/agent3/skills?project_id=${encodeURIComponent(projectId)}&include_archived=${includeArchived ? 'true' : 'false'}`),
  toggleSkill: (projectId: string, skillId: string, enabled: boolean) =>
    request<A3Skill>(`/api/agent3/skills/${encodeURIComponent(skillId)}/toggle`, {
      method: 'POST', body: JSON.stringify({ project_id: projectId, enabled }),
    }),
  testProvider: (draft: {
    base_url?: string
    model?: string
    api_key?: string
    clear_api_key?: boolean
    reasoning_effort?: ReasoningEffort
    provider_id?: string
    verify_tls?: boolean
    timeout_s?: number | null
    extra_headers?: Record<string, string>
    thinking_mode?: ProviderThinkingMode
    thinking_protocol?: ProviderThinkingProtocol
  } = {}) =>
    request<ModelTestResult>(
      '/api/agent3/provider/test', { method: 'POST', body: JSON.stringify(draft) }),
  selectDefaultProvider: (providerId: string, modelId: string) =>
    request<{ provider: ProviderCatalogItem; default_model: string; config: Record<string, unknown> }>(
      '/api/agent3/provider/select',
      { method: 'POST', body: JSON.stringify({ provider_id: providerId, model_id: modelId }) },
    ),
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
  usage: (projectId: string, threadId?: string) =>
    request<A3UsageReport>(
      `/api/agent3/usage?project_id=${encodeURIComponent(projectId)}${threadId ? `&thread_id=${encodeURIComponent(threadId)}` : ''}`,
    ),
  providers: () => request<ProviderCatalogItem[]>('/api/agent3/providers'),
  saveNamedProvider: (id: string, input: NamedProviderDraft) =>
    request<ProviderCatalogItem>(`/api/agent3/providers/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(input) }),
  deleteNamedProvider: (id: string) =>
    request<{ deleted: string }>(`/api/agent3/providers/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  fetchModels: (input: {
    provider_id?: string
    base_url?: string
    api_key?: string
    clear_api_key?: boolean
    verify_tls?: boolean
    extra_headers?: Record<string, string>
  }) =>
    request<{ models: CatalogModel[]; fetched_count?: number }>('/api/agent3/provider/fetch-models', { method: 'POST', body: JSON.stringify(input) }),
  embedderConfig: () => request<EmbedderConfig>('/api/agent3/embedder/config'),
  saveEmbedder: (input: EmbedderDraft) =>
    request<EmbedderConfig>('/api/agent3/embedder/config', { method: 'PUT', body: JSON.stringify(input) }),
  permissions: (projectId: string) =>
    request<PermissionPolicy>(`/api/agent3/permissions?project_id=${encodeURIComponent(projectId)}`),
  savePermissions: (input: PolicyDraft) =>
    request<PermissionPolicy>('/api/agent3/permissions', { method: 'PUT', body: JSON.stringify(input) }),

}
