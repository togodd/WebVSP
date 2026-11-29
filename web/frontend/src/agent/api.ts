/** The agent backend's HTTP surface, as the page uses it. */

const BASE_KEY = 'webvsp.agent.base'
const DEFAULT_BASE = 'http://127.0.0.1:8765'

function defaultAgentBase(): string {
  return import.meta.env.VITE_WEBVSP_AGENT_SAME_ORIGIN === '1' && typeof window !== 'undefined'
    ? window.location.origin : DEFAULT_BASE
}

export function agentBase(): string {
  try {
    const saved = localStorage.getItem(BASE_KEY)
    const fallback = defaultAgentBase()
    return saved && !(fallback !== DEFAULT_BASE && /^http:\/\/(localhost|127\.0\.0\.1):8765\/?$/.test(saved)) ? saved : fallback
  } catch {
    return defaultAgentBase()
  }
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
  severity?: 'hard' | 'soft'
  basis?: string
  status: 'satisfied' | 'violated' | 'inconclusive' | 'not_applicable'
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
    spare_kg?: number | null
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
  lift_to_drag: number | null
  cd: number | null
  cruise_power_w: number | null
  thrust_n: number | null
  energy_available_wh: number | null
  endurance_h: number | null
  range_km: number | null
  stall_speed_mps: number | null
  constraints: ConstraintStatus[]
  warnings: string[]
}

export interface ConstraintRow {
  source: 'sizing' | 'aero' | 'performance'
  name: string
  expression: string
  status: 'satisfied' | 'violated' | 'inconclusive' | 'not_applicable'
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
}
