/** Project endpoints still consumed by the workbench. */
import { request } from './httpClient'
export { agentBase } from './httpClient'

import type { Project, ProjectState } from './projectTypes'
export type { Project, ProjectState } from './projectTypes'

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
