/** Shared agent project connection & multi-project lifecycle state. */
import { create } from 'zustand'
import { useUnitStore, type UnitSystem } from '../domain/units/unitSystem'
import { useLocale } from '../i18n'
import { agentApi, type ModelInfo, type NativeWorkerHealth, type Project, type ProjectState } from './api'
import { PROJECT_KEY, THREAD_KEY, saveConnection, storedConnection } from './connectionStorage'
import { AgentHttpError } from './httpClient'
import { useReasoning } from './workbench/reasoning'

interface AgentState {
  connected: boolean
  model: ModelInfo | null
  nativeWorker: NativeWorkerHealth | null
  projects: Project[]
  projectId: string | null
  project: ProjectState | null
  error: string
  connect: () => Promise<void>
  refresh: () => Promise<void>
  refreshHealth: () => Promise<NativeWorkerHealth | null>
  refreshProjects: () => Promise<Project[]>
  selectProject: (id: string) => Promise<void>
  createProject: (name: string, description?: string) => Promise<Project | null>
  renameProject: (id: string, name: string, description?: string) => Promise<Project | null>
  setProjectUnitSystem: (unitSystem: UnitSystem) => Promise<void>
  archiveProject: (id: string, archived: boolean) => Promise<boolean>
  deleteProjectPermanent: (id: string) => Promise<boolean>
}

let connecting: Promise<void> | null = null

function defaultProjectName(): string {
  return useLocale.getState().locale === 'zh' ? '未命名飞机设计' : 'Untitled Aircraft Design'
}

export const useAgent = create<AgentState>((set, get) => ({
  connected: false,
  model: null,
  nativeWorker: null,
  projects: [],
  projectId: storedConnection(PROJECT_KEY),
  project: null,
  error: '',

  connect: () => {
    if (connecting) return connecting
    connecting = (async () => {
      try {
        const health = await agentApi.health()
        const nativeWorker = health.native_worker ?? null
        let projects = await agentApi.listProjects(true).catch(() => [] as Project[])
        let projectId = get().projectId
        let project: ProjectState | null = null

        if (projectId) {
          try {
            project = await agentApi.getProject(projectId)
          } catch (error) {
            if (!(error instanceof AgentHttpError) || error.status !== 404) throw error
            saveConnection(PROJECT_KEY, null)
            saveConnection(THREAD_KEY, null)
            projectId = null
            set({ connected: false, projectId: null, project: null })
          }
        }
        if (!projectId) {
          const active = projects.find((p) => p.status !== 'archived')
          if (active) {
            projectId = active.id
          } else {
            const created = await agentApi.createProject(defaultProjectName())
            projectId = created.id
            projects = [created, ...projects]
          }
          saveConnection(PROJECT_KEY, projectId)
          set({ projectId })
          project = await agentApi.getProject(projectId)
        }
        const model = await agentApi.model().catch(() => null)
        useReasoning.getState().syncServerDefault(model?.reasoning_effort)
        if (project?.project?.unit_system) {
          useUnitStore.getState().setSystemLocal(project.project.unit_system)
        }
        set({ connected: true, projects, projectId, project, model, nativeWorker, error: '' })
      } catch (error) {
        set({ connected: false, nativeWorker: null, error: error instanceof Error ? error.message : String(error) })
      } finally {
        connecting = null
      }
    })()
    return connecting
  },

  refreshHealth: async () => {
    try {
      const health = await agentApi.health()
      const nw = health.native_worker ?? null
      set({ nativeWorker: nw })
      return nw
    } catch {
      set({ nativeWorker: null })
      return null
    }
  },

  refreshProjects: async () => {
    try {
      const projects = await agentApi.listProjects(true)
      set({ projects })
      return projects
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
      return get().projects
    }
  },

  selectProject: async (id) => {
    if (!id || id === get().projectId) return
    try {
      const project = await agentApi.getProject(id)
      saveConnection(PROJECT_KEY, id)
      if (project.project?.unit_system) {
        useUnitStore.getState().setSystemLocal(project.project.unit_system)
      }
      set({ projectId: id, project, error: '' })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    }
  },

  createProject: async (name, description = '') => {
    const trimmed = name.trim() || defaultProjectName()
    try {
      const created = await agentApi.createProject(trimmed, description)
      const project = await agentApi.getProject(created.id)
      saveConnection(PROJECT_KEY, created.id)
      set((s) => ({
        projects: [created, ...s.projects.filter((p) => p.id !== created.id)],
        projectId: created.id,
        project,
        error: '',
      }))
      return created
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
      return null
    }
  },

  renameProject: async (id, name, description) => {
    const trimmed = name.trim()
    if (!trimmed) return null
    try {
      const updated = await agentApi.updateProject(id, {
        name: trimmed,
        ...(description !== undefined ? { description } : {}),
      })
      set((s) => ({
        projects: s.projects.map((p) => (p.id === id ? updated : p)),
        project: s.project && s.project.project.id === id ? { ...s.project, project: updated } : s.project,
        error: '',
      }))
      return updated
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
      return null
    }
  },

  setProjectUnitSystem: async (unitSystem) => {
    useUnitStore.getState().setSystemLocal(unitSystem)
    const id = get().projectId
    if (!get().connected || !id) return
    try {
      const updated = await agentApi.updateProject(id, { unit_system: unitSystem })
      set((s) => ({
        projects: s.projects.map((p) => (p.id === id ? updated : p)),
        project: s.project && s.project.project.id === id ? { ...s.project, project: updated } : s.project,
      }))
    } catch {
      /* offline or transient failure: local preference remains active */
    }
  },

  archiveProject: async (id, archived) => {
    try {
      const updated = await agentApi.updateProject(id, { status: archived ? 'archived' : 'active' })
      const nextProjects = get().projects.map((p) => (p.id === id ? updated : p))
      set({
        projects: nextProjects,
        project: get().project && get().project!.project.id === id ? { ...get().project!, project: updated } : get().project,
        error: '',
      })
      if (archived && get().projectId === id) {
        const fallback = nextProjects.find((p) => p.id !== id && p.status !== 'archived')
        if (fallback) {
          await get().selectProject(fallback.id)
        } else {
          await get().createProject(defaultProjectName())
        }
      }
      return true
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
      return false
    }
  },

  deleteProjectPermanent: async (id) => {
    try {
      await agentApi.deleteProject(id, true)
      const remaining = get().projects.filter((p) => p.id !== id)
      set({ projects: remaining, error: '' })
      if (get().projectId === id) {
        const fallback = remaining.find((p) => p.status !== 'archived')
        if (fallback) {
          await get().selectProject(fallback.id)
        } else {
          await get().createProject(defaultProjectName())
        }
      }
      return true
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
      return false
    }
  },

  refresh: async () => {
    const projectId = get().projectId
    if (!projectId) return
    try {
      const [project, projects] = await Promise.all([
        agentApi.getProject(projectId),
        agentApi.listProjects(true).catch(() => get().projects),
      ])
      set({ project, projects, error: '' })
    } catch (error) {
      if (error instanceof AgentHttpError && error.status === 404) {
        saveConnection(PROJECT_KEY, null)
        saveConnection(THREAD_KEY, null)
        set({ connected: false, projectId: null, project: null })
        await get().connect()
        return
      }
      set({ error: error instanceof Error ? error.message : String(error) })
    }
  },
}))
