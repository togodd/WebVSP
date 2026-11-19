/** The agent backend's HTTP surface, as the page uses it. */

const BASE_KEY = 'webvsp.agent.base'
const DEFAULT_BASE = 'http://127.0.0.1:8765'

export function agentBase(): string {
  try {
    return localStorage.getItem(BASE_KEY) ?? DEFAULT_BASE
  } catch {
    return DEFAULT_BASE
  }
}

export function setAgentBase(base: string) {
  try { localStorage.setItem(BASE_KEY, base) } catch { /* storage can be unavailable */ }
}

export interface Quantity {
  value: number
  unit: string
  normalized_value: number
  normalized_unit: string
  source: string
  confidence: string
  status: string
}

export interface Requirements {
  mission: {
    cruise_speed?: Quantity | null
    max_speed?: Quantity | null
    endurance?: Quantity | null
    range?: Quantity | null
    cruise_altitude?: Quantity | null
    payload_mass?: Quantity | null
  }
  aircraft: {
    mtow?: Quantity | null
    layout?: string | null
    wingspan_limit?: Quantity | null
    takeoff_mode?: string | null
    landing_mode?: string | null
  }
  propulsion: {
    type: string
    power?: Quantity | null
    battery_mass?: Quantity | null
    fuel_mass?: Quantity | null
    propeller_efficiency?: number | null
  }
}

export interface Question {
  id: string
  field: string
  priority: 'P0' | 'P1' | 'P2'
  text: string
  options: string[]
}

export interface Concern {
  severity: 'low' | 'medium' | 'high'
  reason: string
  field?: string | null
  requires_user_decision: boolean
}

export interface Concept {
  id: string
  name: string
  layout: string
  propulsion: string
  advantages: string[]
  risks: string[]
  screening: {
    estimated_mass_kg?: number | null
    wing_area_m2?: number | null
    aspect_ratio?: number | null
    stall_speed_mps?: number | null
    cruise_power_w?: number | null
    endurance_h?: number | null
  }
}

export interface Analysis {
  requirements: Requirements
  inferred: string[]
  notes: string[]
  questions: Question[]
  concerns: Concern[]
  ambiguities: string[]
  source: 'rules' | 'rules+llm'
  ready: boolean
  applied?: boolean
}

export interface Project {
  id: string
  name: string
  stage: string
  status: string
  current_revision_id: string | null
}

export interface Task {
  id: string
  status: string
  task_type: string
  current_node: string
  progress: number
  checkpoint_id: string | null
  error?: unknown
}

export interface Approval {
  id: string
  stage: string
  kind: string
  status: string
  summary: string
  payload: { concepts?: Concept[] }
}

export interface ConstraintStatus {
  name: string
  expression: string
  status: 'satisfied' | 'violated' | 'inconclusive'
  measured: number | null
  limit: number | null
  unit: string | null
}

export interface SizingResult {
  concept_id: string
  layout: string
  propulsion: string
  wing_area_m2: number
  span_m: number
  aspect_ratio: number
  mean_chord_m: number
  wing_loading_n_m2: number
  stall_speed_mps: number
  cruise_speed_mps: number
  cruise_power_w: number
  lift_to_drag: number
  energy_wh: number
  endurance_h: number
  range_km: number
  mass: {
    structure_kg: number
    propulsion_kg: number
    energy_storage_kg: number
    avionics_kg: number
    payload_kg: number
    total_kg: number
    closure_error_kg: number
    closure_error_fraction: number
  }
  constraints: ConstraintStatus[]
  warnings: string[]
}

export interface ConceptComparison {
  candidates: { id: string; name: string; layout: string; propulsion: string; rationale: string }[]
  results: SizingResult[]
  recommended_id: string | null
  recommendation_reason: string
  warnings: string[]
}

export interface PerformanceResult {
  cruise_speed_mps: number
  required_cl: number
  matched_alpha_deg: number | null
  lift_to_drag: number
  cd: number
  cruise_power_w: number
  thrust_n: number
  energy_available_wh: number
  endurance_h: number
  range_km: number
  stall_speed_mps: number
  constraints: ConstraintStatus[]
  warnings: string[]
}

export interface ConstraintRow {
  source: 'sizing' | 'aero' | 'performance'
  name: string
  expression: string
  status: 'satisfied' | 'violated' | 'inconclusive'
  measured: number | null
  limit: number | null
  unit: string | null
  severity: string
}

export interface ConstraintSummary {
  items: ConstraintRow[]
  blocking: ConstraintRow[]
  ready_to_freeze: boolean
}

export interface ProjectState {
  project: Project
  requirements: Requirements | null
  concepts: Concept[]
  comparison: ConceptComparison | null
  sizing: SizingResult | null
  performance: PerformanceResult | null
  constraints_summary: ConstraintSummary | null
  tasks: Task[]
  revisions: { id: string; status: string; reason: string }[]
  pending_approval: Approval | null
  events: { at: string; stage: string; message: string }[]
  tool_executions: { execution_id: string; tool_name: string; api_calls: string[] }[]
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${agentBase()}${path}`, {
    ...init,
    headers: { 'content-type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!response.ok) {
    let detail: unknown = response.statusText
    try { detail = (await response.json()).detail ?? detail } catch { /* not JSON */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return response.json() as Promise<T>
}

export interface DesignParam {
  name: string
  label: string
  value: number | null
  value_text: string | null
  kind: 'number' | 'enum'
  options: string[]
  labels: Record<string, string>
  unit: string
  source: string
  locked: boolean
  min: number | null
  max: number | null
  step: number | null
}

export interface DesignDoc {
  project_id: string
  revision_id: string | null
  params: DesignParam[]
  assumptions: Record<string, number>
  constraints: ConstraintRow[]
  patches: { id: string; reason: string; changes: { name: string; old: number | null; new: number | null; unit: string | null }[]; applied: boolean; created_at: string }[]
  updated_at: string
}

export interface DeltaRow {
  metric: string
  label: string
  before: number | null
  after: number | null
  delta: number | null
  unit: string
  direction: 'better' | 'worse' | 'same'
}

export interface PlanActionInfo {
  intent: 'answer' | 'patch' | 'whatif' | 'analysis' | 'design' | 'freeze' | 'script'
  changes: { name: string; old: number | string | null; new: number | string | null; unit: string | null }[]
  overrides: Record<string, number>
  reason: string
  confidence: number
  requires_confirmation: boolean
  source: 'rules' | 'llm'
  risk: 'auto' | 'inline' | 'modal'
  risk_reason: string
}

export interface AgentTurn {
  action: PlanActionInfo
  route?: {
    mode: string
    confidence: number
    reason: string
    requires_approval: boolean
    suggested_tools: string[]
  }
  delta?: DeltaRow[]
  summary?: string
  changes?: { name: string; old: number | null; new: number | null; unit: string | null }[]
  doc?: DesignDoc
  revision?: { id: string; status: string; reason: string }
  pending?: { kind: string; text: string; changes: { name: string; new: number | null }[] }
  requirements?: Requirements
  whatif?: { delta: DeltaRow[]; summary: string; overrides: Record<string, number> }
  freeze?: { frozen: boolean; summary: string; revision?: { id: string; status: string } }
  answer?: {
    answer: string
    data: Record<string, unknown>
    warnings: string[]
    trace: { tool: string; api_calls: string[]; duration_ms: number | null; error: string | null }[]
  }
  plan?: { ledger_id: string; steps: string[]; requires_approval: boolean; next: string }
  script?: { requires_approval: boolean; next: string; hint: string }
}

export interface LedgerTask {
  id: string
  name: string
  status: string
  depends_on: string[]
  note: string
}

export interface TaskLedger {
  id: string
  project_id: string
  goal: string
  status: string
  tasks: LedgerTask[]
}

export interface ProgressLedger {
  project_id: string
  facts: string[]
  verified: { name: string; status: string; detail: string }[]
  risks: string[]
  next_steps: string[]
  ready_to_freeze: boolean
}

export interface Repair {
  id: string
  action: string
  label: string
  parameter: string | null
  change: string | null
  expected_effect: string
  side_effects: string[]
  requires_approval: boolean
}

export interface Diagnosis {
  summary: string
  failed: string[]
  causes: { text: string; evidence: string | null }[]
  repairs: Repair[]
  source: 'rules' | 'rules+llm'
}

export interface Memory {
  facts: { kind: string; text: string; source: string }[]
  decisions: { kind: string; text: string; source: string }[]
  rejected: { kind: string; text: string; source: string }[]
  assumptions: { kind: string; text: string; source: string }[]
  risks: { kind: string; text: string; source: string }[]
}

export interface ScriptRun {
  effects: { kind: 'read' | 'analysis' | 'write'; apis: string[]; reason: string }
  result?: { ok: boolean; stdout: string; value: unknown; error?: string }
  execution_id?: string
}

export interface PlanStep {
  id: string
  tool: 'inspect' | 'query_param' | 'optimize' | 'apply_best' | 'analysis'
  args: Record<string, unknown>
  description: string
  requires_confirmation: boolean
  status: 'pending' | 'running' | 'done' | 'failed' | 'skipped' | 'blocked'
  result: Record<string, unknown> | null
  error: string | null
}

export interface TaskPlan {
  id: string
  project_id: string
  goal: string
  steps: PlanStep[]
  reason: string
  source: 'rules' | 'llm'
}

export interface ModelInfo {
  configured: boolean
  base_url: string
  model: string
  session: string
}

export const agentApi = {
  model: () => request<ModelInfo>('/api/agent/model'),
  health: () => request<{ status: string }>('/api/health'),
  createProject: (name: string) =>
    request<Project>('/api/projects', { method: 'POST', body: JSON.stringify({ name }) }),
  getProject: (id: string) => request<ProjectState>(`/api/projects/${id}`),
  design: (id: string) => request<DesignDoc>(`/api/projects/${id}/agent/design`),
  patch: (id: string, changes: { name: string; new: number | string }[], reason = '', confirmed = false) =>
    request<{ doc: DesignDoc; delta: DeltaRow[]; summary: string; revision: { id: string } }>(
      `/api/projects/${id}/agent/patch`,
      { method: 'POST', body: JSON.stringify({ changes, reason, confirmed }) },
    ),
  undo: (id: string) =>
    request<{ doc: DesignDoc; summary: string }>(`/api/projects/${id}/agent/undo`, { method: 'POST' }),
  whatif: (id: string, overrides: Record<string, number>) =>
    request<{ delta: DeltaRow[]; summary: string }>(`/api/projects/${id}/agent/whatif`, {
      method: 'POST', body: JSON.stringify({ overrides }),
    }),
  taskPlan: (id: string, text: string) =>
    request<TaskPlan>(`/api/projects/${id}/agent/plan`, {
      method: 'POST', body: JSON.stringify({ text, intent: 'auto' }),
    }),
  runTaskPlan: (id: string, plan: TaskPlan, confirm: boolean) =>
    request<{ plan: TaskPlan; waiting_task?: string; failed?: string; error?: string }>(
      `/api/projects/${id}/agent/plan/run`, {
        method: 'POST', body: JSON.stringify({ plan, confirm }),
      },
    ),
  freeze: (id: string) =>
    request<{ frozen: boolean; summary: string; revision?: { id: string; status: string } }>(
      `/api/projects/${id}/agent/freeze`, { method: 'POST' },
    ),
  analyze: (id: string, text: string, apply: boolean) =>
    request<Analysis>(`/api/projects/${id}/requirements/analyze`, {
      method: 'POST',
      body: JSON.stringify({ text, apply, use_llm: true }),
    }),
  startDesign: (id: string) =>
    request<Task>(`/api/projects/${id}/design/start`, { method: 'POST' }),
  decide: (approvalId: string, decision: 'approved' | 'rejected', conceptId?: string) =>
    request<{ approval: Approval; revision: unknown }>(`/api/approvals/${approvalId}/decide`, {
      method: 'POST',
      body: JSON.stringify({ decision, concept_id: conceptId ?? null }),
    }),
  turn: (id: string, text: string, confirm = false) =>
    request<AgentTurn>(`/api/projects/${id}/agent/turn`, {
      method: 'POST', body: JSON.stringify({ text, confirm }),
    }),
  approvePlan: (id: string, ledgerId: string) =>
    request<{ ledger: TaskLedger; task: Task }>(`/api/projects/${id}/agent/plan/approve`, {
      method: 'POST', body: JSON.stringify({ ledger_id: ledgerId }),
    }),
  progress: (id: string) => request<ProgressLedger>(`/api/projects/${id}/agent/progress`),
  plan: (id: string) => request<TaskLedger>(`/api/projects/${id}/agent/plan`),
  memory: (id: string) => request<Memory>(`/api/projects/${id}/agent/memory`),
  report: (id: string, useLlm: boolean) =>
    request<{ artifact_id: string; summary_source: string; summary: string; size_bytes: number;
              pdf_artifact_id: string | null }>(
      `/api/projects/${id}/agent/report`,
      { method: 'POST', body: JSON.stringify({ use_llm: useLlm, pdf: true }) },
    ),
  designPackage: (id: string) =>
    request<{ artifact_id: string; size_bytes: number; files: number }>(
      `/api/projects/${id}/agent/design-package`, { method: 'POST' },
    ),
  artifactUrl: (id: string) => `${agentBase()}/api/artifacts/${id}/raw`,
  diagnose: (id: string, useLlm: boolean) =>
    request<Diagnosis>(`/api/projects/${id}/agent/diagnose`, {
      method: 'POST', body: JSON.stringify({ use_llm: useLlm }),
    }),
  script: (id: string, code: string, approved: boolean) =>
    request<ScriptRun>(`/api/projects/${id}/script`, {
      method: 'POST', body: JSON.stringify({ code, approved }),
    }),
  getTask: (taskId: string) => request<{ task: Task; events: { event_type: string; payload: unknown }[] }>(`/api/tasks/${taskId}`),
  cancelTask: (taskId: string) => request<Task>(`/api/tasks/${taskId}/cancel`, { method: 'POST' }),
}
