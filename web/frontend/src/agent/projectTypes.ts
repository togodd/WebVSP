/** Project record and summary payload types returned by `/api/projects`. */
export interface Project {
  id: string
  name: string
  description?: string
  stage: string
  status: string
  unit_system?: 'si' | 'imperial'
  created_at?: string
  updated_at?: string
  current_revision_id: string | null
}

export interface ProjectState {
  project: Project
}
