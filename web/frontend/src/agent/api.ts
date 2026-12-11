/** Project endpoints consumed by the workbench. */
import { request } from './httpClient'

import type { Project, ProjectState } from './projectTypes'
export type { Project, ProjectState } from './projectTypes'

export interface ModelInfo {
  configured: boolean
  base_url: string
  model: string
  session: string
  temperature?: number
  reasoning_effort?: string
}

export interface NativeWorkerHealth {
  configured: boolean
  healthy: boolean
  executor_mode: string
  version?: string | null
  openmp_threads?: number | null
  max_concurrency?: number | null
  active_jobs?: number | null
  cache_bytes?: number | null
  cache_max_bytes?: number | null
  step_export: boolean
  render_views?: boolean
  warm_pool_enabled?: boolean
  warm_workers_idle?: number | null
  warm_workers_busy?: number | null
  warm_jobs_served?: number | null
  recycles?: number | null
}

export interface HealthInfo {
  status: string
  host?: boolean
  native_worker?: NativeWorkerHealth
}

export const agentApi = {
  model: () => request<ModelInfo>('/api/agent/model'),
  health: () => request<HealthInfo>('/api/health'),
  listProjects: (includeArchived = true) =>
    request<Project[]>(`/api/projects?include_archived=${includeArchived ? 'true' : 'false'}`),
  createProject: (name: string, description = '', unit_system: 'si' | 'imperial' = 'si') =>
    request<Project>('/api/projects', {
      method: 'POST',
      body: JSON.stringify({ name, description, unit_system }),
    }),
  updateProject: (
    id: string,
    patch: { name?: string; description?: string; status?: string; unit_system?: 'si' | 'imperial' },
  ) =>
    request<Project>(`/api/projects/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteProject: (id: string, permanent = false) =>
    request<{ ok: boolean; archived: boolean; deleted: boolean; project?: Project }>(
      `/api/projects/${encodeURIComponent(id)}?permanent=${permanent ? 'true' : 'false'}`,
      { method: 'DELETE' },
    ),
  getProject: (id: string) => request<ProjectState>(`/api/projects/${encodeURIComponent(id)}`),
}
