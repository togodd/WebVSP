/** Shared agent project connection state. */
import { create } from 'zustand'
import { agentApi, type ModelInfo, type ProjectState } from './api'

const PROJECT_KEY = 'webvsp.agent.project'

function stored(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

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
  projectId: stored(PROJECT_KEY),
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
        if (!projectId) {
          const project = await agentApi.createProject('未命名飞机设计')
          projectId = project.id
          localStorage.setItem(PROJECT_KEY, projectId)
        }
        const model = await agentApi.model().catch(() => null)
        set({ connected: true, projectId, model })
        await get().refresh()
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
      set({ project: await agentApi.getProject(projectId) })
    } catch (error) {
      set({ error: error instanceof Error ? error.message : String(error) })
    }
  },
}))
