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

export interface ProjectState {
  project: Project
  requirements: Requirements | null
  concepts: Concept[]
  tasks: Task[]
  revisions: { id: string; status: string; reason: string }[]
  pending_approval: Approval | null
  events: { at: string; stage: string; message: string }[]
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

export const agentApi = {
  health: () => request<{ status: string }>('/api/health'),
  createProject: (name: string) =>
    request<Project>('/api/projects', { method: 'POST', body: JSON.stringify({ name }) }),
  getProject: (id: string) => request<ProjectState>(`/api/projects/${id}`),
  analyze: (id: string, text: string, apply: boolean) =>
    request<Analysis>(`/api/projects/${id}/requirements/analyze`, {
      method: 'POST',
      body: JSON.stringify({ text, apply }),
    }),
  startDesign: (id: string) =>
    request<Task>(`/api/projects/${id}/design/start`, { method: 'POST' }),
  decide: (approvalId: string, decision: 'approved' | 'rejected', conceptId?: string) =>
    request<{ approval: Approval; revision: unknown }>(`/api/approvals/${approvalId}/decide`, {
      method: 'POST',
      body: JSON.stringify({ decision, concept_id: conceptId ?? null }),
    }),
  getTask: (taskId: string) => request<{ task: Task; events: { event_type: string; payload: unknown }[] }>(`/api/tasks/${taskId}`),
  cancelTask: (taskId: string) => request<Task>(`/api/tasks/${taskId}/cancel`, { method: 'POST' }),
}
