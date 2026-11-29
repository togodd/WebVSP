/** Shared agent project connection state. */
import { create } from 'zustand'
import { agentApi, type ModelInfo, type ProjectState } from './api'
import { AgentHttpError } from './httpClient'
import { PROJECT_KEY, THREAD_KEY, storedConnection, saveConnection } from './connectionStorage'

interface AgentState {
  connected: boolean
  model: ModelInfo | null
  projectId: string | null
  project: ProjectState | null
  error: string
  connect: () => Promise<void>
  refresh: () => Promise<void>
}

let connecting: Promise<void> | null = null

export const useAgent = create<AgentState>((set, get) => ({
  connected: false,
  model: null,
  projectId: storedConnection(PROJECT_KEY),
  project: null,
  error: '',

  connect: () => {
    // StrictMode and the dock effect can ask twice before the first request ends;
    // share one in-flight connect so the page does not create two projects.
    if (connecting) return connecting
    connecting = (async () => {
      try {
        await agentApi.health()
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
          const created = await agentApi.createProject('未命名飞机设计')
          projectId = created.id
          saveConnection(PROJECT_KEY, projectId)
          // Retain the new ID if a subsequent read fails, so retries reuse it.
          set({ projectId })
          project = await agentApi.getProject(projectId)
        }
        const model = await agentApi.model().catch(() => null)
        set({ connected: true, projectId, project, model, error: '' })
      } catch (error) {
        set({ connected: false, error: error instanceof Error ? error.message : String(error) })
      } finally {
        connecting = null
      }
    })()
    return connecting
  },

  refresh: async () => {
    const projectId = get().projectId
    if (!projectId) return
    try {
      set({ project: await agentApi.getProject(projectId), error: '' })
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
